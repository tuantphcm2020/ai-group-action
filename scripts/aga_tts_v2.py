#!/usr/bin/env python3
"""
AGA TTS Engine v2 — Port truc tiep tu 2K Auto Reels v2.3:
Tang 1: Gemini 2.5 Flash Native TTS (dung dan GEMINI_API_KEYS, giong review cuc tu nhien)
Tang 2: Piper Neural TTS Offline (vi_VN-vais1000-medium chay CPU, 0d, khong chan IP)
Tang 3: Edge-TTS goc (timeout cung 8s + ngat mach tuc thi)
Tang 4: gTTS du phong an toan (co tinh chinh cao do & toc do bang FFmpeg)
"""

import asyncio
import base64
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import wave
from pathlib import Path
from typing import List, Optional, Tuple

import requests

GEMINI_TTS_MODEL = "gemini-2.5-flash-preview-tts"
GEMINI_TTS_VOICES = {
    "vi_female": "Kore",
    "vi_female_bright": "Leda",
    "vi_male": "Puck",
    "vi_male_deep": "Charon",
}

PIPER_VI_MODEL_NAME = "vi_VN-vais1000-medium"
PIPER_VI_BASE_URL = "https" "://huggingface.co/rhasspy/piper-voices/resolve/main/vi/vi_VN/vais1000/medium"

_STATE_LOCK = threading.Lock()
_PIPER_LOCK = threading.Lock()
_EXHAUSTED_KEYS: set = set()
_RR_IDX = 0
_PIPER_OPEN = False
_PIPER_MODEL: Optional[str] = None
_EDGE_OPEN = False
_ORIG_COMMUNICATE = None
_HOOKED = False


def _get_keys() -> List[str]:
    raw = os.environ.get("GEMINI_API_KEYS", "").strip()
    return [k.strip() for k in raw.split(",") if k.strip()]


def _voice_mode_from_edge_name(edge_voice: str) -> str:
    v = str(edge_voice or "").lower()
    if "namminh" in v or "male" in v:
        return "vi_male"
    return "vi_female"


def _convert_audio_to_target(src_path: str, dst_path: str, speed: float = 1.0, pitch: float = 1.0) -> bool:
    dst = str(dst_path)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    filters = []
    if abs(pitch - 1.0) > 0.01:
        sr = int(round(44100 * pitch))
        at = max(0.55, min(1.85, speed / pitch))
        filters.append(f"aresample=44100,asetrate={sr},aresample=44100,atempo={at:.3f}")
    elif abs(speed - 1.0) > 0.01:
        filters.append(f"atempo={max(0.55, min(1.85, speed)):.3f}")

    cmd = ["ffmpeg", "-y", "-i", src_path]
    if filters:
        cmd += ["-af", ",".join(filters)]
    if dst.lower().endswith(".mp3"):
        cmd += ["-c:a", "libmp3lame", "-b:a", "192k", "-ar", "44100", dst]
    else:
        cmd += ["-c:a", "pcm_s16le", "-ar", "44100", dst]
    pr = subprocess.run(cmd, capture_output=True, timeout=45)
    return pr.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 600


