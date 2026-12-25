#!/usr/bin/env python3
"""
AI GROUP ACTION v6.0 - AI 2 PRO REMIX DIRECTOR, CAPCUT-STYLE EFFECTS & SELF-LEARNING CORE
Nang cap v6.0 (Phan 3):
  1. Va lo hong tu hoc (Yeu cau #1):
     - Doc truc tiep Playbook AI2 + Top 3 Thang/Thua + Thi nghiem A/B tuan + Gia thuyet cua AI 1.
     - Luu nguoc tron bo The ADN thuc te (cau Hook that AI 2 doc + ma goi hieu ung) len /api/v6/video-dna.
  2. Kho hieu ung CapCut-Style nhe CPU (100% sach ban quyen, 0 dong):
     - 5 goi chuyen canh muot FFmpeg xfade (10 kieu chuyen canh) voi cong thuc bu khung hinh khong lech tieng.
     - Thu vien am thanh SFX tu sinh (pop cho Hook, whoosh cho chuyen canh, chime cho canh chot CTA).
     - Phu de dong Karaoke Highlight (to vang cum tu dang doc, khong giat toa do).
     - 4 bo loc mau theo ngach (warm_bright, korean_minimal, fresh_green, cinematic_cozy).
     - Ho tro khung chia doi TRUOC / SAU (Split Before-After) khi co 2 clip doi lap.
  3. Giu nguyen 100% rao chan an toan v5.1:
     - Hard Guard AFFILIATE (cam MOMENT_BANK tu Canh 2 den Canh cuoi CTA).
     - Aesthetic Gate loai canh kho xuong bua bon + Auto-Retry 100% ANCHOR neu Semantic QA cham FAILED.
     - Khoa cung 1 giong doc Leda (aga_tts_v2) + loai bo link URL trong caption.
"""

import argparse
import array
import base64
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import edge_tts
import aga_tts_v2
aga_tts_v2.install_hook()
import requests
from PIL import Image, ImageDraw, ImageFont

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT_DIR / "config"
ASSETS_DIR = ROOT_DIR / "assets"
FONT_CACHE_DIR = ASSETS_DIR / "fonts"
BGM_DIR = ASSETS_DIR / "bgm"

HTTPS_SCHEME = "https" + "://"
GEMINI_HOST = ".".join(("generativelanguage", "googleapis", "com"))
VERTEX_HOST = ".".join(("aiplatform", "googleapis", "com"))
TG_API_HOST = ".".join(("api", "telegram", "org"))
GH_HOST = ".".join(("github", "com"))
BE_VIETNAM_FONT_URL = (
    f"{HTTPS_SCHEME}{GH_HOST}/google/fonts/raw/main/ofl/bevietnampro/BeVietnamPro-Bold.ttf"
)

URL_REGEX = re.compile(r"https?://\S+|www\.\S+|shopee\.vn/\S+|shp\.ee/\S+", re.IGNORECASE)
SOCIAL_DOMAINS = (
    ".".join(("tiktok", "com")),
    ".".join(("douyin", "com")),
    ".".join(("iesdouyin", "com")),
    ".".join(("facebook", "com")),
    ".".join(("fb", "watch")),
    ".".join(("instagram", "com")),
    ".".join(("youtube", "com")),
    ".".join(("youtu", "be")),
    ".".join(("pinterest", "com")),
    ".".join(("pin", "it")),
    ".".join(("sv", "shopee", "vn")),
    ".".join(("shp", "ee")),
)

# ============================================================================
# KHO HIEU UNG CAPCUT-STYLE v6 (DA KIEM CHUNG SACH 100% TREN FFMPEG CPU)
# ============================================================================

COLOR_PRESETS: Dict[str, str] = {
    "warm_bright": (
        "eq=contrast=1.05:brightness=0.015:saturation=1.10,"
        "colorbalance=rs=0.025:gs=0.010:bs=-0.015,"
        "unsharp=5:5:0.65:5:5:0.0"
    ),
    "korean_minimal": (
        "eq=contrast=1.02:brightness=0.030:saturation=0.96,"
        "colorbalance=rs=0.012:gs=0.008:bs=0.010,"
        "unsharp=5:5:0.50:5:5:0.0"
    ),
    "fresh_green": (
        "eq=contrast=1.06:brightness=0.012:saturation=1.14,"
        "colorbalance=rs=-0.008:gs=0.030:bs=0.005,"
        "unsharp=5:5:0.70:5:5:0.0"
    ),
    "cinematic_cozy": (
        "eq=contrast=1.09:brightness=0.005:saturation=1.08,"
        "colorbalance=rs=0.038:gs=0.012:bs=-0.028,"
        "unsharp=5:5:0.65:5:5:0.0"
    ),
}

TRANSITION_PACKS: Dict[str, List[str]] = {
    "cut_clean": [],
    "whip_slide": ["slideleft", "smoothup", "slideright", "smoothleft"],
    "glow_fade": ["fadewhite", "dissolve", "fade", "smoothup"],
    "dynamic_reveal": ["wipeleft", "circleopen", "wiperight", "smoothup", "radial"],
    "mix_pro": ["slideleft", "fadewhite", "smoothup", "wipeleft", "circleopen", "dissolve", "slideright", "smoothleft"],
}

STYLE_PACKS: Dict[str, Dict[str, Any]] = {
    "capcut_fast_sfx_karaoke": {
        "transition_pack": "whip_slide",
        "color_preset": "warm_bright",
        "has_sfx": True,
        "has_karaoke_sub": True,
        "bgm_mood": "lofi_warm_acoustic",
        "desc": "Nhịp nhanh bắt mắt kiểu CapCut, trượt mượt + SFX + phụ đề Karaoke vàng nổi bật (rất hợp đồ decor/nội thất).",
    },
    "aesthetic_glow_clean": {
        "transition_pack": "glow_fade",
        "color_preset": "korean_minimal",
        "has_sfx": True,
        "has_karaoke_sub": True,
        "bgm_mood": "lofi_warm_acoustic",
        "desc": "Tông kem sáng Hàn Quốc, chuyển cảnh sáng nhẹ + SFX êm + Karaoke sạch mắt (hợp phòng ngủ/góc bàn tối giản).",
    },
    "fresh_nature_reveal": {
        "transition_pack": "dynamic_reveal",
        "color_preset": "fresh_green",
        "has_sfx": True,
        "has_karaoke_sub": True,
        "bgm_mood": "lofi_warm_acoustic",
        "desc": "Tông xanh tươi trong trẻo, chuyển cảnh mở màn biến hóa + SFX + Karaoke (hợp cây cảnh, góc cửa sổ, ban công).",
    },
    "cozy_story_pro": {
        "transition_pack": "mix_pro",
        "color_preset": "cinematic_cozy",
        "has_sfx": True,
        "has_karaoke_sub": True,
        "bgm_mood": "lofi_warm_acoustic",
        "desc": "Tông đèn vàng ấm chill, phối đa dạng 8 hiệu ứng chuyển cảnh + SFX + Karaoke (hợp cải tạo phòng trọ buổi tối).",
    },
    "standard_v5_clean": {
        "transition_pack": "cut_clean",
        "color_preset": "warm_bright",
        "has_sfx": False,
        "has_karaoke_sub": False,
        "bgm_mood": "lofi_warm_acoustic",
        "desc": "Cắt cảnh dứt khoát nguyên bản v5, không SFX, phụ đề trắng tĩnh (dùng làm nhóm đối chứng A/B).",
    },
}


