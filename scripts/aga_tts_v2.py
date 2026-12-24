#!/usr/bin/env python3
"""
AI GROUP ACTION v5 - SINGLE-VOICE LOCK TTS ENGINE (aga_tts_v2.py)
- Khoa cung 1 giong doc duy nhat cho toan bo phan canh trong 1 video (khong bao gio lan 2 giong).
- Thu tu uu tien:
  1. Gemini TTS (giong nu tre 'Leda', xoay vong toan bo GEMINI_API_KEYS)
  2. Edge-TTS (vi-VN-HoaiMyNeural) neu tat ca key Gemini TTS cham han muc
  3. gTTS (tieng Viet) du phong cuoi cung
"""

import asyncio
import base64
import os
import random
import re
import subprocess
import time
import urllib.parse
from pathlib import Path
from typing import List, Optional, Tuple

import requests

HTTPS_SCHEME = "https" + "://"
GEMINI_HOST = ".".join(("generativelanguage", "googleapis", "com"))
VERTEX_HOST = ".".join(("aiplatform", "googleapis", "com"))

GEMINI_TTS_MODELS = (
    "gemini-2.5-flash-preview-tts",
    "gemini-2.5-pro-preview-tts",
)
DEFAULT_GEMINI_VOICE = os.environ.get("AGA_GEMINI_TTS_VOICE", "Leda").strip() or "Leda"


def install_hook() -> None:
    """Giu tuong thich nguoc voi cac lenh goi aga_tts_v2.install_hook() trong aga_editor.py."""
    return None


def _cleanup_files(paths: List[Path]) -> None:
    for p in paths:
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass


def _convert_audio_to_mp3(raw_bytes: bytes, mime_type: str, out_mp3: Path) -> bool:
    mime_low = str(mime_type or "").lower()
    is_pcm = any(k in mime_low for k in ("pcm", "l16", "audio/raw"))
    tmp_in = out_mp3.with_suffix(".pcm" if is_pcm else ".raw_audio")
    try:
        tmp_in.write_bytes(raw_bytes)
        if is_pcm:
            m_rate = re.search(r"rate=(\d+)", mime_low)
            sample_rate = m_rate.group(1) if m_rate else "24000"
            cmd = [
                "ffmpeg", "-y",
                "-f", "s16le", "-ar", sample_rate, "-ac", "1",
                "-i", str(tmp_in),
                "-c:a", "libmp3lame", "-q:a", "2",
                str(out_mp3),
            ]
        else:
            cmd = [
                "ffmpeg", "-y",
                "-i", str(tmp_in),
                "-c:a", "libmp3lame", "-q:a", "2",
                str(out_mp3),
            ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
        return proc.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 1500
    except Exception:
        return False
    finally:
        try:
            if tmp_in.exists():
                tmp_in.unlink()
        except Exception:
            pass


def _gemini_tts_one(
    text: str,
    out_mp3: Path,
    keys: List[str],
    cursor: int,
    voice_name: str,
) -> Tuple[bool, int, str]:
    last_err = "Khong co phan hoi am thanh tu Gemini TTS"
    prompt_text = f"Đọc tự nhiên, trẻ trung, ấm áp bằng tiếng Việt: {text}"

    for offset in range(len(keys)):
        idx = (cursor + offset) % len(keys)
        api_key = keys[idx]
        bases = [f"{HTTPS_SCHEME}{GEMINI_HOST}/v1beta/models"]
        if api_key.startswith("AQ."):
            bases.append(f"{HTTPS_SCHEME}{VERTEX_HOST}/v1/publishers/google/models")

        for base in bases:
            key_rejected = False
            for model in GEMINI_TTS_MODELS:
                endpoint = f"{base}/{model}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
                body = {
                    "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
                    "generationConfig": {
                        "responseModalities": ["AUDIO"],
                        "speechConfig": {
                            "voiceConfig": {
                                "prebuiltVoiceConfig": {
                                    "voiceName": voice_name,
                                }
                            }
                        },
                    },
                }
                try:
                    resp = requests.post(endpoint, json=body, timeout=60)
                    if resp.status_code in (401, 403):
                        last_err = f"HTTP {resp.status_code} (Key #{idx + 1})"
                        key_rejected = True
                        break
                    if resp.status_code == 429:
                        last_err = f"HTTP 429 (Key #{idx + 1}, {model})"
                        time.sleep(1.2)
                        continue
                    if resp.status_code == 404:
                        last_err = f"HTTP 404 ({model})"
                        continue
                    if resp.status_code >= 500:
                        last_err = f"HTTP {resp.status_code} server"
                        time.sleep(1.5)
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    parts = (((data.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
                    for part in parts:
                        inline = part.get("inlineData") or part.get("inline_data")
                        if inline and inline.get("data"):
                            raw_audio = base64.b64decode(inline["data"])
                            mime = str(inline.get("mimeType") or inline.get("mime_type") or "audio/L16;codec=pcm;rate=24000")
                            if _convert_audio_to_mp3(raw_audio, mime, out_mp3):
                                return True, (idx + 1) % len(keys), ""
                    last_err = f"Khong co du lieu audio trong phan hoi ({model})"
                except Exception as exc:
                    last_err = str(exc)
                    time.sleep(1.0)
            if not key_rejected:
                break

    return False, cursor, last_err


def _synthesize_all_gemini(texts: List[str], out_dir: Path, voice_name: str) -> Optional[Tuple[str, List[Path]]]:
    keys_csv = os.environ.get("GEMINI_API_KEYS", "").strip()
    keys = [k.strip() for k in keys_csv.split(",") if k.strip()]
    if not keys:
        return None

    cursor = random.randint(0, len(keys) - 1)
    mp3_paths: List[Path] = []
    for i, txt in enumerate(texts, start=1):
        out_mp3 = out_dir / f"scene_{i:02d}.mp3"
        ok, cursor, err = _gemini_tts_one(txt, out_mp3, keys, cursor, voice_name)
        if not ok:
            print(f"  [TTS WARN] Gemini TTS ({voice_name}) loi o canh #{i} ({err}) -> chuyen dong bo sang Edge-TTS.")
            _cleanup_files(mp3_paths + [out_mp3])
            return None
        mp3_paths.append(out_mp3)
        time.sleep(0.4)

    return f"gemini-tts:{voice_name}", mp3_paths


def _synthesize_all_edge(texts: List[str], out_dir: Path, voice: str, rate: str) -> Optional[Tuple[str, List[Path]]]:
    try:
        import edge_tts
    except Exception as exc:
        print(f"  [TTS WARN] Khong nap duoc edge-tts: {exc}")
        return None

    mp3_paths: List[Path] = [out_dir / f"scene_{i:02d}.mp3" for i in range(1, len(texts) + 1)]

    async def _run_batch() -> None:
        for txt, path in zip(texts, mp3_paths):
            last_exc: Optional[Exception] = None
            for attempt in range(3):
                try:
                    comm = edge_tts.Communicate(text=txt, voice=voice, rate=rate)
                    await comm.save(str(path))
                    if path.exists() and path.stat().st_size > 1500:
                        last_exc = None
                        break
                except Exception as exc:
                    last_exc = exc
                    await asyncio.sleep(1.2 * (attempt + 1))
            if last_exc is not None or not path.exists() or path.stat().st_size <= 1500:
                raise RuntimeError(f"Edge-TTS that bai: {last_exc}")

    try:
        asyncio.run(_run_batch())
        return f"edge-tts:{voice}", mp3_paths
    except Exception as exc:
        print(f"  [TTS WARN] Edge-TTS ({voice}) that bai ({exc}) -> chuyen sang gTTS.")
        _cleanup_files(mp3_paths)
        return None


def _synthesize_all_gtts(texts: List[str], out_dir: Path) -> Optional[Tuple[str, List[Path]]]:
    try:
        from gtts import gTTS
    except Exception as exc:
        print(f"  [TTS WARN] Khong nap duoc gTTS: {exc}")
        return None

    mp3_paths: List[Path] = []
    try:
        for i, txt in enumerate(texts, start=1):
            out_mp3 = out_dir / f"scene_{i:02d}.mp3"
            gTTS(text=txt, lang="vi").save(str(out_mp3))
            if not out_mp3.exists() or out_mp3.stat().st_size <= 1000:
                raise RuntimeError(f"File gTTS canh #{i} rong")
            mp3_paths.append(out_mp3)
        return "gtts:vi", mp3_paths
    except Exception as exc:
        print(f"  [TTS WARN] gTTS that bai: {exc}")
        _cleanup_files(mp3_paths)
        return None


def synthesize_scenes_locked(
    texts: List[str],
    out_dir: Path,
    voice: str = "vi-VN-HoaiMyNeural",
    rate: str = "+6%",
) -> Tuple[str, List[Path]]:
    """
    Tao file MP3 cho toan bo danh sach loi thoai voi 1 giong doc duy nhat.
    Neu engine uu tien loi o bat ky canh nao, xoa sach ban do va tao lai toan bo bang engine du phong.
    """
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    clean_texts = [str(t or "").strip() for t in texts if str(t or "").strip()]
    if not clean_texts:
        raise RuntimeError("Danh sach loi thoai rong, khong the tao TTS.")

    res = _synthesize_all_gemini(clean_texts, target_dir, DEFAULT_GEMINI_VOICE)
    if res is not None:
        return res

    res = _synthesize_all_edge(clean_texts, target_dir, voice, rate)
    if res is not None:
        return res

    res = _synthesize_all_gtts(clean_texts, target_dir)
    if res is not None:
        return res

    raise RuntimeError("Toan bo cac bo tao giong doc (Gemini TTS, Edge-TTS, gTTS) deu that bai.")