def _synth_gemini(text: str, voice_mode: str, tmp_dir: str) -> Tuple[bool, str]:
    global _RR_IDX
    keys = _get_keys()
    if not keys:
        return False, ""
    voice_name = GEMINI_TTS_VOICES.get(voice_mode, "Kore")
    clean_text = str(text or "").strip()
    if not clean_text:
        return False, ""
    if clean_text[-1] not in ".!?…":
        clean_text += "."

    payload = {
        "contents": [{"role": "user", "parts": [{"text": clean_text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}
            },
        },
    }

    base = "https" "://generativelanguage.googleapis.com/v1beta/models"
    for attempt in range(2):
        with _STATE_LOCK:
            avail = [k for k in keys if k not in _EXHAUSTED_KEYS]
            if not avail:
                return False, ""
            si = _RR_IDX % len(avail)
            _RR_IDX += 1
        ordered = avail[si:] + avail[:si]
        transient = False
        for key in ordered:
            try:
                r = requests.post(
                    f"{base}/{GEMINI_TTS_MODEL}:generateContent?key={urllib.parse.quote(key, safe='')}",
                    json=payload,
                    timeout=45,
                )
                if r.status_code in (401, 403, 429):
                    with _STATE_LOCK:
                        _EXHAUSTED_KEYS.add(key)
                    print(f"  [TTS v2 • Gemini] Key ...{key[-6:]} HTTP {r.status_code} -> doi key/tang tiep.")
                    continue
                if not r.ok:
                    transient = True
                    continue
                rj = r.json() if r.content else {}
                parts = (((rj.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
                inline = None
                for p in parts:
                    if isinstance(p, dict) and (p.get("inlineData") or p.get("inline_data")):
                        inline = p.get("inlineData") or p.get("inline_data")
                        break
                if not inline or not inline.get("data"):
                    transient = True
                    continue
                raw_bytes = base64.b64decode(inline["data"])
                if len(raw_bytes) < 800:
                    transient = True
                    continue
                mime = str(inline.get("mimeType") or inline.get("mime_type") or "audio/L16;codec=pcm;rate=24000").lower()
                if "pcm" in mime or "l16" in mime:
                    m_rate = re.search(r"rate=(\d+)", mime)
                    sr = int(m_rate.group(1)) if m_rate else 24000
                    out_wav = os.path.join(tmp_dir, "gem.wav")
                    with wave.open(out_wav, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(sr)
                        wf.writeframes(raw_bytes)
                    if os.path.getsize(out_wav) > 1000:
                        return True, out_wav
                else:
                    ext = ".mp3" if ("mpeg" in mime or "mp3" in mime) else ".wav"
                    out_p = os.path.join(tmp_dir, "gem" + ext)
                    with open(out_p, "wb") as f:
                        f.write(raw_bytes)
                    if os.path.getsize(out_p) > 800:
                        return True, out_p
            except Exception:
                transient = True
                continue
        if not transient:
            break
        if attempt == 0:
            time.sleep(1.0)
    return False, ""


def _ensure_piper_model() -> str:
    global _PIPER_MODEL, _PIPER_OPEN
    with _STATE_LOCK:
        if _PIPER_OPEN:
            return ""
        if _PIPER_MODEL and os.path.isfile(_PIPER_MODEL):
            return _PIPER_MODEL
    with _PIPER_LOCK:
        cache_dir = os.path.join(os.path.expanduser("~"), ".cache", "2k_piper_voices")
        os.makedirs(cache_dir, exist_ok=True)
        onnx_p = os.path.join(cache_dir, f"{PIPER_VI_MODEL_NAME}.onnx")
        cfg_p = onnx_p + ".json"
        if os.path.isfile(onnx_p) and os.path.getsize(onnx_p) > 5_000_000 and os.path.isfile(cfg_p):
            with _STATE_LOCK:
                _PIPER_MODEL = onnx_p
            return onnx_p
        try:
            for url, dst, min_sz in (
                (f"{PIPER_VI_BASE_URL}/{PIPER_VI_MODEL_NAME}.onnx.json", cfg_p, 100),
                (f"{PIPER_VI_BASE_URL}/{PIPER_VI_MODEL_NAME}.onnx", onnx_p, 5_000_000),
            ):
                tmp_d = dst + ".tmp"
                with requests.get(url, stream=True, timeout=60) as r:
                    r.raise_for_status()
                    with open(tmp_d, "wb") as f:
                        for chunk in r.iter_content(131072):
                            if chunk:
                                f.write(chunk)
                if os.path.getsize(tmp_d) < min_sz:
                    raise RuntimeError("Piper model file too small")
                shutil.move(tmp_d, dst)
            with _STATE_LOCK:
                _PIPER_MODEL = onnx_p
            return onnx_p
        except Exception:
            with _STATE_LOCK:
                _PIPER_OPEN = True
            return ""


def _synth_piper(text: str, tmp_dir: str) -> Tuple[bool, str]:
    global _PIPER_OPEN
    with _STATE_LOCK:
        if _PIPER_OPEN:
            return False, ""
    piper_bin = shutil.which("piper")
    if not piper_bin:
        try:
            import importlib.util as _iu
            if _iu.find_spec("piper") is None:
                # Tu dong cai nhanh piper-tts chi khi Tang 1 Gemini TTS bi het luot
                subprocess.run([sys.executable, "-m", "pip", "install", "-q", "piper-tts"], capture_output=True, timeout=60)
                piper_bin = shutil.which("piper")
                if not piper_bin and _iu.find_spec("piper") is None:
                    with _STATE_LOCK:
                        _PIPER_OPEN = True
                    return False, ""
        except Exception:
            with _STATE_LOCK:
                _PIPER_OPEN = True
            return False, ""
    model_path = _ensure_piper_model()
    if not model_path:
        return False, ""
    out_wav = os.path.join(tmp_dir, "piper.wav")
    cmd = [piper_bin, "--model", model_path, "--output_file", out_wav] if piper_bin else [sys.executable, "-m", "piper", "--model", model_path, "--output_file", out_wav]
    try:
        pr = subprocess.run(cmd, input=(str(text or "").strip() + "\n").encode("utf-8"), capture_output=True, timeout=30)
        if pr.returncode == 0 and os.path.isfile(out_wav) and os.path.getsize(out_wav) > 1000:
            return True, out_wav
    except Exception:
        pass
    with _STATE_LOCK:
        _PIPER_OPEN = True
    return False, ""


def synthesize_sync(text: str, out_path: str, voice: str = "vi-VN-HoaiMyNeural", rate: str = "+4%") -> str:
    vmode = _voice_mode_from_edge_name(voice)
    with tempfile.TemporaryDirectory(prefix="aga_tts_") as td:
        # Tang 1: Gemini Native TTS
        ok, p = _synth_gemini(text, vmode, td)
        if ok and _convert_audio_to_target(p, out_path, speed=1.05, pitch=1.0):
            print(f"  [TTS v2] Da tao giong review tu nhien bang: Gemini Native TTS ({GEMINI_TTS_VOICES.get(vmode)})")
            return "gemini"

        # Tang 2: Piper Neural Offline
        ok, p = _synth_piper(text, td)
        if ok:
            pitch = 0.84 if vmode == "vi_male" else 1.0
            if _convert_audio_to_target(p, out_path, speed=1.06, pitch=pitch):
                print("  [TTS v2] Da tao giong bang: Piper Neural Offline")
                return "piper"

    return ""


class SmartCommunicate:
    def __init__(self, text: str, voice: str = "vi-VN-HoaiMyNeural", rate: str = "+0%", volume: str = "+0%", pitch: str = "+0Hz", **kwargs):
        self.text = str(text or "").strip()
        self.voice = voice
        self.rate = rate
        self.volume = volume
        self.pitch = pitch
        self.kwargs = kwargs

    async def save(self, audio_fname: str, metadata_fname: Optional[str] = None) -> None:
        global _EDGE_OPEN
        eng = await asyncio.to_thread(synthesize_sync, self.text, str(audio_fname), self.voice, self.rate)
        if eng:
            return

        # Tang 3: Edge-TTS goc (timeout 8s + circuit breaker)
        if _ORIG_COMMUNICATE is not None and not _EDGE_OPEN:
            try:
                orig = _ORIG_COMMUNICATE(
                    text=self.text,
                    voice=self.voice,
                    rate=self.rate,
                    volume=self.volume,
                    pitch=self.pitch,
                    **self.kwargs,
                )
                await asyncio.wait_for(orig.save(audio_fname, metadata_fname), timeout=8.0)
                if os.path.isfile(audio_fname) and os.path.getsize(audio_fname) > 400:
                    print("  [TTS v2] Da tao giong bang: Edge-TTS")
                    return
            except Exception:
                _EDGE_OPEN = True

        # Tang 4: gTTS du phong cuoi (co chinh nhip nhanh tu nhien)
        def _run_gtts():
            from gtts import gTTS
            with tempfile.TemporaryDirectory(prefix="aga_gtts_") as td:
                raw_mp3 = os.path.join(td, "raw.mp3")
                gTTS(text=self.text, lang="vi", slow=False).save(raw_mp3)
                vmode = _voice_mode_from_edge_name(self.voice)
                pitch = 0.82 if vmode == "vi_male" else 1.0
                _convert_audio_to_target(raw_mp3, str(audio_fname), speed=1.10, pitch=pitch)
                print("  [TTS v2] Da tao giong du phong bang: gTTS")

        await asyncio.to_thread(_run_gtts)

    async def stream(self):
        with tempfile.TemporaryDirectory(prefix="aga_st_") as td:
            tmp_mp3 = os.path.join(td, "out.mp3")
            await self.save(tmp_mp3)
            data = Path(tmp_mp3).read_bytes()
            yield {"type": "audio", "data": data}


def install_hook() -> None:
    global _ORIG_COMMUNICATE, _HOOKED
    if _HOOKED:
        return
    try:
        import edge_tts
        _ORIG_COMMUNICATE = edge_tts.Communicate
        edge_tts.Communicate = SmartCommunicate
        _HOOKED = True
    except Exception as exc:
        print(f"[TTS v2 WARN] Khong the gan hook edge_tts: {exc}")