def load_json_file(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def safe_json_loads(raw: Any, default: Any = None) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    text = str(raw).strip()
    if not text:
        return default
    text = re.sub(r"^```json\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^```\s*", "", text)
    text = re.sub(r"```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", text, flags=re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except json.JSONDecodeError:
                return default
        return default


def run_cmd(cmd: List[str], check: bool = True, timeout: int = 300) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "")[-1400:]
        raise RuntimeError(f"Lenh that bai ({cmd[0]}): {err_tail}")
    return proc


def ffprobe_media(path: Path) -> Dict[str, Any]:
    proc = run_cmd(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        check=False,
        timeout=30,
    )
    if proc.returncode != 0:
        return {"ok": False, "duration": 0.0, "has_video": False, "has_audio": False, "width": 0, "height": 0}
    info = safe_json_loads(proc.stdout, {})
    streams = info.get("streams") or []
    fmt = info.get("format") or {}
    duration = float(fmt.get("duration") or 0.0)
    has_video = any(s.get("codec_type") == "video" for s in streams)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    return {
        "ok": duration > 0.1,
        "duration": duration,
        "has_video": has_video,
        "has_audio": has_audio,
        "width": int(v_stream.get("width") or 0),
        "height": int(v_stream.get("height") or 0),
    }


def hex_to_rgba(hex_color: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    h = str(hex_color or "#F8F5F0").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except Exception:
        r, g, b = 248, 245, 240
    return (r, g, b, alpha)


def resolve_bold_font() -> str:
    FONT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached_font = FONT_CACHE_DIR / "BeVietnamPro-Bold.ttf"
    if cached_font.exists() and cached_font.stat().st_size > 10_000:
        return str(cached_font)
    try:
        r = requests.get(BE_VIETNAM_FONT_URL, timeout=20)
        if r.status_code == 200 and len(r.content) > 10_000:
            cached_font.write_bytes(r.content)
            return str(cached_font)
    except Exception as exc:
        print(f"[WARN] Khong tai duoc BeVietnamPro-Bold.ttf ({exc}), chuyen font he thong.")

    candidates = [
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return ""


def generate_warm_lofi_bgm(out_wav: Path, duration_sec: float = 32.0) -> Path:
    """Tao nhac nen Lo-fi hop am Rhodes am em, 100% sach ban quyen."""
    sr = 22050
    total_samples = int(max(8.0, duration_sec) * sr)
    chords = [
        (174.61, 220.00, 261.63, 329.63),
        (164.81, 196.00, 246.94, 293.66),
        (146.83, 174.61, 220.00, 261.63),
        (130.81, 164.81, 220.00, 293.66),
    ]
    chord_sec = 2.5
    chord_samples = int(chord_sec * sr)
    raw_wav = out_wav.with_suffix(".raw.wav")

    frames = bytearray()
    two_pi = 2.0 * math.pi
    for i in range(total_samples):
        c_idx = (i // chord_samples) % len(chords)
        local_i = i % chord_samples
        t_local = local_i / sr
        t_global = i / sr

        env = 1.0
        if t_local < 0.18:
            env = t_local / 0.18
        elif t_local > chord_sec - 0.25:
            env = max(0.0, (chord_sec - t_local) / 0.25)
        env *= math.exp(-0.28 * t_local)

        trem = 0.88 + 0.12 * math.sin(two_pi * 2.2 * t_global)
        val = 0.0
        for freq in chords[c_idx]:
            val += math.sin(two_pi * freq * t_global) * 0.20
            val += math.sin(two_pi * (freq * 2.0) * t_global) * 0.045
        sample_f = max(-0.95, min(0.95, val * env * trem * 0.72))
        frames += struct.pack("<h", int(sample_f * 32767))

    with wave.open(str(raw_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))

    run_cmd(
        [
            "ffmpeg", "-y", "-i", str(raw_wav),
            "-af", "lowpass=f=1700,aecho=0.8:0.75:55:0.22,aresample=44100",
            "-ac", "2", "-c:a", "pcm_s16le", str(out_wav),
        ],
        timeout=45,
    )
    try:
        raw_wav.unlink()
    except Exception:
        pass
    return out_wav


def generate_sfx_track(
    out_wav: Path,
    total_dur: float,
    transition_times: List[float],
    hook_time: float = 0.06,
    cta_time: Optional[float] = None,
) -> Path:
    """
    Thu vien SFX tu sinh 0 dong (sach ban quyen 100%, khong nang CPU):
      - Pop nhe khi Hook Banner bat len (t = hook_time)
      - Whoosh luot gio diu tai tung moc chuyen canh (transition_times)
      - Chime am nhe o canh chot CTA (cta_time)
    Ghep truc tiep vao 1 track WAV duy nhat de FFmpeg tron gon bang 1 input.
    """
    sr = 22050
    total_n = max(1, int(round((total_dur + 0.5) * sr)))
    buf = [0.0] * total_n
    two_pi = 2.0 * math.pi

    def _add_pop(t_sec: float, gain: float = 0.28) -> None:
        start_i = int(round(max(0.0, t_sec) * sr))
        dur_n = int(round(0.11 * sr))
        phase = 0.0
        for k in range(dur_n):
            idx = start_i + k
            if idx >= total_n:
                break
            u = k / max(1, dur_n)
            freq = 320.0 + 520.0 * (u ** 0.7)
            phase += two_pi * freq / sr
            env = math.sin(math.pi * u) * math.exp(-5.0 * u)
            buf[idx] += math.sin(phase) * env * gain

    def _add_whoosh(t_sec: float, gain: float = 0.22) -> None:
        start_i = int(round(max(0.0, t_sec - 0.06) * sr))
        dur_n = int(round(0.28 * sr))
        rng = random.Random(int(t_sec * 1000) + 42)
        lp = 0.0
        lp2 = 0.0
        for k in range(dur_n):
            idx = start_i + k
            if idx >= total_n:
                break
            u = k / max(1, dur_n)
            white = rng.uniform(-1.0, 1.0)
            # Loc thong thap dong (alpha tang roi giam tao cam giac luot gio em)
            alpha = 0.04 + 0.22 * math.sin(math.pi * u)
            lp = lp + alpha * (white - lp)
            lp2 = lp2 + 0.35 * (lp - lp2)
            env = (math.sin(math.pi * u) ** 1.35)
            buf[idx] += (lp - 0.45 * lp2) * env * gain

    def _add_chime(t_sec: float, gain: float = 0.16) -> None:
        start_i = int(round(max(0.0, t_sec) * sr))
        dur_n = int(round(0.45 * sr))
        for k in range(dur_n):
            idx = start_i + k
            if idx >= total_n:
                break
            u = k / max(1, dur_n)
            t_loc = k / sr
            attack = min(1.0, u / 0.05)
            decay = math.exp(-5.5 * u)
            sig = 0.6 * math.sin(two_pi * 587.33 * t_loc) + 0.4 * math.sin(two_pi * 880.0 * t_loc)
            buf[idx] += sig * attack * decay * gain

    _add_pop(hook_time)
    for tt in transition_times:
        _add_whoosh(tt)
    if cta_time is not None and cta_time > 1.0:
        _add_chime(cta_time)

    pcm = array.array("h", (int(max(-0.95, min(0.95, s)) * 32767) for s in buf))
    raw_wav = out_wav.with_suffix(".sfx_raw.wav")
    with wave.open(str(raw_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    run_cmd(
        [
            "ffmpeg", "-y", "-i", str(raw_wav),
            "-af", "highpass=f=180,lowpass=f=4200,aresample=44100",
            "-ac", "2", "-c:a", "pcm_s16le", str(out_wav),
        ],
        timeout=45,
    )
    try:
        raw_wav.unlink()
    except Exception:
        pass
    return out_wav


class WorkerClient:
    def __init__(self, base_url: str, auth_secret: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {auth_secret}",
                "Content-Type": "application/json",
            }
        )

    def request(
        self, method: str, path: str, params: Optional[dict] = None, payload: Optional[dict] = None
    ) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        for attempt in range(3):
            try:
                resp = self.session.request(method, url, params=params, json=payload, timeout=30)
                if resp.status_code >= 500 and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                if attempt == 2:
                    raise RuntimeError(f"Worker API loi [{method} {path}]: {exc}") from exc
                time.sleep(2)
        return {}

    def get(self, path: str, params: Optional[dict] = None) -> Dict[str, Any]:
        return self.request("GET", path, params=params)

    def post(self, path: str, payload: dict) -> Dict[str, Any]:
        return self.request("POST", path, payload=payload)

    def patch(self, path: str, payload: dict) -> Dict[str, Any]:
        return self.request("PATCH", path, payload=payload)

    def delete(self, path: str) -> Dict[str, Any]:
        return self.request("DELETE", path)

    def notify(self, tier: str, message: str) -> None:
        try:
            self.post("/api/telegram/notify", {"tier": tier, "message": message})
        except Exception as exc:
            print(f"[WARN] Khong gui duoc Telegram ({tier}): {exc}")

    def enqueue_ai5_task(
        self, task_type: str, requested_by: str, priority: int, payload: dict, dedupe: bool = True
    ) -> None:
        try:
            self.post(
                "/api/ai5/tasks",
                {
                    "task_type": task_type,
                    "requested_by": requested_by,
                    "priority": priority,
                    "payload_json": payload,
                    "dedupe_pending": dedupe,
                },
            )
        except Exception as exc:
            print(f"[WARN] Khong tao duoc phieu AI 5 ({task_type}): {exc}")


class GeminiMultimodalRotator:
    FALLBACK_MODELS = [
        "gemini-2.5-flash",
        "gemini-3-flash-preview",
        "gemini-2.5-flash-lite",
        "gemini-3.1-flash-lite",
    ]

    def __init__(self, api_keys_csv: str):
        self.keys = [k.strip() for k in api_keys_csv.split(",") if k.strip()]
        if not self.keys:
            raise ValueError("Thieu bien moi truong GEMINI_API_KEYS")
        self.cursor = random.randint(0, len(self.keys) - 1)
        self._model_cache: Dict[str, List[str]] = {}

    def _discover_models(self, api_key: str) -> List[str]:
        if api_key in self._model_cache:
            return self._model_cache[api_key]
        base = f"{HTTPS_SCHEME}{GEMINI_HOST}/v1beta/models"
        try:
            r = requests.get(
                f"{base}?key={urllib.parse.quote(api_key, safe='')}&pageSize=100",
                timeout=12,
            )
            if r.ok:
                skip = (
                    "embedding", "aqa", "imagen", "veo", "tts", "audio",
                    "live", "robotics", "computer-use", "image", "deep-research", "learnlm", "gemma",
                )
                ranked = []
                for m in (r.json() or {}).get("models") or []:
                    if "generateContent" not in (m.get("supportedGenerationMethods") or []):
                        continue
                    name = str(m.get("name") or "").replace("models/", "")
                    low = name.lower()
                    if "gemini" not in low or any(b in low for b in skip):
                        continue
                    sc = 100 if "flash" in low else (30 if "pro" in low else 0)
                    if "flash-lite" in low:
                        sc -= 10
                    vm = re.search(r"gemini-(\d+)(?:\.(\d+))?", low)
                    if vm:
                        sc += int(vm.group(1)) * 25 + int(vm.group(2) or 0) * 4
                    if "preview" in low or "exp" in low:
                        sc -= 8
                    if sc > 0:
                        ranked.append((sc, name))
                ranked.sort(key=lambda x: x[0], reverse=True)
                picked = [n for _, n in ranked[:6]]
                if picked:
                    self._model_cache[api_key] = picked
                    return picked
        except Exception:
            pass
        self._model_cache[api_key] = list(self.FALLBACK_MODELS)
        return self._model_cache[api_key]

    def call_json(
        self,
        system_prompt: str,
        user_parts: List[Dict[str, Any]],
        temperature: float = 0.25,
        preferred_model: str = "gemini-2.5-flash",
    ) -> Dict[str, Any]:
        last_error = "Khong co phan hoi hop le tu Gemini"

        for offset in range(len(self.keys)):
            idx = (self.cursor + offset) % len(self.keys)
            api_key = self.keys[idx]
            discovered = self._discover_models(api_key)
            models = ([preferred_model] if preferred_model in discovered else []) + [
                m for m in discovered if m != preferred_model
            ]
            bases = [f"{HTTPS_SCHEME}{GEMINI_HOST}/v1beta/models"]
            if api_key.startswith("AQ."):
                bases.append(f"{HTTPS_SCHEME}{VERTEX_HOST}/v1/publishers/google/models")

            for base in bases:
                key_rejected = False
                for model in models:
                    endpoint = f"{base}/{model}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
                    body = {
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [{"role": "user", "parts": user_parts}],
                        "generationConfig": {
                            "temperature": temperature,
                            "responseMimeType": "application/json",
                        },
                    }
                    try:
                        resp = requests.post(endpoint, json=body, timeout=110)
                        if resp.status_code in (401, 403):
                            last_error = f"HTTP {resp.status_code} (Key #{idx + 1})"
                            key_rejected = True
                            break
                        if resp.status_code == 429:
                            last_error = f"HTTP 429 (Key #{idx + 1}, {model})"
                            time.sleep(1.5)
                            continue
                        if resp.status_code == 404:
                            last_error = f"HTTP 404 ({model})"
                            continue
                        if resp.status_code >= 500:
                            last_error = f"HTTP {resp.status_code} Gemini server"
                            time.sleep(2)
                            continue
                        resp.raise_for_status()
                        data = resp.json()
                        text = data["candidates"][0]["content"]["parts"][0]["text"]
                        parsed = safe_json_loads(text)
                        if isinstance(parsed, dict):
                            self.cursor = (idx + 1) % len(self.keys)
                            return parsed
                        last_error = f"JSON khong hop le tu {model}: {text[:180]}"
                    except Exception as exc:
                        last_error = str(exc)
                        time.sleep(1.5)
                if not key_rejected:
                    break

        raise RuntimeError(f"Toan bo Gemini keys/models that bai: {last_error}")


class MediaDownloader:
    def __init__(self, dl_server_url: str = "", tg_bot_token: str = ""):
        self.dl_server_url = dl_server_url.rstrip("/")
        self.tg_bot_token = tg_bot_token.strip()
        self.server_awake = False

    def wake_dl_server(self) -> None:
        if not self.dl_server_url or self.server_awake:
            return
        print(f"[MEDIA] Danh thuc DL server: {self.dl_server_url}")
        for _ in range(3):
            try:
                r = requests.get(f"{self.dl_server_url}/health", timeout=25)
                if r.status_code < 500:
                    self.server_awake = True
                    return
            except Exception:
                try:
                    requests.get(self.dl_server_url, timeout=25)
                    self.server_awake = True
                    return
                except Exception:
                    time.sleep(4)

    def download_tg_file(self, file_id: str, target_path: Path) -> bool:
        """Tai clip khoanh khac hoac FULL_ANCHOR tu Telegram Storage trong ~1 giay."""
        if not self.tg_bot_token or not file_id:
            return False
        tg_base = f"{HTTPS_SCHEME}{TG_API_HOST}"
        try:
            r_gf = requests.get(
                f"{tg_base}/bot{self.tg_bot_token}/getFile",
                params={"file_id": file_id},
                timeout=25,
            )
            gf_js = r_gf.json() if r_gf.content else {}
            if not r_gf.ok or not gf_js.get("ok"):
                print(f"  [WARN] Telegram getFile that bai: {gf_js}")
                return False
            f_path = (gf_js.get("result") or {}).get("file_path")
            if not f_path:
                return False
            r_dl = requests.get(
                f"{tg_base}/file/bot{self.tg_bot_token}/{f_path}",
                stream=True,
                timeout=60,
            )
            if not r_dl.ok:
                return False
            with target_path.open("wb") as f:
                for chunk in r_dl.iter_content(131072):
                    if chunk:
                        f.write(chunk)
            return target_path.exists() and target_path.stat().st_size > 5_000 and ffprobe_media(target_path)["has_video"]
        except Exception as exc:
            print(f"  [WARN] Loi tai file tu Telegram Storage: {exc}")
            return False

    @staticmethod
    def _is_likely_image_url(url: str) -> bool:
        low = str(url or "").lower().split("?")[0]
        if low.startswith("tgfile://"):
            return False
        if any(low.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", "_tn")):
            return True
        if ("img" + "." + "susercontent" + "." + "com") in low or ("cf" + "." + "shopee" + "." + "vn/file/") in low:
            return True
        return False

    def _is_social_url(self, url: str) -> bool:
        host = urlparse(url).netloc.lower()
        low = url.lower()
        if ("shopee" + "." + "vn/universal-link") in low or ("shopee" + "." + "vn/video") in low:
            return True
        return any(d in host for d in SOCIAL_DOMAINS)

    def _download_via_dl_server(self, url: str, target_path: Path) -> bool:
        if not self.dl_server_url:
            return False
        self.wake_dl_server()
        endpoints = [
            ("POST", f"{self.dl_server_url}/api/download", {"url": url}),
            ("POST", f"{self.dl_server_url}/download", {"url": url}),
            ("GET", f"{self.dl_server_url}/api/info", {"url": url}),
        ]
        for method, ep, data in endpoints:
            try:
                if method == "POST":
                    resp = requests.post(ep, json=data, timeout=75, stream=True)
                else:
                    resp = requests.get(ep, params=data, timeout=75, stream=True)
                if resp.status_code != 200:
                    continue
                ctype = resp.headers.get("Content-Type", "").lower()
                if "video" in ctype or "octet-stream" in ctype:
                    with target_path.open("wb") as f:
                        for chunk in resp.iter_content(chunk_size=131072):
                            if chunk:
                                f.write(chunk)
                    if target_path.stat().st_size > 20_000:
                        return True
                elif "json" in ctype:
                    payload = resp.json()
                    direct = (
                        payload.get("video_url")
                        or payload.get("download_url")
                        or payload.get("url")
                        or (payload.get("data") or {}).get("url")
                    )
                    if direct and isinstance(direct, str) and direct.startswith("http"):
                        return self._download_direct_file(direct, target_path)
            except Exception:
                continue
        return False

    def _download_via_ytdlp(self, url: str, target_path: Path) -> bool:
        if not shutil.which("yt-dlp"):
            return False
        try:
            run_cmd(
                [
                    "yt-dlp",
                    "-f",
                    "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
                    "--merge-output-format",
                    "mp4",
                    "--no-playlist",
                    "-o",
                    str(target_path),
                    url,
                ],
                check=True,
                timeout=120,
            )
            return target_path.exists() and target_path.stat().st_size > 20_000
        except Exception as exc:
            print(f"[WARN] yt-dlp khong tai duoc {url[:60]}: {exc}")
            return False

    def _download_direct_file(self, url: str, target_path: Path) -> bool:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        }
        try:
            resp = requests.get(url, headers=headers, timeout=60, stream=True, allow_redirects=True)
            if resp.status_code != 200:
                return False
            with target_path.open("wb") as f:
                for chunk in resp.iter_content(chunk_size=131072):
                    if chunk:
                        f.write(chunk)
            return target_path.exists() and target_path.stat().st_size > 5_000
        except Exception as exc:
            print(f"[WARN] Loi tai truc tiep {url[:60]}: {exc}")
            return False

    def _image_to_motion_clip(self, img_path: Path, out_mp4: Path, width: int, height: int, dur: float = 5.0) -> bool:
        try:
            frames = int(dur * 30)
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},"
                f"zoompan=z='min(1+0.0005*on,1.07)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps=30"
            )
            run_cmd(
                [
                    "ffmpeg", "-y", "-loop", "1", "-i", str(img_path),
                    "-vf", vf, "-t", str(dur),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(out_mp4),
                ],
                check=True,
                timeout=90,
            )
            return out_mp4.exists() and ffprobe_media(out_mp4)["has_video"]
        except Exception as exc:
            print(f"[WARN] Khong chuyen anh thanh clip duoc: {exc}")
            return False

    def fetch_anchor_clips(
        self,
        raw_urls: List[str],
        work_dir: Path,
        width: int,
        height: int,
        max_items: int = 6,
    ) -> List[Dict[str, Any]]:
        clips: List[Dict[str, Any]] = []
        raw_dir = work_dir / "raw_media"
        raw_dir.mkdir(parents=True, exist_ok=True)

        ordered_urls = sorted(
            [str(u).strip() for u in raw_urls if isinstance(u, str) and str(u).strip()],
            key=lambda u: 1 if self._is_likely_image_url(u) else 0,
        )

        idx = 0
        for url in ordered_urls:
            if len(clips) >= max_items:
                break
            idx += 1
            clip_id = f"anchor_{idx:02d}"
            out_mp4 = raw_dir / f"{clip_id}.mp4"
            tmp_file = raw_dir / f"{clip_id}_dl.tmp"

            if url.startswith("tgfile://"):
                fid = url[len("tgfile://"):].strip()
                downloaded = self.download_tg_file(fid, tmp_file)
            elif os.path.isfile(url):
                shutil.copy(url, tmp_file)
                downloaded = True
            elif self._is_social_url(url):
                downloaded = self._download_via_dl_server(url, tmp_file) or self._download_via_ytdlp(url, tmp_file)
            else:
                downloaded = self._download_direct_file(url, tmp_file)
                if not downloaded and self.dl_server_url:
                    downloaded = self._download_via_dl_server(url, tmp_file)

            if not downloaded or not tmp_file.exists():
                continue

            is_image = False
            try:
                with Image.open(tmp_file) as im:
                    im.verify()
                is_image = True
            except Exception:
                is_image = False

            if is_image:
                ok = self._image_to_motion_clip(tmp_file, out_mp4, width, height, dur=5.0)
                if not ok:
                    continue
            else:
                info = ffprobe_media(tmp_file)
                if not info["has_video"]:
                    continue
                shutil.move(str(tmp_file), str(out_mp4))

            meta = ffprobe_media(out_mp4)
            if meta["ok"] and meta["has_video"] and meta["duration"] >= 1.2:
                clips.append(
                    {
                        "clip_id": clip_id,
                        "clip_role": "ANCHOR",
                        "moment_id": None,
                        "moment_role": "ANCHOR",
                        "visual_description": "",
                        "path": str(out_mp4),
                        "source_url": url,
                        "duration_sec": round(meta["duration"], 2),
                        "is_from_image": is_image,
                    }
                )
                print(f"  [MEDIA • ANCHOR] San sang {clip_id}: {meta['duration']:.1f}s (image={is_image})")

        return clips


def fetch_ai2_learning_context(worker: WorkerClient, page_id: str) -> Dict[str, Any]:
    """
    v6 (Yeu cau #1): Ket noi Playbook + Top 3 Thang/Thua + Thi nghiem A/B tuan vao thang AI 2.
    """
    ctx: Dict[str, Any] = {
        "niche_group": "HOME_DECOR",
        "playbook_rules": [],
        "top_winners": [],
        "bottom_losers": [],
        "active_experiment": None,
    }
    try:
        cfg = (worker.get("/api/v6/config", params={"page_id": page_id}).get("data")) or {}
        if cfg.get("niche_group"):
            ctx["niche_group"] = str(cfg["niche_group"]).upper()
    except Exception as exc:
        print(f"[WARN] AI 2 khong doc duoc /api/v6/config ({exc}) -> dung mac dinh HOME_DECOR.")

    try:
        pb = worker.get("/api/playbook", params={"target_ai": "AI2"}).get("data") or []
        ctx["playbook_rules"] = [
            {
                "rule_code": r.get("rule_code"),
                "category": r.get("category"),
                "rule_text": r.get("rule_text"),
                "confidence": r.get("confidence_score"),
            }
            for r in pb
        ]
    except Exception as exc:
        print(f"[WARN] AI 2 khong doc duoc Playbook: {exc}")

    try:
        tb = worker.get("/api/v6/top-bottom", params={"page_id": page_id, "days": 30, "limit": 3})
        ctx["top_winners"] = [
            {
                "title": w.get("title_internal") or "",
                "actual_hook": w.get("actual_hook_text") or "",
                "render_style_code": w.get("render_style_code") or "standard_v5",
                "transition_pack": w.get("transition_pack") or "cut_clean",
                "color_preset": w.get("color_preset") or "warm_bright",
                "has_sfx": bool(w.get("has_sfx")),
                "has_karaoke_sub": bool(w.get("has_karaoke_sub")),
                "views_total": w.get("views_total") or 0,
                "retention_3s_pct": w.get("retention_3s_pct") or 0,
                "completion_rate_pct": w.get("completion_rate_pct") or 0,
            }
            for w in (tb.get("top_winners") or [])
        ]
        ctx["bottom_losers"] = [
            {
                "title": l.get("title_internal") or "",
                "actual_hook": l.get("actual_hook_text") or "",
                "render_style_code": l.get("render_style_code") or "standard_v5",
                "views_total": l.get("views_total") or 0,
                "retention_3s_pct": l.get("retention_3s_pct") or 0,
            }
            for l in (tb.get("bottom_losers") or [])
        ]
    except Exception as exc:
        print(f"[WARN] AI 2 khong doc duoc /api/v6/top-bottom: {exc}")

    try:
        exps = worker.get("/api/v6/experiments", params={"page_id": page_id, "status": "ACTIVE", "limit": 1}).get("data") or []
        if exps:
            ctx["active_experiment"] = exps[0]
    except Exception as exc:
        print(f"[WARN] AI 2 khong doc duoc /api/v6/experiments: {exc}")

    return ctx


def synthesize_scene_voiceover(
    scenes: List[Dict[str, Any]],
    brand_audio: Dict[str, Any],
    work_dir: Path,
) -> Tuple[Path, List[Dict[str, Any]], float, str]:
    """Tao giong doc KHOA 1 GIONG DUY NHAT (Leda) cho toan bo canh + 0.55s duoi."""
    tts_dir = work_dir / "tts"
    tts_dir.mkdir(parents=True, exist_ok=True)
    primary_voice = brand_audio.get("primary_voice_vi", "vi-VN-HoaiMyNeural")
    rate = brand_audio.get("speech_rate", "+6%")
    pause_sec = 0.16
    tail_sec = 0.55

    valid_scenes = [sc for sc in scenes if str(sc.get("voiceover") or "").strip()]
    if not valid_scenes:
        raise RuntimeError("Kich ban khong co loi thoai nao de tao giong doc.")

    texts = [str(sc["voiceover"]).strip() for sc in valid_scenes]
    used_engine, mp3_paths = aga_tts_v2.synthesize_scenes_locked(
        texts=texts,
        out_dir=tts_dir,
        voice=primary_voice,
        rate=rate,
    )

    silence_mid = tts_dir / "silence_mid.wav"
    silence_tail = tts_dir / "silence_tail.wav"
    for spath, sdur in ((silence_mid, pause_sec), (silence_tail, tail_sec)):
        run_cmd(
            [
                "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                "-t", f"{sdur:.2f}", "-c:a", "pcm_s16le", str(spath),
            ]
        )

    timestamps: List[Dict[str, Any]] = []
    concat_entries: List[Path] = []
    cursor_sec = 0.0

    for i, (sc, seg_mp3) in enumerate(zip(valid_scenes, mp3_paths), start=1):
        seg_wav = tts_dir / f"seg_{i:02d}.wav"
        af_chain = "silenceremove=start_periods=1:start_silence=0.04:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB,areverse"
        run_cmd(
            [
                "ffmpeg", "-y", "-i", str(seg_mp3),
                "-ar", "44100", "-ac", "1", "-af", af_chain,
                "-c:a", "pcm_s16le", str(seg_wav),
            ]
        )
        dur = ffprobe_media(seg_wav)["duration"]
        if dur < 0.4:
            dur = 1.0

        is_last = i == len(valid_scenes)
        slot_pad = tail_sec if is_last else pause_sec
        slot_dur = round(dur + slot_pad, 3)

        text = str(sc["voiceover"]).strip()
        word_count = len([w for w in re.split(r"\s+", text) if w])
        wps = round(word_count / max(dur, 0.1), 2)

        timestamps.append(
            {
                "scene_index": int(sc.get("scene_index") or i),
                "clip_id": sc.get("clip_id"),
                "split_clip_id": sc.get("split_clip_id"),
                "visual_start_sec": float(sc.get("visual_start_sec") or 0.0),
                "visual_end_sec": float(sc.get("visual_end_sec") or 0.0),
                "motion_effect": str(sc.get("motion_effect") or "zoom_in_slow"),
                "what_is_actually_shown": str(sc.get("what_is_actually_shown") or ""),
                "start_sec": round(cursor_sec, 3),
                "speech_end_sec": round(cursor_sec + dur, 3),
                "end_sec": round(cursor_sec + slot_dur, 3),
                "speech_dur_sec": round(dur, 3),
                "slot_dur_sec": slot_dur,
                "text": text,
                "on_screen_text": str(sc.get("on_screen_text") or text).strip(),
                "word_count": word_count,
                "words_per_sec": wps,
            }
        )
        concat_entries.append(seg_wav)
        concat_entries.append(silence_tail if is_last else silence_mid)
        cursor_sec += slot_dur

    list_file = tts_dir / "concat_audio.txt"
    list_file.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in concat_entries),
        encoding="utf-8",
    )
    voiceover_wav = tts_dir / "voiceover_full.wav"
    run_cmd(
        [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-af", "loudnorm=I=-15:TP=-1.5:LRA=9",
            "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(voiceover_wav),
        ]
    )
    total_dur = round(ffprobe_media(voiceover_wav)["duration"], 3)
    return voiceover_wav, timestamps, total_dur, used_engine


def wrap_text_lines(text: str, font: ImageFont.FreeTypeFont, max_width: int, max_words_line: int = 5) -> List[str]:
    words = text.strip().split()
    if not words:
        return []
    lines: List[str] = []
    cur: List[str] = []
    dummy_draw = ImageDraw.Draw(Image.new("RGBA", (10, 10)))

    for w in words:
        trial = " ".join(cur + [w])
        bbox = dummy_draw.textbbox((0, 0), trial, font=font)
        trial_w = bbox[2] - bbox[0]
        if cur and (trial_w > max_width or len(cur) >= max_words_line):
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return lines[:3]


def create_bottom_gradient_png(out_png: Path, width: int, height: int, max_alpha: int = 175) -> Path:
    grad_h = max(64, int(height * 0.34))
    img = Image.new("RGBA", (width, grad_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    for y in range(grad_h):
        ratio = y / max(1, grad_h - 1)
        alpha = int(round(max_alpha * (ratio ** 1.45)))
        draw.line([(0, y), (width, y)], fill=(12, 12, 14, max(0, min(255, alpha))))
    img.save(out_png)
    return out_png


def create_split_before_after_overlay_png(out_png: Path, width: int, height: int, font_path: str) -> Path:
    """Tao vach ke chia doi giua man hinh + nhan TRUOC / SAU chuan tieng Viet."""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    mid_y = height // 2
    bar_h = max(4, int(height * 0.0035))
    draw.rectangle([0, mid_y - bar_h // 2, width, mid_y + bar_h // 2], fill=(255, 255, 255, 235))

    font_sz = max(28, int(width * 0.036))
    try:
        font = ImageFont.truetype(font_path, font_sz) if font_path else ImageFont.load_default()
    except Exception:
        font = ImageFont.load_default()

    pad_x = int(font_sz * 0.65)
    pad_y = int(font_sz * 0.30)
    left_x = int(width * 0.06)

    for label, box_y, bg_rgba in (
        ("TRƯỚC", int(height * 0.24), (24, 24, 28, 215)),
        ("SAU", mid_y + int(height * 0.025), (217, 119, 6, 235)),
    ):
        bb = draw.textbbox((0, 0), label, font=font)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        bw, bh = tw + pad_x * 2, th + pad_y * 2
        draw.rounded_rectangle([left_x, box_y, left_x + bw, box_y + bh], radius=int(font_sz * 0.4), fill=bg_rgba)
        draw.text((left_x + pad_x, box_y + pad_y - bb[1]), label, font=font, fill=(255, 255, 255, 255))

    img.save(out_png)
    return out_png


def create_text_card_png(
    out_png: Path,
    canvas_w: int,
    canvas_h: int,
    text: str,
    y_pct: float,
    bg_hex: str,
    text_hex: str,
    font_path: str,
    font_size: int,
    safe_zone: Dict[str, float],
    bg_alpha: int = 235,
    max_words_line: int = 5,
    style: str = "pill",
) -> Path:
    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    left_px = int(canvas_w * (float(safe_zone.get("left_margin_pct", 6)) / 100.0))
    right_margin_px = int(canvas_w * (float(safe_zone.get("right_margin_pct", 16)) / 100.0))
    top_min_px = int(canvas_h * (float(safe_zone.get("top_margin_pct", 13)) / 100.0))
    bottom_max_px = int(canvas_h * (1.0 - float(safe_zone.get("bottom_margin_pct", 24)) / 100.0))
    safe_w = max(240, canvas_w - left_px - right_margin_px)

    try:
        font = ImageFont.truetype(font_path, font_size) if font_path else ImageFont.load_default()
    except Exception:
        font = ImageFont.load_default()

    pad_x = int(font_size * 0.55)
    pad_y = int(font_size * 0.35)
    lines = wrap_text_lines(text, font, max_width=safe_w - pad_x * 2, max_words_line=max_words_line)
    if not lines:
        img.save(out_png)
        return out_png

    stroke_w = max(3, int(round(font_size * 0.095))) if style == "reels_clean" else 0
    line_metrics = []
    max_line_w = 0
    total_text_h = 0
    line_gap = int(font_size * 0.28)
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font, stroke_width=stroke_w)
        lw, lh = bb[2] - bb[0], bb[3] - bb[1]
        line_metrics.append((ln, lw, lh, bb[1]))
        max_line_w = max(max_line_w, lw)
        total_text_h += lh
    total_text_h += line_gap * (len(lines) - 1)

    box_w = min(safe_w, max_line_w + pad_x * 2)
    box_h = total_text_h + pad_y * 2
    box_x = left_px + (safe_w - box_w) // 2
    target_y = int(canvas_h * (float(y_pct) / 100.0))
    box_y = max(top_min_px, min(target_y, bottom_max_px - box_h))

    if style != "reels_clean":
        radius = int(font_size * 0.42)
        draw.rounded_rectangle(
            [box_x + 4, box_y + 6, box_x + box_w + 4, box_y + box_h + 6],
            radius=radius,
            fill=(0, 0, 0, 85),
        )
        draw.rounded_rectangle(
            [box_x, box_y, box_x + box_w, box_y + box_h],
            radius=radius,
            fill=hex_to_rgba(bg_hex, bg_alpha),
        )

    cur_y = box_y + pad_y
    txt_rgba = hex_to_rgba(text_hex, 255)
    for ln, lw, lh, top_offset in line_metrics:
        tx = box_x + (box_w - lw) // 2
        ty = cur_y - top_offset
        if style == "reels_clean":
            draw.text((tx + 3, ty + 4), ln, font=font, fill=(0, 0, 0, 155), stroke_width=stroke_w, stroke_fill=(0, 0, 0, 155))
            draw.text((tx, ty), ln, font=font, fill=txt_rgba, stroke_width=stroke_w, stroke_fill=(18, 18, 22, 255))
        else:
            draw.text((tx, ty), ln, font=font, fill=txt_rgba)
        cur_y += lh + line_gap

    img.save(out_png)
    return out_png


def create_karaoke_sub_png(
    out_png: Path,
    canvas_w: int,
    canvas_h: int,
    text: str,
    highlight_range: Tuple[int, int],
    y_pct: float,
    font_path: str,
    font_size: int,
    safe_zone: Dict[str, float],
    max_words_line: int = 5,
    highlight_hex: str = "#FFE047",
) -> Path:
    """
    Phu de dong CapCut Karaoke Highlight:
    Giu nguyen toa do dong chu (khong nhay giat), to vang noi bat dung cum tu [hi_start, hi_end) dang doc.
    """
    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    left_px = int(canvas_w * (float(safe_zone.get("left_margin_pct", 6)) / 100.0))
    right_margin_px = int(canvas_w * (float(safe_zone.get("right_margin_pct", 16)) / 100.0))
    top_min_px = int(canvas_h * (float(safe_zone.get("top_margin_pct", 13)) / 100.0))
    bottom_max_px = int(canvas_h * (1.0 - float(safe_zone.get("bottom_margin_pct", 24)) / 100.0))
    safe_w = max(240, canvas_w - left_px - right_margin_px)

    try:
        font = ImageFont.truetype(font_path, font_size) if font_path else ImageFont.load_default()
    except Exception:
        font = ImageFont.load_default()

    pad_x = int(font_size * 0.55)
    pad_y = int(font_size * 0.35)
    lines = wrap_text_lines(text, font, max_width=safe_w - pad_x * 2, max_words_line=max_words_line)
    if not lines:
        img.save(out_png)
        return out_png

    stroke_w = max(3, int(round(font_size * 0.10)))
    line_gap = int(font_size * 0.28)
    sp_bb = draw.textbbox((0, 0), " ", font=font)
    space_w = max(int(font_size * 0.26), sp_bb[2] - sp_bb[0])

    line_layouts = []
    max_line_w = 0
    total_text_h = 0
    g_idx = 0

    for ln in lines:
        words = ln.split()
        w_items = []
        cur_w = 0
        line_h = 0
        min_top = 0
        for wi, w in enumerate(words):
            bb = draw.textbbox((0, 0), w, font=font, stroke_width=stroke_w)
            ww = bb[2] - bb[0]
            wh = bb[3] - bb[1]
            w_items.append((g_idx, w, cur_w, ww))
            cur_w += ww + (space_w if wi < len(words) - 1 else 0)
            line_h = max(line_h, wh)
            if wi == 0 or bb[1] < min_top:
                min_top = bb[1]
            g_idx += 1
        line_layouts.append((w_items, cur_w, line_h, min_top))
        max_line_w = max(max_line_w, cur_w)
        total_text_h += line_h
    total_text_h += line_gap * (len(lines) - 1)

    box_w = min(safe_w, max_line_w + pad_x * 2)
    box_h = total_text_h + pad_y * 2
    box_x = left_px + (safe_w - box_w) // 2
    target_y = int(canvas_h * (float(y_pct) / 100.0))
    box_y = max(top_min_px, min(target_y, bottom_max_px - box_h))

    hi_start, hi_end = highlight_range
    hi_rgba = hex_to_rgba(highlight_hex, 255)
    white_rgba = (255, 255, 255, 255)
    cur_y = box_y + pad_y

    for w_items, lw, lh, top_offset in line_layouts:
        line_x = box_x + (box_w - lw) // 2
        ty = cur_y - top_offset
        for idx_word, w_txt, rel_x, _ in w_items:
            wx = line_x + rel_x
            fill_c = hi_rgba if (hi_start <= idx_word < hi_end) else white_rgba
            draw.text((wx + 3, ty + 4), w_txt, font=font, fill=(0, 0, 0, 165), stroke_width=stroke_w, stroke_fill=(0, 0, 0, 165))
            draw.text((wx, ty), w_txt, font=font, fill=fill_c, stroke_width=stroke_w, stroke_fill=(18, 18, 22, 255))
        cur_y += lh + line_gap

    img.save(out_png)
    return out_png


class AGAEditor:
    def __init__(
        self,
        worker: WorkerClient,
        gemini: GeminiMultimodalRotator,
        downloader: MediaDownloader,
        page_id: str,
        output_dir: Path,
        render_profile: str = "standard_1080p",
    ):
        self.worker = worker
        self.gemini = gemini
        self.downloader = downloader
        self.page_id = page_id
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.render_profile = render_profile
        self.seed = load_json_file(CONFIG_DIR / "aga_playbook_seed.json")
        self.prompts = load_json_file(CONFIG_DIR / "aga_prompts_4ai.json")
        self.font_path = resolve_bold_font()
        self.learning_ctx: Dict[str, Any] = {}

    def _resolution(self) -> Tuple[int, int, int]:
        bk = self.seed["brand_kit"]["render_resolution"]
        cfg = bk["high_2k"] if self.render_profile == "high_2k" else bk["standard"]
        return int(cfg["width"]), int(cfg["height"]), int(cfg.get("fps", 30))

    def _make_vision_proxy(self, src_path: str, out_mp4: Path) -> Optional[Path]:
        try:
            run_cmd(
                [
                    "ffmpeg", "-y", "-i", src_path, "-t", "36",
                    "-vf", "fps=2,scale=360:-2:flags=fast_bilinear",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "33",
                    "-pix_fmt", "yuv420p", "-an", str(out_mp4),
                ],
                check=True,
                timeout=60,
            )
            if out_mp4.exists() and 2_000 < out_mp4.stat().st_size <= 3_500_000:
                return out_mp4
        except Exception as exc:
            print(f"  [WARN] Khong nen duoc proxy video {src_path}: {exc}")
        return None

    def _build_storyboard_parts(self, clips: List[Dict[str, Any]], work_dir: Path) -> List[Dict[str, Any]]:
        frames_dir = work_dir / "storyboard"
        frames_dir.mkdir(parents=True, exist_ok=True)
        parts: List[Dict[str, Any]] = []
        for clip in clips[:6]:
            cid = clip["clip_id"]
            role = clip.get("clip_role", "ANCHOR")
            dur = float(clip["duration_sec"])
            max_f = 5 if role == "ANCHOR" else 2
            step = max(1.2, dur / max(1, max_f))
            t = 0.2
            idx_t = 0
            while t < dur - 0.1 and idx_t < max_f:
                jpg = frames_dir / f"{cid}_{idx_t}.jpg"
                run_cmd(
                    [
                        "ffmpeg", "-y", "-ss", f"{t:.2f}", "-i", clip["path"],
                        "-vframes", "1", "-vf", "scale=360:-2", "-q:v", "5", str(jpg),
                    ],
                    check=False,
                    timeout=25,
                )
                if jpg.exists():
                    b64 = base64.b64encode(jpg.read_bytes()).decode("ascii")
                    parts.append({"text": f"[{cid} ({role}) | t={t:.1f}s / {dur:.1f}s]"})
                    parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64}})
                t += step
                idx_t += 1
        return parts

    def _fetch_matching_moments(
        self,
        job: Dict[str, Any],
        brief_ctx: Dict[str, Any],
        anchor_urls: List[str],
        work_dir: Path,
        max_moments: int = 3,
    ) -> List[Dict[str, Any]]:
        if not self.downloader.tg_bot_token:
            print("  [MOMENT BANK] Bo qua remix Moment Bank vi thieu TELEGRAM_BOT_TOKEN.")
            return []

        content_type = str(job.get("content_type") or brief_ctx.get("content_type") or "KEO_FOLLOW").upper()
        anchor_cat = str(brief_ctx.get("category") or job.get("category") or "DECOR").upper()
        product_name = str(brief_ctx.get("product_name") or job.get("title_internal") or "")
        effective_max = 1 if content_type == "AFFILIATE" else max_moments

        try:
            res = self.worker.get(
                "/api/moments",
                params={"status": "ACTIVE", "clip_type": "MOMENT", "limit": 45},
            )
            pool = res.get("data") or []
        except Exception as exc:
            print(f"  [WARN] Khong truy van duoc aga_moment_bank: {exc}")
            return []

        anchor_url_set = {str(u).strip() for u in anchor_urls if u}
        anchor_src_url = str(brief_ctx.get("shopee_url") or "").strip()
        if anchor_src_url:
            anchor_url_set.add(anchor_src_url)
        anchor_mid = brief_ctx.get("anchor_moment_id")

        is_plant_product = anchor_cat == "CAY_CANH" or any(k in product_name.lower() for k in ("cây", "chậu", "hoa", "thủy sinh"))

        eligible = []
        for m in pool:
            if not str(m.get("tg_file_id") or "").strip():
                continue
            if str(m.get("source_url") or "").strip() in anchor_url_set:
                continue
            if anchor_mid is not None and int(m["id"]) == int(anchor_mid):
                continue
            if content_type == "AFFILIATE" and not is_plant_product and str(m.get("category") or "").upper() == "CAY_CANH":
                continue
            eligible.append(m)

        if not eligible:
            print("  [MOMENT BANK] Chua co khoanh khac phu hop nao ngoai video goc.")
            return []

        catalog = [
            {
                "id": int(m["id"]),
                "role": m.get("moment_role"),
                "category": m.get("category"),
                "tone": m.get("color_tone"),
                "dur": m.get("duration_sec"),
                "score": m.get("aesthetic_score"),
                "uses": m.get("use_count", 0),
                "desc": str(m.get("visual_description") or "")[:180],
            }
            for m in eligible[:35]
        ]

        sel_prompt = (
            f"Bạn là AI 2 Đạo diễn Remix Reels (chế độ khắt khe). Hãy chọn tối đa {effective_max} khoảnh khắc từ Moment Bank để ghép phụ trợ cho Video Chủ Đạo (Anchor).\n"
            "QUY TẮC SẮT BẮT BUỘC:\n"
            "1. Nếu content_type='AFFILIATE': CHỈ được chọn khoảnh khắc quay KHÔNG GIAN PHÒNG RỘNG/BỪA BỘN/BỐI CẢNH ĐỜI SỐNG để làm Cảnh 1 mở đầu nỗi đau. TUYỆT ĐỐI CẤM chọn bất kỳ clip nào quay cận cảnh 1 đồ vật/sản phẩm khác không liên quan (chậu cây, máy in, bàn phím, đồ công nghệ...) vào bài bán gương/bàn ghế/nội thất.\n"
            "2. Đọc thật kỹ mô tả 'desc'. Nếu KHÔNG có khoảnh khắc nào thật sự khớp bối cảnh không gian với Anchor, BẮT BUỘC trả về [] (dùng 100% Anchor sạch).\n"
            "Chỉ trả về 1 JSON thuần: "
            '{"selected_moment_ids":[],"reason":"1 câu giải thích ngắn"}'
        )
        sel_input = {
            "anchor_content_type": content_type,
            "anchor_product_or_topic": product_name,
            "anchor_category": anchor_cat,
            "anchor_angle": brief_ctx.get("ai4_angle_brief") or {},
            "available_moments": catalog,
        }

        chosen_ids: List[int] = []
        try:
            sel_res = self.gemini.call_json(
                sel_prompt,
                [{"text": json.dumps(sel_input, ensure_ascii=False)}],
                temperature=0.1,
            )
            raw_ids = sel_res.get("selected_moment_ids") or []
            chosen_ids = [int(x) for x in raw_ids if str(x).isdigit()][:effective_max]
            print(f"  [MOMENT BANK] AI 2 chon {len(chosen_ids)} khoanh khac phu tro: {chosen_ids} ({sel_res.get('reason', '')})")
        except Exception as exc:
            print(f"  [WARN] Loi chon Moment Bank ({exc}) -> dung 100% Anchor.")
            return []

        if not chosen_ids:
            return []

        moment_map = {int(m["id"]): m for m in eligible}
        m_dir = work_dir / "moment_bank"
        m_dir.mkdir(parents=True, exist_ok=True)
        downloaded_moments: List[Dict[str, Any]] = []

        for idx_m, mid in enumerate(chosen_ids, start=1):
            m = moment_map.get(mid)
            if not m:
                continue
            cid = f"moment_{idx_m:02d}"
            out_mp4 = m_dir / f"{cid}.mp4"
            if self.downloader.download_tg_file(str(m["tg_file_id"]), out_mp4):
                meta = ffprobe_media(out_mp4)
                if meta["ok"] and meta["has_video"] and meta["duration"] >= 1.0:
                    downloaded_moments.append(
                        {
                            "clip_id": cid,
                            "clip_role": "MOMENT_BANK",
                            "moment_id": mid,
                            "moment_role": str(m.get("moment_role") or "AESTHETIC_VIBE"),
                            "visual_description": str(m.get("visual_description") or ""),
                            "path": str(out_mp4),
                            "source_url": str(m.get("source_url") or ""),
                            "duration_sec": round(meta["duration"], 2),
                            "is_from_image": False,
                        }
                    )
                    print(f"  [TG STORAGE OK] Da keo {cid} (Moment #{mid} | {m.get('moment_role')} | {meta['duration']:.1f}s)")

        return downloaded_moments

    def _resolve_style_pack(
        self,
        requested_style: str,
        category: str,
        is_experiment: bool,
        active_exp: Optional[Dict[str, Any]],
    ) -> Tuple[str, Dict[str, Any], Optional[str], Optional[str]]:
        """
        Chot goi hieu ung CapCut-Style v6.
        Neu dang co thi nghiem A/B tuan lien quan den hieu ung (RENDER_STYLE / TRANSITION / SFX / KARAOKE)
        va bai nay la bai thu nghiem -> ep dung dung bien so variant de do luong chinh xac.
        """
        default_by_cat = {
            "CAY_CANH": "fresh_nature_reveal",
            "PHOI_KHONG_GIAN": "cozy_story_pro",
            "BAN_GHE": "aesthetic_glow_clean",
            "DECOR": "capcut_fast_sfx_karaoke",
        }
        style_code = requested_style if requested_style in STYLE_PACKS else default_by_cat.get(category.upper(), "capcut_fast_sfx_karaoke")
        cfg = dict(STYLE_PACKS[style_code])
        exp_var: Optional[str] = None
        exp_val: Optional[str] = None

        if active_exp and str(active_exp.get("target_ai") or "ALL").upper() in ("ALL", "AI2"):
            vname = str(active_exp.get("variable_name") or "").upper()
            chosen_v = str(active_exp.get("variant_value") if is_experiment else active_exp.get("control_value") or "").strip()
            if vname == "RENDER_STYLE" and chosen_v in STYLE_PACKS:
                style_code = chosen_v
                cfg = dict(STYLE_PACKS[style_code])
                exp_var, exp_val = vname, chosen_v
            elif vname == "TRANSITION_PACK" and chosen_v in TRANSITION_PACKS:
                cfg["transition_pack"] = chosen_v
                exp_var, exp_val = vname, chosen_v
            elif vname == "COLOR_PRESET" and chosen_v in COLOR_PRESETS:
                cfg["color_preset"] = chosen_v
                exp_var, exp_val = vname, chosen_v
            elif vname == "SFX_MODE":
                cfg["has_sfx"] = chosen_v.lower() in ("on", "true", "1", "yes", "co")
                exp_var, exp_val = vname, chosen_v
            elif vname == "KARAOKE_SUB":
                cfg["has_karaoke_sub"] = chosen_v.lower() in ("on", "true", "1", "yes", "co")
                exp_var, exp_val = vname, chosen_v
            elif vname:
                exp_var, exp_val = vname, chosen_v

        return style_code, cfg, exp_var, exp_val

    def _analyze_and_write_remix_script(
        self,
        clips: List[Dict[str, Any]],
        job: Dict[str, Any],
        script_data: Dict[str, Any],
        work_dir: Path,
    ) -> Dict[str, Any]:
        """
        TRAI TIM PRO REMIX v6.0:
        Gemini XEM TRUC TIEP cac clip + DOC PLAYBOOK AI2 + TOP 3 THANG/THUA + GIA THUYET A/B
        -> Loc canh xuong -> Chon goi hieu ung CapCut-Style phu hop -> Viet 5-6 canh khoa 1-1.
        """
        brief_ctx = script_data.get("brief_context") or {}
        content_type = str(job.get("content_type") or brief_ctx.get("content_type") or "KEO_FOLLOW").upper()
        product_name = str(brief_ctx.get("product_name") or job.get("title_internal") or "Sản phẩm decor")
        price_vnd = brief_ctx.get("price_vnd") or 0
        pain_points = brief_ctx.get("pain_points") or []
        angle = brief_ctx.get("ai4_angle_brief") or {}
        has_moments = any(c.get("clip_role") == "MOMENT_BANK" for c in clips)
        is_experiment = bool(job.get("is_experiment") or script_data.get("is_experiment"))
        exp_hypothesis = str(job.get("experiment_hypothesis") or script_data.get("experiment_hypothesis") or "").strip()
        active_exp = self.learning_ctx.get("active_experiment")

        sys_prompt = (
            "Bạn là AI 2 — Đạo diễn Pro Remix & Kỹ thuật dựng CapCut-Style v6 cho kênh 'Trang Trí Nhà Đẹp' (Facebook Reels Việt Nam).\n"
            "NHIỆM VỤ BẮT BUỘC:\n"
            "1. HỌC TỪ DỮ LIỆU THẬT TRƯỚC KHI VIẾT:\n"
            "   - Tuân thủ nghiêm 'active_playbook_rules' của AI 2.\n"
            "   - Đối chiếu 'top_winners' (để lặp lại kiểu câu Hook mở đầu, nhịp cắt và render_style_code đang kéo nhiều view/giữ chân 3s cao) và né cách mở đầu của 'bottom_losers'.\n"
            "   - Nếu bài có cờ is_experiment=true hoặc có 'active_weekly_experiment', HÃY ÁP DỤNG ĐÚNG giả thuyết thử nghiệm vào câu Hook/phong cách dựng.\n"
            "2. THẨM ĐỊNH THẨM MỸ & LỌC CẢNH XẤU:\n"
            "   - Chấm aesthetic_score (1-10) cho video ANCHOR.\n"
            "   - TUYỆT ĐỐI BỎ QUA đoạn quay trong xưởng gỗ bừa bộn, kho hàng, nền xi măng bẩn hoặc người bán đứng cầm đồ tại xưởng nếu đã có cảnh đặt đẹp trong phòng thật.\n"
            "   - Chỉ trả aesthetic_passed=false nếu TOÀN BỘ ANCHOR quá xấu không lấy được cảnh sạch.\n"
            "3. CHỌN GÓI HIỆU ỨNG CAPCUT-STYLE (render_style_code):\n"
            "   - Chọn 1 mã phù hợp nhất từ danh sách 'available_style_packs' (dựa trên không gian video + công thức đang thắng ở top_winners).\n"
            "   - Nếu có 2 clip đối lập rõ rệt (Trước bừa bộn / Sau gọn đẹp) muốn chia đôi màn hình ở Cảnh 1, có thể điền thêm 'split_clip_id' (khác clip_id) ở Cảnh 1; nếu không chắc chắn thì để split_clip_id = null.\n"
            "4. DỰNG KỊCH BẢN KHÓA 1-1 (5 đến 6 cảnh, tổng 14–22 giây):\n"
            "   - QUY TẮC CỨNG CHO BÀI AFFILIATE:\n"
            "     • Cảnh cuối cùng (cảnh chốt CTA) BẮT BUỘC phải là clip ANCHOR quay rõ sản phẩm đẹp nhất trong phòng — CẤM dùng MOMENT_BANK ở cảnh cuối.\n"
            "     • Chỉ được dùng MOMENT_BANK ở Cảnh 1 nếu thật sự ăn khớp mạch chuyện; từ Cảnh 2 đến Cảnh cuối dùng 100% ANCHOR.\n"
            "   - MỖI CẢNH: Chọn [visual_start_sec, visual_end_sec] sạch (2.0–3.8 giây), ghi trung thực what_is_actually_shown, và viết voiceover 6–10 từ tiếng Việt KHỚP 100% kích thước, màu sắc, hành động đang thấy.\n"
            "   - CẤM văn mẫu sáo rỗng ('chỉ vài chục cành', 'sản phẩm tuyệt vời'), CẤM gắn URL/link.\n\n"
            "CHỈ TRẢ VỀ 1 JSON THUẦN ĐÚNG SCHEMA:\n"
            '{"aesthetic_passed":true,"aesthetic_score":8.5,"aesthetic_notes":"...","title_internal":"...","actual_hook_type":"CON_SO_DIEN_TICH|TRUOC_SAU|LOI_SAI|CAU_HOI_KHACH|TO_MO","render_style_code":"capcut_fast_sfx_karaoke","hook_banner_text":"4-7 từ cực gắt khớp Cảnh 1","caption_text":"2-3 dòng tự nhiên, không chứa link","hashtags":["#trangtrinhadep","#decorphong","#noithat"],"bgm_mood":"lofi_warm_acoustic","visual_scenes":[{"scene_index":1,"clip_id":"anchor_01","split_clip_id":null,"visual_start_sec":0.0,"visual_end_sec":3.0,"what_is_actually_shown":"...","voiceover":"6-10 từ khớp đúng cảnh này","on_screen_text":"4-7 từ nổi bật","motion_effect":"zoom_in_slow"}]}'
        )

        meta_payload = {
            "content_type": content_type,
            "product_name": product_name,
            "price_vnd": price_vnd,
            "pain_points": pain_points,
            "angle_reference": angle,
            "ai1_is_experiment": is_experiment,
            "ai1_experiment_hypothesis": exp_hypothesis,
            "active_playbook_rules": self.learning_ctx.get("playbook_rules") or [],
            "top_winners": self.learning_ctx.get("top_winners") or [],
            "bottom_losers": self.learning_ctx.get("bottom_losers") or [],
            "active_weekly_experiment": active_exp,
            "available_style_packs": {k: v["desc"] for k, v in STYLE_PACKS.items()},
            "has_moment_bank_clips": has_moments,
            "clips_available": [
                {
                    "clip_id": c["clip_id"],
                    "clip_role": c["clip_role"],
                    "moment_role": c.get("moment_role"),
                    "description_hint": c.get("visual_description") or "",
                    "duration_sec": c["duration_sec"],
                    "is_from_image": c["is_from_image"],
                }
                for c in clips[:6]
            ],
        }

        proxy_dir = work_dir / "vision_proxy"
        proxy_dir.mkdir(parents=True, exist_ok=True)
        video_parts: List[Dict[str, Any]] = [
            {"text": "THÔNG TIN NGỮ CẢNH, PLAYBOOK TỰ HỌC v6 & KHO CLIP REMIX:\n" + json.dumps(meta_payload, ensure_ascii=False)}
        ]
        total_b64_bytes = 0
        video_attached = 0

        for c in clips[:6]:
            px = self._make_vision_proxy(c["path"], proxy_dir / f"{c['clip_id']}_px.mp4")
            if px and total_b64_bytes < 9_500_000:
                raw_b = px.read_bytes()
                total_b64_bytes += len(raw_b)
                role_tag = f"{c['clip_role']}/{c.get('moment_role')}"
                video_parts.append({"text": f"VIDEO {c['clip_id']} [{role_tag}] (thời lượng: {c['duration_sec']}s):"})
                video_parts.append({"inlineData": {"mimeType": "video/mp4", "data": base64.b64encode(raw_b).decode("ascii")}})
                video_attached += 1

        res: Dict[str, Any] = {}
        if video_attached > 0:
            try:
                print(f"  [PRO REMIX v6.0] Dang cho Gemini xem truc tiep {video_attached} clip ({total_b64_bytes / 1024:.0f} KB)...")
                res = self.gemini.call_json(sys_prompt, video_parts, temperature=0.25)
            except Exception as exc:
                print(f"  [WARN] Gemini xem MP4 truc tiep gap loi ({exc}) -> chuyen sang Storyboard khung hinh.")

        if not res or not res.get("visual_scenes"):
            sb_parts = [
                {"text": "THÔNG TIN NGỮ CẢNH, PLAYBOOK TỰ HỌC v6 & KHO CLIP REMIX:\n" + json.dumps(meta_payload, ensure_ascii=False)}
            ] + self._build_storyboard_parts(clips, work_dir)
            print("  [PRO REMIX v6.0] Dang phan tich Storyboard tung moc giay...")
            res = self.gemini.call_json(sys_prompt, sb_parts, temperature=0.25)

        clip_map = {c["clip_id"]: c for c in clips}
        anchor_clips_only = [c for c in clips if c.get("clip_role") == "ANCHOR"] or clips
        anchor_ids = [c["clip_id"] for c in anchor_clips_only]
        clean_scenes: List[Dict[str, Any]] = []
        motions = ("zoom_in_slow", "pan_gentle", "zoom_out_slow")

        for idx_s, sc in enumerate(res.get("visual_scenes") or [], start=1):
            vo = URL_REGEX.sub("", str(sc.get("voiceover") or "")).strip()
            if not vo:
                continue
            cid = str(sc.get("clip_id") or "")
            if cid not in clip_map:
                cid = anchor_ids[(idx_s - 1) % len(anchor_ids)]
            split_cid = sc.get("split_clip_id")
            if split_cid not in clip_map or split_cid == cid or idx_s > 1:
                split_cid = None
            c_dur = float(clip_map[cid]["duration_sec"])
            vs = max(0.0, min(float(sc.get("visual_start_sec") or 0.0), max(0.0, c_dur - 1.0)))
            ve = float(sc.get("visual_end_sec") or (vs + 2.8))
            ve = max(vs + 0.8, min(ve, c_dur))
            mot = str(sc.get("motion_effect") or motions[(idx_s - 1) % len(motions)])
            if mot not in ("zoom_in_slow", "zoom_out_slow", "pan_gentle", "static_cut"):
                mot = motions[(idx_s - 1) % len(motions)]
            clean_scenes.append(
                {
                    "scene_index": len(clean_scenes) + 1,
                    "clip_id": cid,
                    "split_clip_id": split_cid,
                    "clip_role": clip_map[cid].get("clip_role", "ANCHOR"),
                    "moment_id": clip_map[cid].get("moment_id"),
                    "visual_start_sec": round(vs, 2),
                    "visual_end_sec": round(ve, 2),
                    "what_is_actually_shown": str(sc.get("what_is_actually_shown") or ""),
                    "voiceover": vo,
                    "on_screen_text": URL_REGEX.sub("", str(sc.get("on_screen_text") or vo)).strip(),
                    "motion_effect": mot,
                }
            )

        if len(clean_scenes) < 3:
            raise RuntimeError("Pro Remix v6.0 khong tao duoc du canh khop hinh (>= 3 canh).")

        # RAO CHAN CUNG CHO BAI AFFILIATE: Tu Canh 2 den Canh cuoi tuyet doi la ANCHOR
        if content_type == "AFFILIATE":
            best_anchor = max(anchor_clips_only, key=lambda c: (0 if c.get("is_from_image") else 1, float(c.get("duration_sec") or 0.0)))
            for s_i, sc in enumerate(clean_scenes):
                if s_i >= 1 and sc["clip_role"] == "MOMENT_BANK":
                    ba_dur = float(best_anchor["duration_sec"])
                    new_st = round(max(0.0, ba_dur - 3.2), 2) if s_i == len(clean_scenes) - 1 else round(min(2.0, max(0.0, ba_dur - 3.0)), 2)
                    print(
                        f"  [HARD GUARD v6.0] Canh {sc['scene_index']} (AFFILIATE) bi gan {sc['clip_id']} (MOMENT_BANK) "
                        f"-> tu dong ep ve ANCHOR {best_anchor['clip_id']} ({new_st:.1f}-{ba_dur:.1f}s)!"
                    )
                    sc["clip_id"] = best_anchor["clip_id"]
                    sc["split_clip_id"] = None
                    sc["clip_role"] = "ANCHOR"
                    sc["moment_id"] = None
                    sc["visual_start_sec"] = new_st
                    sc["visual_end_sec"] = round(ba_dur, 2)

        res["visual_scenes"] = clean_scenes
        res["caption_text"] = URL_REGEX.sub("", str(res.get("caption_text") or job.get("caption_text") or "")).strip()
        return res

    def _build_locked_spec(
        self,
        vplan: Dict[str, Any],
        clips: List[Dict[str, Any]],
        tts_timestamps: List[Dict[str, Any]],
        total_dur: float,
        style_code: str,
        style_cfg: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Xay dung timeline KHOA 1-1 kem cau hinh chuyen canh xfade, SFX & Karaoke Sub."""
        clip_map = {c["clip_id"]: c for c in clips}
        timeline_cuts: List[Dict[str, Any]] = []
        subtitle_blocks: List[Dict[str, Any]] = []

        trans_pack = str(style_cfg.get("transition_pack") or "whip_slide")
        trans_list = TRANSITION_PACKS.get(trans_pack, [])
        can_xfade = bool(trans_list) and len(tts_timestamps) >= 2 and all(float(t["slot_dur_sec"]) >= 1.1 for t in tts_timestamps)
        # Can chuan theo boi so khung hinh 30fps (8 frames = 0.2667s, 4 frames = 0.1333s)
        td = round(8.0 / 30.0, 4) if can_xfade else 0.0
        half_td = round(4.0 / 30.0, 4) if can_xfade else 0.0
        pad_safety = 0.067 if can_xfade else 0.0

        n_cuts = len(tts_timestamps)
        cum_sec = 0.0
        transition_offsets: List[float] = []

        for idx, ts in enumerate(tts_timestamps, start=1):
            cid = ts["clip_id"]
            c_dur = float(clip_map[cid]["duration_sec"])
            slot_dur = float(ts["slot_dur_sec"])
            if can_xfade:
                if idx == 1 or idx == n_cuts:
                    render_dur = round(slot_dur + half_td + pad_safety, 3)
                else:
                    render_dur = round(slot_dur + td + pad_safety, 3)
            else:
                render_dur = round(slot_dur, 3)

            vs = float(ts["visual_start_sec"])
            slow_factor = 1.0
            avail = max(0.2, c_dur - vs)
            if avail >= render_dur:
                src_start = vs
                src_read = render_dur
            elif c_dur >= render_dur:
                src_start = max(0.0, c_dur - render_dur)
                src_read = render_dur
            else:
                src_start = max(0.0, min(vs, max(0.0, c_dur - 1.0)))
                avail2 = max(0.4, c_dur - src_start)
                slow_factor = min(1.5, render_dur / avail2)
                src_read = avail2

            timeline_cuts.append(
                {
                    "cut_index": idx,
                    "scene_index": ts["scene_index"],
                    "source_clip_id": cid,
                    "split_clip_id": ts.get("split_clip_id"),
                    "source_role": clip_map[cid].get("clip_role", "ANCHOR"),
                    "source_start_sec": round(src_start, 3),
                    "source_read_sec": round(src_read, 3),
                    "output_dur_sec": round(slot_dur, 3),
                    "render_dur_sec": render_dur,
                    "slow_factor": round(slow_factor, 4),
                    "timeline_start_sec": ts["start_sec"],
                    "timeline_end_sec": ts["end_sec"],
                    "motion_effect": ts["motion_effect"],
                }
            )

            if idx < n_cuts:
                cum_sec += slot_dur
                transition_offsets.append(round(cum_sec - half_td, 3))

            txt = re.sub(r"\s+", " ", str(ts["text"] or "")).strip()
            st = float(ts["start_sec"])
            is_last = idx == n_cuts
            en = min(float(ts["end_sec"]) - 0.04, float(ts["speech_end_sec"]) + (0.35 if is_last else 0.06))
            words = txt.split()
            if len(words) <= 6:
                subtitle_blocks.append(
                    {"start_sec": round(st, 3), "end_sec": round(max(st + 0.25, en), 3), "text": txt, "y_pct": 68.0}
                )
            else:
                chunks = [words[i : i + 5] for i in range(0, len(words), 5)]
                if len(chunks) >= 2 and len(chunks[-1]) <= 2:
                    chunks[-2].extend(chunks[-1])
                    chunks.pop()
                tot_w = sum(len(c) for c in chunks)
                c_cur = st
                for ci, ch in enumerate(chunks):
                    frac = len(ch) / max(1, tot_w)
                    c_end = en if ci == len(chunks) - 1 else min(en, c_cur + (en - st) * frac)
                    disp_end = c_end if ci == len(chunks) - 1 else max(c_cur + 0.18, c_end - 0.03)
                    subtitle_blocks.append(
                        {
                            "start_sec": round(c_cur, 3),
                            "end_sec": round(disp_end, 3),
                            "text": " ".join(ch),
                            "y_pct": 68.0,
                        }
                    )
                    c_cur = c_end

        hook_text = str(vplan.get("hook_banner_text") or "").strip()
        if not hook_text and tts_timestamps:
            hook_text = str(tts_timestamps[0]["on_screen_text"])[:40]
        hook_end = min(float(tts_timestamps[0]["end_sec"]) if tts_timestamps else 3.0, 3.2, total_dur)

        return {
            "render_profile": self.render_profile,
            "total_duration_sec": round(total_dur, 3),
            "render_style_code": style_code,
            "transition_pack": trans_pack if can_xfade else "cut_clean",
            "transition_dur_sec": td,
            "transition_offsets": transition_offsets,
            "color_preset": str(style_cfg.get("color_preset") or "warm_bright"),
            "has_sfx": bool(style_cfg.get("has_sfx", True)),
            "has_karaoke_sub": bool(style_cfg.get("has_karaoke_sub", True)),
            "bgm_mood": vplan.get("bgm_mood") or style_cfg.get("bgm_mood") or "lofi_warm_acoustic",
            "bgm_volume_db": -22.0,
            "hook_banner": {
                "text": hook_text,
                "start_sec": 0.0,
                "end_sec": round(max(1.8, hook_end), 2),
                "y_pct": 14.5,
                "bg_hex": self.seed["brand_kit"]["colors"]["bg_box_accent"],
                "text_hex": self.seed["brand_kit"]["colors"]["text_on_accent"],
            },
            "timeline_cuts": timeline_cuts,
            "subtitle_blocks": subtitle_blocks,
        }

    def _pick_or_generate_bgm(self, mood: str, total_dur: float, work_dir: Path) -> Path:
        if BGM_DIR.exists():
            mood_dir = BGM_DIR / mood
            candidates: List[Path] = []
            if mood_dir.exists():
                candidates = list(mood_dir.glob("*.mp3")) + list(mood_dir.glob("*.wav"))
            if not candidates:
                candidates = list(BGM_DIR.rglob("*.mp3")) + list(BGM_DIR.rglob("*.wav"))
            if candidates:
                picked = random.choice(candidates)
                print(f"  [BGM] Dung nhac nen thu vien: {picked.name}")
                return picked
        print("  [BGM] Thu muc assets/bgm/ trong -> tu tao nhac nen Lo-fi Rhodes am em (0d, sach ban quyen).")
        return generate_warm_lofi_bgm(work_dir / "warm_lofi_bgm.wav", duration_sec=max(20.0, total_dur + 4.0))

    def _render_split_segment(
        self,
        top_src: str,
        bot_src: str,
        out_mp4: Path,
        width: int,
        height: int,
        fps: int,
        render_dur: float,
        color_filter: str,
        work_dir: Path,
    ) -> None:
        half_h = (height // 2) - ((height // 2) % 2)
        badge_png = create_split_before_after_overlay_png(work_dir / f"split_badge_{out_mp4.stem}.png", width, height, self.font_path)
        fc = (
            f"[0:v]fps={fps},scale={width}:{half_h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{half_h},setsar=1,tpad=stop_mode=clone:stop_duration=3.0[top];"
            f"[1:v]fps={fps},scale={width}:{half_h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{half_h},setsar=1,tpad=stop_mode=clone:stop_duration=3.0[bot];"
            f"[top][bot]vstack=inputs=2,{color_filter}[vs];"
            f"[vs][2:v]overlay=0:0,setsar=1[vout]"
        )
        run_cmd(
            [
                "ffmpeg", "-y",
                "-i", top_src, "-i", bot_src, "-i", str(badge_png),
                "-filter_complex", fc,
                "-map", "[vout]",
                "-t", f"{render_dur:.3f}",
                "-r", str(fps), "-video_track_timescale", "30000",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-an",
                str(out_mp4),
            ],
            timeout=120,
        )

    def _render_ffmpeg(
        self,
        spec: Dict[str, Any],
        clips: List[Dict[str, Any]],
        voiceover_wav: Path,
        work_dir: Path,
        final_mp4: Path,
    ) -> None:
        width, height, fps = self._resolution()
        clip_map = {c["clip_id"]: c["path"] for c in clips}
        cuts_dir = work_dir / "cuts"
        cuts_dir.mkdir(parents=True, exist_ok=True)
        scale_factor = width / 1080.0

        color_preset_name = str(spec.get("color_preset") or "warm_bright")
        color_filter = COLOR_PRESETS.get(color_preset_name, COLOR_PRESETS["warm_bright"])
        seg_paths: List[Path] = []

        for cut in spec["timeline_cuts"]:
            c_idx = cut["cut_index"]
            src_path = clip_map[cut["source_clip_id"]]
            split_cid = cut.get("split_clip_id")
            ss = float(cut["source_start_sec"])
            render_dur = max(0.4, float(cut.get("render_dur_sec") or cut["output_dur_sec"]))
            slow_f = float(cut.get("slow_factor") or 1.0)
            motion = cut.get("motion_effect", "zoom_in_slow")
            seg_out = cuts_dir / f"seg_{c_idx:03d}.mp4"

            if split_cid and split_cid in clip_map and split_cid != cut["source_clip_id"]:
                self._render_split_segment(
                    top_src=clip_map[split_cid],
                    bot_src=src_path,
                    out_mp4=seg_out,
                    width=width,
                    height=height,
                    fps=fps,
                    render_dur=render_dur,
                    color_filter=color_filter,
                    work_dir=cuts_dir,
                )
                seg_paths.append(seg_out)
                continue

            vf_parts: List[str] = []
            if slow_f > 1.02:
                vf_parts.append(f"setpts={slow_f:.4f}*PTS")

            if motion == "pan_gentle":
                pw, ph = int(width * 1.06), int(height * 1.06)
                pw -= pw % 2
                ph -= ph % 2
                vf_parts.append(
                    f"fps={fps},scale={pw}:{ph}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop={pw}:{ph},"
                    f"crop={width}:{height}:x='(iw-ow)*min(t/{render_dur:.3f},1)':y='(ih-oh)/2'"
                )
            else:
                vf_parts.append(
                    f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height}"
                )
                if motion == "zoom_in_slow":
                    vf_parts.append(
                        f"zoompan=z='min(1+0.0007*on,1.06)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
                    )
                elif motion == "zoom_out_slow":
                    vf_parts.append(
                        f"zoompan=z='max(1.06-0.0007*on,1.0)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
                    )

            vf_parts.append(color_filter)
            vf_parts.append("setsar=1,tpad=stop_mode=clone:stop_duration=3.0")
            full_vf = ",".join(vf_parts)

            run_cmd(
                [
                    "ffmpeg", "-y", "-ss", f"{ss:.3f}", "-i", src_path,
                    "-vf", full_vf,
                    "-t", f"{render_dur:.3f}",
                    "-r", str(fps), "-video_track_timescale", "30000",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-an",
                    str(seg_out),
                ],
                timeout=120,
            )
            seg_paths.append(seg_out)

        # Ghep cac phan canh bang FFmpeg xfade (chuyen canh muot) hoac concat (cut_clean)
        base_video = work_dir / "base_concat.mp4"
        trans_pack = str(spec.get("transition_pack") or "cut_clean")
        trans_list = TRANSITION_PACKS.get(trans_pack, [])
        td = float(spec.get("transition_dur_sec") or 0.0)
        offsets = spec.get("transition_offsets") or []

        if trans_list and td > 0.05 and len(seg_paths) >= 2 and len(offsets) == len(seg_paths) - 1:
            xf_cmd = ["ffmpeg", "-y"]
            for sp in seg_paths:
                xf_cmd += ["-i", str(sp)]
            xf_lines: List[str] = []
            for i in range(len(seg_paths)):
                xf_lines.append(f"[{i}:v]fps={fps},format=yuv420p,settb=1/30000[s{i}]")
            cur_v = "[s0]"
            for i in range(1, len(seg_paths)):
                tr_name = trans_list[(i - 1) % len(trans_list)]
                off_s = float(offsets[i - 1])
                out_lbl = f"[xf{i}]"
                xf_lines.append(
                    f"{cur_v}[s{i}]xfade=transition={tr_name}:duration={td:.4f}:offset={off_s:.3f}{out_lbl}"
                )
                cur_v = out_lbl
            xf_script = cuts_dir / "xfade_filter.txt"
            xf_script.write_text(";\n".join(xf_lines), encoding="utf-8")
            xf_cmd += [
                "-filter_complex_script", str(xf_script),
                "-map", cur_v,
                "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-an",
                str(base_video),
            ]
            run_cmd(xf_cmd, timeout=240)
        else:
            concat_txt = cuts_dir / "concat_video.txt"
            concat_txt.write_text(
                "\n".join(f"file '{p.resolve().as_posix()}'" for p in seg_paths),
                encoding="utf-8",
            )
            run_cmd(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(base_video)])

        # Tao overlays: Gradient + Hook Banner + Phu de (Karaoke Highlight hoac Static Clean)
        ov_dir = work_dir / "overlays"
        ov_dir.mkdir(parents=True, exist_ok=True)
        bk = self.seed["brand_kit"]
        safe_zone = bk["reels_safe_zone_pct"]
        typo = bk["typography"]
        colors = bk["colors"]

        grad_png = create_bottom_gradient_png(ov_dir / "bottom_grad.png", width, height, max_alpha=175)
        overlays: List[Tuple[Path, float, float]] = []

        hook = spec.get("hook_banner") or {}
        if hook.get("text"):
            h_png = ov_dir / "hook.png"
            create_text_card_png(
                out_png=h_png,
                canvas_w=width,
                canvas_h=height,
                text=str(hook["text"]),
                y_pct=float(hook.get("y_pct", 14.5)),
                bg_hex=str(hook.get("bg_hex") or colors["bg_box_accent"]),
                text_hex=str(hook.get("text_hex") or colors["text_on_accent"]),
                font_path=self.font_path,
                font_size=int(typo.get("hook_font_size_1080p", 60) * scale_factor),
                safe_zone=safe_zone,
                bg_alpha=242,
                max_words_line=5,
                style="pill",
            )
            overlays.append((h_png, float(hook.get("start_sec", 0.0)), float(hook.get("end_sec", 3.0))))

        use_karaoke = bool(spec.get("has_karaoke_sub", True))
        sub_font_sz = int(54 * scale_factor)

        for s_idx, sb in enumerate(spec.get("subtitle_blocks") or [], start=1):
            sb_text = str(sb["text"]).strip()
            sb_st = float(sb["start_sec"])
            sb_en = float(sb["end_sec"])
            sb_y = float(sb.get("y_pct", 68))
            words = sb_text.split()

            if use_karaoke and len(words) >= 3 and (sb_en - sb_st) >= 0.45:
                step_w = 3 if len(words) >= 6 else 2
                ranges = [(i, min(len(words), i + step_w)) for i in range(0, len(words), step_w)]
                if len(ranges) >= 2 and (ranges[-1][1] - ranges[-1][0]) == 1:
                    ranges[-2] = (ranges[-2][0], ranges[-1][1])
                    ranges.pop()
                tot_w = len(words)
                cur_t = sb_st
                for ri, (w_a, w_b) in enumerate(ranges):
                    frac = (w_b - w_a) / max(1, tot_w)
                    seg_en = sb_en if ri == len(ranges) - 1 else min(sb_en, cur_t + (sb_en - sb_st) * frac)
                    k_png = ov_dir / f"sub_{s_idx:02d}_k{ri + 1}.png"
                    create_karaoke_sub_png(
                        out_png=k_png,
                        canvas_w=width,
                        canvas_h=height,
                        text=sb_text,
                        highlight_range=(w_a, w_b),
                        y_pct=sb_y,
                        font_path=self.font_path,
                        font_size=sub_font_sz,
                        safe_zone=safe_zone,
                        max_words_line=5,
                        highlight_hex="#FFE047",
                    )
                    overlays.append((k_png, round(cur_t, 3), round(max(cur_t + 0.08, seg_en - (0.01 if ri < len(ranges) - 1 else 0.0)), 3)))
                    cur_t = seg_en
            else:
                s_png = ov_dir / f"sub_{s_idx:02d}.png"
                create_text_card_png(
                    out_png=s_png,
                    canvas_w=width,
                    canvas_h=height,
                    text=sb_text,
                    y_pct=sb_y,
                    bg_hex="#000000",
                    text_hex="#FFFFFF",
                    font_path=self.font_path,
                    font_size=sub_font_sz,
                    safe_zone=safe_zone,
                    bg_alpha=0,
                    max_words_line=5,
                    style="reels_clean",
                )
                overlays.append((s_png, sb_st, sb_en))

        total_dur = float(spec["total_duration_sec"])
        bgm_path = self._pick_or_generate_bgm(spec.get("bgm_mood", "lofi_warm_acoustic"), total_dur, work_dir)
        use_sfx = bool(spec.get("has_sfx", True))
        sfx_path: Optional[Path] = None
        if use_sfx:
            cta_t = float(spec["timeline_cuts"][-1]["timeline_start_sec"]) if len(spec["timeline_cuts"]) >= 2 else None
            sfx_times = [float(o) for o in offsets] if offsets else [
                float(c["timeline_end_sec"]) for c in spec["timeline_cuts"][:-1]
            ]
            sfx_path = generate_sfx_track(work_dir / "sfx_track.wav", total_dur, sfx_times, hook_time=0.06, cta_time=cta_t)

        cmd = [
            "ffmpeg", "-y",
            "-i", str(base_video),
            "-i", str(voiceover_wav),
            "-stream_loop", "-1", "-i", str(bgm_path),
            "-i", str(grad_png),
        ]
        sfx_input_idx: Optional[int] = None
        if sfx_path is not None:
            sfx_input_idx = 4
            cmd += ["-i", str(sfx_path)]
            ov_start_idx = 5
        else:
            ov_start_idx = 4

        for png_path, _, _ in overlays:
            cmd += ["-i", str(png_path)]

        filter_lines: List[str] = ["[0:v][3:v]overlay=0:H-h[vgrad]"]
        v_cur = "[vgrad]"
        for idx_o, (_, st, en) in enumerate(overlays):
            in_lbl = f"[{ov_start_idx + idx_o}:v]"
            out_lbl = f"[v{idx_o + 1}]"
            filter_lines.append(
                f"{v_cur}{in_lbl}overlay=0:0:enable='between(t,{st:.3f},{en:.3f})'{out_lbl}"
            )
            v_cur = out_lbl

        bgm_db = float(spec.get("bgm_volume_db", -22.0))
        fade_out_st = max(0.0, total_dur - 0.85)
        if sfx_input_idx is not None:
            filter_lines.append(
                f"[2:a]volume={bgm_db}dB,afade=t=in:st=0:d=0.35,afade=t=out:st={fade_out_st:.2f}:d=0.80[bgm];"
                f"[{sfx_input_idx}:a]volume=-10dB[sfx];"
                f"[1:a][bgm][sfx]amix=inputs=3:duration=first:dropout_transition=2:normalize=0[aout]"
            )
        else:
            filter_lines.append(
                f"[2:a]volume={bgm_db}dB,afade=t=in:st=0:d=0.35,afade=t=out:st={fade_out_st:.2f}:d=0.80[bgm];"
                f"[1:a][bgm]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
            )

        fc_script = work_dir / "filter_complex.txt"
        fc_script.write_text(";\n".join(filter_lines), encoding="utf-8")
        cmd += [
            "-filter_complex_script", str(fc_script),
            "-map", v_cur, "-map", "[aout]",
            "-t", f"{total_dur:.3f}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-map_metadata", "-1",
            str(final_mp4),
        ]
        run_cmd(cmd, timeout=300)

    def _run_visual_qa(
        self,
        final_mp4: Path,
        tts_timestamps: List[Dict[str, Any]],
        work_dir: Path,
    ) -> Tuple[str, str]:
        meta = ffprobe_media(final_mp4)
        if not meta["ok"] or not meta["has_video"] or not meta["has_audio"]:
            return "FAILED", "File MP4 thiếu luồng hình ảnh hoặc âm thanh."

        qa_dir = work_dir / "qa"
        qa_dir.mkdir(parents=True, exist_ok=True)
        parts: List[Dict[str, Any]] = [
            {
                "text": (
                    "Bạn là chuyên viên kiểm duyệt chất lượng Reels (Audio-Visual Alignment QA).\n"
                    "Dưới đây là khung hình chụp giữa mỗi phân cảnh của video thành phẩm kèm ĐÚNG câu thoại đang phát tại giây đó.\n"
                    "Hãy chấm alignment_score (1-10) và kiểm tra:\n"
                    "1. Hình ảnh có khớp ngữ nghĩa với câu thoại không (không mâu thuẫn trắng trợn giữa lời và hình, không chèn sản phẩm lạ vào bài quảng cáo)?\n"
                    "2. Phụ đề có rõ nét, không bị cắt ngoài viền màn hình, không có màn hình đen?\n"
                    "Chỉ trả về 1 JSON thuần: "
                    '{"passed":true,"alignment_score":8.5,"notes":"nhận xét ngắn gọn 1 câu"}'
                )
            }
        ]

        for ts in tts_timestamps[:7]:
            mid_t = min(meta["duration"] - 0.15, max(0.2, (float(ts["start_sec"]) + float(ts["speech_end_sec"])) / 2.0))
            jpg = qa_dir / f"qa_scene_{ts['scene_index']}.jpg"
            run_cmd(
                [
                    "ffmpeg", "-y", "-ss", f"{mid_t:.2f}", "-i", str(final_mp4),
                    "-vframes", "1", "-vf", "scale=400:-2", "-q:v", "4", str(jpg),
                ],
                check=False,
            )
            if jpg.exists():
                b64 = base64.b64encode(jpg.read_bytes()).decode("ascii")
                parts.append({"text": f"Cảnh #{ts['scene_index']} (t={mid_t:.1f}s) | Lời thoại: \"{ts['text']}\""})
                parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64}})

        try:
            res = self.gemini.call_json(
                "Bạn là chuyên viên kiểm duyệt khớp hình-tiếng Reels. Chỉ trả về JSON thuần.",
                parts,
                temperature=0.1,
            )
            score = float(res.get("alignment_score") or 8.0)
            passed = bool(res.get("passed", True)) and score >= 6.5
            notes = f"Alignment {score:.1f}/10 — {str(res.get('notes') or 'Khớp hình tiếng & an toàn Safe Zone.')}"
            return ("PASSED" if passed else "FAILED"), notes
        except Exception as exc:
            return "SKIPPED", f"QA bỏ qua do lỗi API ({exc}), ffprobe hợp lệ {meta['duration']:.1f}s."

    def _execute_render_pass(
        self,
        clips: List[Dict[str, Any]],
        job: Dict[str, Any],
        script_data: Dict[str, Any],
        pass_dir: Path,
        final_mp4: Path,
        dry_run: bool,
    ) -> Dict[str, Any]:
        pass_dir.mkdir(parents=True, exist_ok=True)
        brief_ctx = script_data.get("brief_context") or {}
        job_id = int(job["id"])
        category = str(brief_ctx.get("category") or job.get("category") or "DECOR").upper()
        is_experiment = bool(job.get("is_experiment") or script_data.get("is_experiment"))
        active_exp = self.learning_ctx.get("active_experiment")

        vplan = self._analyze_and_write_remix_script(clips, job, script_data, pass_dir)
        aes_score = float(vplan.get("aesthetic_score") or 7.5)
        aes_passed = bool(vplan.get("aesthetic_passed", True)) and aes_score >= 5.5
        print(f"  [AESTHETIC GATE] Diem hinh anh Anchor: {aes_score:.1f}/10 | Dat: {aes_passed} | {vplan.get('aesthetic_notes', '')}")
        if not aes_passed:
            return {
                "aes_passed": False,
                "aes_score": aes_score,
                "aes_notes": str(vplan.get("aesthetic_notes") or "Video goc xau/roi"),
            }

        style_code, style_cfg, exp_var, exp_val = self._resolve_style_pack(
            requested_style=str(vplan.get("render_style_code") or ""),
            category=category,
            is_experiment=is_experiment,
            active_exp=active_exp,
        )

        visual_scenes = vplan["visual_scenes"]
        used_moment_ids = set()
        if brief_ctx.get("anchor_moment_id"):
            used_moment_ids.add(int(brief_ctx["anchor_moment_id"]))

        anchor_scene_cnt = 0
        moment_scene_cnt = 0
        for sc in visual_scenes:
            if sc.get("clip_role") == "MOMENT_BANK":
                moment_scene_cnt += 1
                if sc.get("moment_id"):
                    used_moment_ids.add(int(sc["moment_id"]))
            else:
                anchor_scene_cnt += 1
            split_tag = f" + SPLIT:{sc['split_clip_id']}" if sc.get("split_clip_id") else ""
            print(
                f"    - Canh {sc['scene_index']} [{sc['clip_id']}{split_tag} | {sc['clip_role']} | "
                f"{sc['visual_start_sec']:.1f}-{sc['visual_end_sec']:.1f}s]: \"{sc['voiceover']}\" "
                f"(Hinh: {sc['what_is_actually_shown'][:65]})"
            )

        voiceover_wav, tts_timestamps, total_dur, used_eng = synthesize_scene_voiceover(
            visual_scenes, self.seed["brand_kit"]["audio"], pass_dir
        )
        avg_wps = round(sum(x["word_count"] for x in tts_timestamps) / max(total_dur, 0.1), 2)
        print(
            f"  [TTS v6.0] Tong thoi luong: {total_dur:.2f}s (+0.55s duoi) | Engine: {used_eng} | "
            f"Toc do: {avg_wps} tu/giay | Remix: {anchor_scene_cnt} Anchor + {moment_scene_cnt} Moment"
        )
        print(
            f"  [STYLE v6.0] Pack={style_code} | xfade={style_cfg['transition_pack']} | "
            f"Color={style_cfg['color_preset']} | SFX={style_cfg['has_sfx']} | Karaoke={style_cfg['has_karaoke_sub']}"
        )

        if not dry_run:
            self.worker.patch(
                f"/api/video-jobs/{job_id}",
                {
                    "status": "EDITING",
                    "scene_tags_json": visual_scenes,
                    "tts_timestamps_json": tts_timestamps,
                    "duration_sec": total_dur,
                },
            )

        clean_spec = self._build_locked_spec(vplan, clips, tts_timestamps, total_dur, style_code, style_cfg)
        self._render_ffmpeg(clean_spec, clips, voiceover_wav, pass_dir, final_mp4)
        final_info = ffprobe_media(final_mp4)
        print(
            f"  [RENDER] Xuat thanh cong {final_mp4.name} "
            f"({final_info['width']}x{final_info['height']}, {final_info['duration']:.2f}s, "
            f"{final_mp4.stat().st_size / (1024 * 1024):.2f} MB)"
        )

        qa_status, qa_notes = self._run_visual_qa(final_mp4, tts_timestamps, pass_dir)
        print(f"  [SEMANTIC QA] {qa_status}: {qa_notes}")

        actual_hook_spoken = visual_scenes[0]["voiceover"] if visual_scenes else str(vplan.get("hook_banner_text") or "")
        vo_summary = " | ".join(sc["voiceover"] for sc in visual_scenes)[:580]
        video_dna = {
            "video_job_id": job_id,
            "script_id": int(job["script_id"]),
            "page_id": str(job.get("page_id") or self.page_id),
            "niche_group": str(self.learning_ctx.get("niche_group") or "HOME_DECOR"),
            "content_type": str(job.get("content_type") or brief_ctx.get("content_type") or "KEO_FOLLOW").upper(),
            "category": category,
            "series_name": job.get("series_name") or script_data.get("series_name"),
            "actual_hook_text": actual_hook_spoken[:280],
            "actual_hook_type": str(vplan.get("actual_hook_type") or "TO_MO").upper()[:60],
            "actual_voiceover_summary": vo_summary,
            "render_style_code": style_code,
            "transition_pack": clean_spec["transition_pack"],
            "color_preset": clean_spec["color_preset"],
            "bgm_mood": clean_spec["bgm_mood"],
            "has_sfx": bool(clean_spec["has_sfx"]),
            "has_karaoke_sub": bool(clean_spec["has_karaoke_sub"]),
            "duration_sec": round(final_info["duration"], 2),
            "anchor_scene_count": anchor_scene_cnt,
            "moment_scene_count": moment_scene_cnt,
            "used_moment_ids_json": sorted(used_moment_ids),
            "is_experiment": is_experiment,
            "experiment_id": int(active_exp["id"]) if active_exp and active_exp.get("id") else None,
            "experiment_variable": exp_var,
            "experiment_variant": exp_val,
        }

        return {
            "aes_passed": True,
            "vplan": vplan,
            "visual_scenes": visual_scenes,
            "tts_timestamps": tts_timestamps,
            "clean_spec": clean_spec,
            "final_info": final_info,
            "qa_status": qa_status,
            "qa_notes": qa_notes,
            "anchor_scene_cnt": anchor_scene_cnt,
            "moment_scene_cnt": moment_scene_cnt,
            "used_moment_ids": used_moment_ids,
            "video_dna": video_dna,
        }

    def process_job(self, job: Dict[str, Any], dry_run: bool = False) -> bool:
        job_id = int(job["id"])
        script_id = int(job["script_id"])
        brief_id = job.get("brief_id")
        title = job.get("title_internal") or f"Job #{job_id}"
        print(f"\n=== [AI 2 PRO REMIX v6.0] XU LY VIDEO JOB #{job_id}: {title} ===")

        if not dry_run:
            self.worker.patch(f"/api/video-jobs/{job_id}", {"status": "TAGGING"})

        script_data = safe_json_loads(job.get("script_json"), {})
        brief_ctx = script_data.get("brief_context") or {}
        raw_media = safe_json_loads(job.get("raw_media_urls_json"), [])
        if not raw_media:
            self.worker.enqueue_ai5_task(
                "SCAN_SHOPEE_PRODUCTS", "AI2", 2,
                {"brief_id": brief_id, "reason": f"Job #{job_id} thieu media nguon"},
                dedupe=True,
            )
            raise RuntimeError(f"Job #{job_id} khong co raw_media_urls_json de dung.")

        width, height, _ = self._resolution()
        with tempfile.TemporaryDirectory(prefix=f"aga_job_{job_id}_") as tmp:
            work_dir = Path(tmp)

            anchor_clips = self.downloader.fetch_anchor_clips(raw_media, work_dir, width, height, max_items=4)
            real_anchors = [c for c in anchor_clips if not c.get("is_from_image", False)]
            real_dur = sum(float(c.get("duration_sec") or 0.0) for c in real_anchors)
            if len(real_anchors) >= 1 and real_dur >= 8.0 and len(real_anchors) < len(anchor_clips):
                print(f"  [ANCHOR FILTER v6.0] Da co {real_dur:.1f}s video dong that -> loai bo {len(anchor_clips) - len(real_anchors)} anh tinh.")
                anchor_clips = real_anchors
            if not anchor_clips:
                raise RuntimeError(f"Job #{job_id}: Khong tai duoc clip/anh hop le nao tu {len(raw_media)} link.")

            moment_clips = self._fetch_matching_moments(job, brief_ctx, raw_media, work_dir, max_moments=3)
            all_clips = anchor_clips[:3] + moment_clips
            final_mp4 = self.output_dir / f"job_{job_id}.mp4"

            res = self._execute_render_pass(all_clips, job, script_data, work_dir / "pass_1", final_mp4, dry_run)
            if not res["aes_passed"]:
                reason = f"Aesthetic Gate loai ({res['aes_score']:.1f}/10): {res['aes_notes']}"
                print(f"  [VETO] {reason}")
                if not dry_run:
                    self.worker.patch(f"/api/video-jobs/{job_id}", {"status": "FAILED", "error_message": reason})
                    if brief_id:
                        self.worker.patch(f"/api/briefs/{brief_id}", {"status": "REJECTED", "reject_reason": reason})
                    self.worker.notify("URGENT", f"⚠️ AI 2 TỪ CHỐI VIDEO GỐC XẤU (Job #{job_id})\n• {title}\n• {reason}")
                return False

            if res["qa_status"] == "FAILED" and res["moment_scene_cnt"] > 0:
                print("  [AUTO-RETRY v6.0] Ban Remix khong dat Semantic QA -> tu dong dung lai bang 100% ANCHOR sach!")
                res = self._execute_render_pass(anchor_clips[:3], job, script_data, work_dir / "pass_2", final_mp4, dry_run)
                if not res["aes_passed"]:
                    return False

            vplan = res["vplan"]
            clean_spec = res["clean_spec"]
            final_info = res["final_info"]
            qa_status = res["qa_status"]
            qa_notes = res["qa_notes"]
            used_moment_ids = res["used_moment_ids"]
            video_dna = res["video_dna"]

            final_title = str(vplan.get("title_internal") or title).strip()
            final_caption = str(vplan.get("caption_text") or job.get("caption_text") or "").strip()
            raw_tags = vplan.get("hashtags") or []
            final_tags = " ".join(raw_tags) if isinstance(raw_tags, list) and raw_tags else str(job.get("hashtags_text") or "")

            print(
                f"  [DNA v6.0] Style={video_dna['render_style_code']} | xfade={video_dna['transition_pack']} | "
                f"Color={video_dna['color_preset']} | SFX={video_dna['has_sfx']} | Karaoke={video_dna['has_karaoke_sub']} | "
                f"Hook=\"{video_dna['actual_hook_text'][:70]}\""
            )

            meta_sidecar = self.output_dir / f"job_{job_id}.json"
            meta_sidecar.write_text(
                json.dumps(
                    {
                        "job_id": job_id,
                        "script_id": script_id,
                        "brief_id": brief_id,
                        "page_id": job.get("page_id") or self.page_id,
                        "video_path": str(final_mp4.resolve()),
                        "duration_sec": round(final_info["duration"], 2),
                        "title_internal": final_title,
                        "content_type": job.get("content_type") or "KEO_FOLLOW",
                        "caption_text": final_caption,
                        "hashtags_text": final_tags,
                        "seeding_comments": safe_json_loads(job.get("seeding_comments_json"), []),
                        "affiliate_url": job.get("affiliate_url") or job.get("brief_affiliate_url"),
                        "visual_qa_status": qa_status,
                        "visual_qa_notes": qa_notes,
                        "used_moment_ids": sorted(used_moment_ids),
                        "video_dna": video_dna,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            if not dry_run:
                new_status = "RENDERED" if qa_status != "FAILED" else "HELD_BY_AI3"
                self.worker.patch(
                    f"/api/video-jobs/{job_id}",
                    {
                        "edit_spec_json": clean_spec,
                        "duration_sec": round(final_info["duration"], 2),
                        "visual_qa_status": qa_status,
                        "visual_qa_notes": qa_notes,
                        "status": new_status,
                        "error_message": None if new_status == "RENDERED" else qa_notes,
                    },
                )
                self.worker.patch(f"/api/scripts/{script_id}", {"status": "PRODUCED"})
                if qa_status != "FAILED":
                    try:
                        self.worker.post("/api/v6/video-dna", video_dna)
                        print(f"  [D1 DNA OK] Da luu The ADN cho Job #{job_id} len Cloudflare D1.")
                    except Exception as dna_exc:
                        print(f"  [WARN] Khong luu duoc The ADN Job #{job_id}: {dna_exc}")

                    for mid in sorted(used_moment_ids):
                        try:
                            self.worker.post(f"/api/moments/{mid}/mark-used", {})
                        except Exception as exc:
                            print(f"  [WARN] Khong danh dau mark-used cho Moment #{mid}: {exc}")
                else:
                    self.worker.notify(
                        "URGENT",
                        f"🛑 SEMANTIC QA GIỮ LẠI JOB #{job_id} ({final_title})\n• Lý do: {qa_notes}",
                    )
                    return False

            if qa_status == "FAILED":
                print(f"  [STOP] Job #{job_id} khong dat Semantic QA ({qa_notes}) -> khong tinh la dat chuan.")
                return False

            return True

    def run(self, job_id: Optional[int] = None, max_jobs: int = 2, dry_run: bool = False) -> None:
        page_state = self.worker.get("/api/page-state", params={"page_id": self.page_id}).get("data") or {}
        if not dry_run and int(page_state.get("autopilot_enabled", 1)) == 0:
            print("[PAUSE] Autopilot dang tat (/pause). Dung xuong dung AI 2.")
            return

        self.learning_ctx = fetch_ai2_learning_context(self.worker, self.page_id)
        exp_note = (
            f"A/B={self.learning_ctx['active_experiment'].get('variable_name')}"
            if self.learning_ctx.get("active_experiment")
            else "Khong co A/B"
        )
        print(
            f"[AI 2 LEARNING v6.0] Niche={self.learning_ctx['niche_group']} | "
            f"Playbook={len(self.learning_ctx['playbook_rules'])} luat | "
            f"TopWin={len(self.learning_ctx['top_winners'])} | BotLoss={len(self.learning_ctx['bottom_losers'])} | {exp_note}"
        )

        jobs = self.worker.get(
            "/api/video-jobs", params={"status": "QUEUED", "page_id": self.page_id, "limit": max_jobs}
        ).get("data", [])
        if job_id is not None:
            jobs = [j for j in jobs if int(j["id"]) == job_id]
        if not jobs:
            print("[AI 2 EDITOR] Khong co video job nao o trang thai QUEUED.")
            return

        ok_count = 0
        for job in jobs[:max_jobs]:
            jid = int(job["id"])
            try:
                if self.process_job(job, dry_run=dry_run):
                    ok_count += 1
            except Exception as exc:
                err_text = str(exc)[:600]
                print(f"[ERROR] Loi dung Job #{jid}: {err_text}")
                if not dry_run:
                    retries = int(job.get("retry_count") or 0) + 1
                    next_status = "FAILED" if retries >= 2 else "QUEUED"
                    self.worker.patch(
                        f"/api/video-jobs/{jid}",
                        {"status": next_status, "error_message": err_text, "retry_count": retries},
                    )
                    if next_status == "FAILED":
                        self.worker.notify("URGENT", f"❌ Lỗi dựng video Job #{jid}: {err_text}")

        print(f"\n=== [AI 2 EDITOR v6.0] HOAN TAT: {ok_count}/{len(jobs[:max_jobs])} VIDEO DAT CHUAN ===")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Group Action - AI 2 Pro Remix Director & CapCut-Style v6.0")
    parser.add_argument("--job-id", type=int, default=None, help="Chi dung duy nhat 1 job ID cu the")
    parser.add_argument("--max-jobs", type=int, default=2, help="So video toi da dung moi phien chay")
    parser.add_argument("--output-dir", default="out", help="Thu muc luu file MP4 thanh pham")
    parser.add_argument("--render-profile", choices=["standard_1080p", "high_2k"], default="standard_1080p")
    parser.add_argument("--dry-run", action="store_true", help="Chay dung thu khong ghi de trang thai D1")
    args = parser.parse_args()

    worker_url = os.environ.get("AGA_WORKER_URL", "").strip()
    auth_secret = os.environ.get("AGA_AUTH_SECRET", "").strip()
    gemini_keys = os.environ.get("GEMINI_API_KEYS", "").strip()
    page_id = os.environ.get("META_PAGE_ID", "").strip()
    dl_server_url = os.environ.get("DL_SERVER_URL", "").strip()
    tg_bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()

    missing = [
        k
        for k, v in [
            ("AGA_WORKER_URL", worker_url),
            ("AGA_AUTH_SECRET", auth_secret),
            ("GEMINI_API_KEYS", gemini_keys),
            ("META_PAGE_ID", page_id),
        ]
        if not v
    ]
    if missing:
        print(f"[FATAL] Thieu bien moi truong bat buoc: {', '.join(missing)}")
        sys.exit(1)

    worker = WorkerClient(worker_url, auth_secret)
    gemini = GeminiMultimodalRotator(gemini_keys)
    downloader = MediaDownloader(dl_server_url, tg_bot_token)
    editor = AGAEditor(
        worker=worker,
        gemini=gemini,
        downloader=downloader,
        page_id=page_id,
        output_dir=Path(args.output_dir),
        render_profile=args.render_profile,
    )
    try:
        editor.run(job_id=args.job_id, max_jobs=args.max_jobs, dry_run=args.dry_run)
    finally:
        worker.session.close()


if __name__ == "__main__":
    main()
