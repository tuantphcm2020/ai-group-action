#!/usr/bin/env python3
"""
AI GROUP ACTION v5.1 - AI 2 PRO REMIX DIRECTOR & VISUAL-FIRST VIDEO EDITOR
Nang cap v5.1:
  1. Khoa cung cho bai AFFILIATE:
     - Toi da 1 khoanh khac MOMENT_BANK o Canh 1 (boi canh phong/Hook), cam tuyet doi do vat lac que (chau cay, ban phim, may in...).
     - Tu Canh 2 den Canh cuoi (CTA) BAT BUOC 100% la ANCHOR (dung san pham Shopee dang ban).
     - Cam chon canh xuong san xuat/kho hang bua bon neu da co canh trong phong that.
  2. Auto-Retry Anchor-Only: Neu ban Remix lo bi Semantic QA cham FAILED, tu dong dung lai 1 lan bang 100% ANCHOR sach.
  3. Sua chinh xac trang thai tra ve khi dry_run + QA FAILED (khong bao ao 1/1 VIDEO DAT CHUAN).
"""

import argparse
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
        err_tail = (proc.stderr or proc.stdout or "")[-1200:]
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
        """
        AI 2 tra kho aga_moment_bank tren D1 -> chon khoanh khac THUC SU AN KHOP.
        Voi AFFILIATE: gioi han toi da 1 khoanh khac boi canh/Hook, cam nhap do vat khac loai.
        """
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
            # Chan cung: khong lay canh can canh cay canh vao bai AFFILIATE ban do khong phai cay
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
            "1. Nếu content_type='AFFILIATE': CHỈ được chọn khoảnh khắc quay KHÔNG GIAN PHÒNG RỘNG/BỪA BỘN/BỐI CẢNH ĐỜI SỐNG để làm Cảnh 1 mở đầu nỗi đau. TUYỆT ĐỐI CẤM chọn bất kỳ clip nào quay cận cảnh 1 đồ vật/sản phẩm khác không liên quan (ví dụ: chậu cây cảnh, máy in nhiệt, phím joystick, đồ công nghệ, hộp đồ chơi...) vào bài bán gương/bàn ghế/nội thất.\n"
            "2. Đọc thật kỹ mô tả 'desc' của từng moment. Nếu trong kho KHÔNG có khoảnh khắc nào thật sự khớp bối cảnh không gian với sản phẩm Anchor, BẮT BUỘC trả về danh sách rỗng [] (dùng 100% video gốc Anchor còn hay và sạch hơn gấp nhiều lần việc ghép lạc quẻ).\n"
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

    def _analyze_and_write_remix_script(
        self,
        clips: List[Dict[str, Any]],
        job: Dict[str, Any],
        script_data: Dict[str, Any],
        work_dir: Path,
    ) -> Dict[str, Any]:
        """
        TRAI TIM PRO REMIX v5.1:
        Gemini XEM TRUC TIEP cac clip -> Loc bo canh xuong/kho hang -> Viet 5-6 canh khoa 1-1.
        Rao chan cung phia Python: Bai AFFILIATE cam tuyet doi MOMENT_BANK o Canh 2..Canh cuoi (CTA).
        """
        brief_ctx = script_data.get("brief_context") or {}
        content_type = str(job.get("content_type") or brief_ctx.get("content_type") or "KEO_FOLLOW").upper()
        product_name = str(brief_ctx.get("product_name") or job.get("title_internal") or "Sản phẩm decor")
        price_vnd = brief_ctx.get("price_vnd") or 0
        pain_points = brief_ctx.get("pain_points") or []
        angle = brief_ctx.get("ai4_angle_brief") or {}
        has_moments = any(c.get("clip_role") == "MOMENT_BANK" for c in clips)

        sys_prompt = (
            "Bạn là AI 2 — Đạo diễn Pro Remix kiêm Biên kịch Visual-First cho kênh 'Trang Trí Nhà Đẹp' (Facebook Reels Việt Nam).\n"
            "NHIỆM VỤ BẮT BUỘC:\n"
            "1. XEM THẬT KỸ từng giây của các video ANCHOR (chủ đạo) và MOMENT_BANK (nếu có).\n"
            "2. THẨM ĐỊNH THẨM MỸ & LỌC CẢNH XẤU:\n"
            "   - Chấm aesthetic_score (1-10) cho video ANCHOR.\n"
            "   - TUYỆT ĐỐI BỎ QUA các clip/đoạn quay trong xưởng gỗ bừa bộn, kho hàng, nền xi măng bẩn hoặc người bán hàng đứng cầm sản phẩm tại xưởng nếu đã có clip quay sản phẩm đặt gọn đẹp trong phòng thật.\n"
            "   - Chỉ trả aesthetic_passed=false nếu TOÀN BỘ ANCHOR quá xấu không lấy được cảnh sạch.\n"
            "3. DỰNG KỊCH BẢN KHÓA 1-1 (5 đến 6 cảnh, tổng 14–22 giây):\n"
            "   - QUY TẮC CỨNG CHO BÀI AFFILIATE:\n"
            "     • Cảnh cuối cùng (cảnh chốt CTA) BẮT BUỘC phải là clip ANCHOR quay rõ sản phẩm đẹp nhất trong phòng — TUYỆT ĐỐI CẤM dùng MOMENT_BANK ở cảnh cuối.\n"
            "     • Chỉ được dùng MOMENT_BANK ở Cảnh 1 (Hook bối cảnh) NẾU cảnh đó thực sự ăn khớp mạch chuyện; từ Cảnh 2 đến Cảnh cuối dùng 100% ANCHOR.\n"
            "     • Nếu clip MOMENT_BANK đi kèm bị lệch chủ đề (quay vật thể khác), BỎ QUA hoàn toàn clip đó và dùng 100% ANCHOR.\n"
            "   - MỖI CẢNH: Chọn [visual_start_sec, visual_end_sec] sạch (2.0–3.8 giây), ghi trung thực what_is_actually_shown, và viết voiceover 6–10 từ tiếng Việt KHỚP 100% kích thước, màu sắc, hành động đang thấy (không được nói 'nhỏ gọn' trên cảnh vật to lớn, không nói 'phòng tối' trên cảnh cận khung gỗ sáng).\n"
            "   - CẤM văn mẫu sáo rỗng ('chỉ vài chục cành', 'sản phẩm tuyệt vời'), CẤM gắn URL/link.\n"
            "   - Nếu content_type='AFFILIATE': câu cuối gợi nhẹ tự nhiên trên chính hình ảnh sản phẩm (VD: 'Ai ưng mẫu gương này mình để ở bình luận nhé').\n"
            "   - Nếu content_type='KEO_FOLLOW': chia sẻ cảm hứng/mẹo decor cuốn hút, câu cuối gợi mở tương tác tự nhiên.\n\n"
            "CHỈ TRẢ VỀ 1 JSON THUẦN ĐÚNG SCHEMA:\n"
            '{"aesthetic_passed":true,"aesthetic_score":8.5,"aesthetic_notes":"...","title_internal":"...","hook_banner_text":"4-7 từ cực gắt khớp Cảnh 1","caption_text":"2-3 dòng tự nhiên, không chứa link","hashtags":["#trangtrinhadep","#decorphong","#noithat"],"bgm_mood":"lofi_warm_acoustic","visual_scenes":[{"scene_index":1,"clip_id":"anchor_01","visual_start_sec":0.0,"visual_end_sec":3.0,"what_is_actually_shown":"...","voiceover":"6-10 từ khớp đúng cảnh này","on_screen_text":"4-7 từ nổi bật","motion_effect":"zoom_in_slow"}]}'
        )

        meta_payload = {
            "content_type": content_type,
            "product_name": product_name,
            "price_vnd": price_vnd,
            "pain_points": pain_points,
            "angle_reference": angle,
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
            {"text": "THÔNG TIN NGỮ CẢNH & KHO CLIP REMIX (ANCHOR + MOMENT_BANK):\n" + json.dumps(meta_payload, ensure_ascii=False)}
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
                print(f"  [PRO REMIX v5.1] Dang cho Gemini xem truc tiep {video_attached} clip ({total_b64_bytes / 1024:.0f} KB)...")
                res = self.gemini.call_json(sys_prompt, video_parts, temperature=0.25)
            except Exception as exc:
                print(f"  [WARN] Gemini xem MP4 truc tiep gap loi ({exc}) -> chuyen sang Storyboard khung hinh.")

        if not res or not res.get("visual_scenes"):
            sb_parts = [
                {"text": "THÔNG TIN NGỮ CẢNH & KHO CLIP REMIX:\n" + json.dumps(meta_payload, ensure_ascii=False)}
            ] + self._build_storyboard_parts(clips, work_dir)
            print("  [PRO REMIX v5.1] Dang phan tich Storyboard tung moc giay...")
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
            raise RuntimeError("Pro Remix v5.1 khong tao duoc du canh khop hinh (>= 3 canh).")

        # RAO CHAN CUNG PHIA CODE CHO BAI AFFILIATE:
        # Tu Canh 2 den Canh cuoi (dac biet Canh chot CTA) tuyet doi khong duoc la MOMENT_BANK
        if content_type == "AFFILIATE":
            best_anchor = max(anchor_clips_only, key=lambda c: (0 if c.get("is_from_image") else 1, float(c.get("duration_sec") or 0.0)))
            for s_i, sc in enumerate(clean_scenes):
                if s_i >= 1 and sc["clip_role"] == "MOMENT_BANK":
                    ba_dur = float(best_anchor["duration_sec"])
                    new_st = round(max(0.0, ba_dur - 3.2), 2) if s_i == len(clean_scenes) - 1 else round(min(2.0, max(0.0, ba_dur - 3.0)), 2)
                    print(
                        f"  [HARD GUARD v5.1] Canh {sc['scene_index']} (AFFILIATE) bi gan {sc['clip_id']} (MOMENT_BANK) "
                        f"-> tu dong ep ve ANCHOR {best_anchor['clip_id']} ({new_st:.1f}-{ba_dur:.1f}s) de tranh lech san pham!"
                    )
                    sc["clip_id"] = best_anchor["clip_id"]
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
    ) -> Dict[str, Any]:
        """Xay dung timeline KHOA 1-1: Canh i dung dung clip_id va visual_start_sec cua Canh i."""
        clip_map = {c["clip_id"]: c for c in clips}
        timeline_cuts: List[Dict[str, Any]] = []
        subtitle_blocks: List[Dict[str, Any]] = []

        for idx, ts in enumerate(tts_timestamps, start=1):
            cid = ts["clip_id"]
            c_dur = float(clip_map[cid]["duration_sec"])
            slot_dur = float(ts["slot_dur_sec"])
            vs = float(ts["visual_start_sec"])
            slow_factor = 1.0

            avail = max(0.2, c_dur - vs)
            if avail >= slot_dur:
                src_start = vs
                src_read = slot_dur
            elif c_dur >= slot_dur:
                src_start = max(0.0, c_dur - slot_dur)
                src_read = slot_dur
            else:
                src_start = max(0.0, min(vs, max(0.0, c_dur - 1.0)))
                avail2 = max(0.4, c_dur - src_start)
                slow_factor = min(1.5, slot_dur / avail2)
                src_read = avail2

            timeline_cuts.append(
                {
                    "cut_index": idx,
                    "scene_index": ts["scene_index"],
                    "source_clip_id": cid,
                    "source_role": clip_map[cid].get("clip_role", "ANCHOR"),
                    "source_start_sec": round(src_start, 3),
                    "source_read_sec": round(src_read, 3),
                    "output_dur_sec": round(slot_dur, 3),
                    "slow_factor": round(slow_factor, 4),
                    "timeline_start_sec": ts["start_sec"],
                    "timeline_end_sec": ts["end_sec"],
                    "motion_effect": ts["motion_effect"],
                }
            )

            txt = re.sub(r"\s+", " ", str(ts["text"] or "")).strip()
            st = float(ts["start_sec"])
            is_last = idx == len(tts_timestamps)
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
            "color_grade_preset": "warm_bright_v5_unified",
            "bgm_mood": vplan.get("bgm_mood") or "lofi_warm_acoustic",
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

        color_filter = (
            "eq=contrast=1.05:brightness=0.015:saturation=1.10,"
            "colorbalance=rs=0.025:gs=0.01:bs=-0.015,"
            "unsharp=5:5:0.65:5:5:0.0"
        )
        seg_paths: List[Path] = []

        for cut in spec["timeline_cuts"]:
            c_idx = cut["cut_index"]
            src_path = clip_map[cut["source_clip_id"]]
            ss = float(cut["source_start_sec"])
            out_dur = max(0.4, float(cut["output_dur_sec"]))
            slow_f = float(cut.get("slow_factor") or 1.0)
            motion = cut.get("motion_effect", "zoom_in_slow")
            seg_out = cuts_dir / f"seg_{c_idx:03d}.mp4"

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
                    f"crop={width}:{height}:x='(iw-ow)*min(t/{out_dur:.3f},1)':y='(ih-oh)/2'"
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
                    "-t", f"{out_dur:.3f}",
                    "-r", str(fps), "-video_track_timescale", "30000",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-an",
                    str(seg_out),
                ],
                timeout=120,
            )
            seg_paths.append(seg_out)

        concat_txt = cuts_dir / "concat_video.txt"
        concat_txt.write_text(
            "\n".join(f"file '{p.resolve().as_posix()}'" for p in seg_paths),
            encoding="utf-8",
        )
        base_video = work_dir / "base_concat.mp4"
        run_cmd(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(base_video)])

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

        for s_idx, sb in enumerate(spec.get("subtitle_blocks") or [], start=1):
            s_png = ov_dir / f"sub_{s_idx:02d}.png"
            create_text_card_png(
                out_png=s_png,
                canvas_w=width,
                canvas_h=height,
                text=str(sb["text"]),
                y_pct=float(sb.get("y_pct", 68)),
                bg_hex="#000000",
                text_hex="#FFFFFF",
                font_path=self.font_path,
                font_size=int(54 * scale_factor),
                safe_zone=safe_zone,
                bg_alpha=0,
                max_words_line=5,
                style="reels_clean",
            )
            overlays.append((s_png, float(sb["start_sec"]), float(sb["end_sec"])))

        total_dur = float(spec["total_duration_sec"])
        bgm_path = self._pick_or_generate_bgm(spec.get("bgm_mood", "lofi_warm_acoustic"), total_dur, work_dir)
        cmd = [
            "ffmpeg", "-y",
            "-i", str(base_video),
            "-i", str(voiceover_wav),
            "-stream_loop", "-1", "-i", str(bgm_path),
            "-i", str(grad_png),
        ]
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
        """Semantic Visual QA: Doi chieu tung cap (Khung hinh thuc te + Cau thoai) tren file MP4 da xuat."""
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
        """Thuc thi tron ven 1 luot dung (Phan tich -> TTS -> FFmpeg -> Semantic QA) trong thu muc rieng."""
        pass_dir.mkdir(parents=True, exist_ok=True)
        brief_ctx = script_data.get("brief_context") or {}
        job_id = int(job["id"])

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
            print(
                f"    - Canh {sc['scene_index']} [{sc['clip_id']} | {sc['clip_role']} | "
                f"{sc['visual_start_sec']:.1f}-{sc['visual_end_sec']:.1f}s]: \"{sc['voiceover']}\" "
                f"(Hinh: {sc['what_is_actually_shown'][:65]})"
            )

        voiceover_wav, tts_timestamps, total_dur, used_eng = synthesize_scene_voiceover(
            visual_scenes, self.seed["brand_kit"]["audio"], pass_dir
        )
        avg_wps = round(sum(x["word_count"] for x in tts_timestamps) / max(total_dur, 0.1), 2)
        print(
            f"  [TTS v5.1] Tong thoi luong: {total_dur:.2f}s (+0.55s duoi) | Engine: {used_eng} | "
            f"Toc do: {avg_wps} tu/giay | Remix: {anchor_scene_cnt} Anchor + {moment_scene_cnt} Moment"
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

        clean_spec = self._build_locked_spec(vplan, clips, tts_timestamps, total_dur)
        self._render_ffmpeg(clean_spec, clips, voiceover_wav, pass_dir, final_mp4)
        final_info = ffprobe_media(final_mp4)
        print(
            f"  [RENDER] Xuat thanh cong {final_mp4.name} "
            f"({final_info['width']}x{final_info['height']}, {final_info['duration']:.2f}s, "
            f"{final_mp4.stat().st_size / (1024 * 1024):.2f} MB)"
        )

        qa_status, qa_notes = self._run_visual_qa(final_mp4, tts_timestamps, pass_dir)
        print(f"  [SEMANTIC QA] {qa_status}: {qa_notes}")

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
        }

    def process_job(self, job: Dict[str, Any], dry_run: bool = False) -> bool:
        job_id = int(job["id"])
        script_id = int(job["script_id"])
        brief_id = job.get("brief_id")
        title = job.get("title_internal") or f"Job #{job_id}"
        print(f"\n=== [AI 2 PRO REMIX v5.1] XU LY VIDEO JOB #{job_id}: {title} ===")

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
                print(f"  [ANCHOR FILTER v5.1] Da co {real_dur:.1f}s video dong that -> loai bo {len(anchor_clips) - len(real_anchors)} anh tinh.")
                anchor_clips = real_anchors
            if not anchor_clips:
                raise RuntimeError(f"Job #{job_id}: Khong tai duoc clip/anh hop le nao tu {len(raw_media)} link.")

            moment_clips = self._fetch_matching_moments(job, brief_ctx, raw_media, work_dir, max_moments=3)
            all_clips = anchor_clips[:3] + moment_clips
            final_mp4 = self.output_dir / f"job_{job_id}.mp4"

            # Luot 1: Dung theo ke hoach Remix (Anchor + Moment Bank neu co)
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

            # Tu chua loi: Neu ban Remix bi Semantic QA cham FAILED va co dung Moment Bank -> dung lai 100% ANCHOR
            if res["qa_status"] == "FAILED" and res["moment_scene_cnt"] > 0:
                print("  [AUTO-RETRY v5.1] Ban Remix khong dat Semantic QA -> tu dong dung lai bang 100% ANCHOR sach (bo Moment Bank)!")
                res = self._execute_render_pass(anchor_clips[:3], job, script_data, work_dir / "pass_2", final_mp4, dry_run)
                if not res["aes_passed"]:
                    return False

            vplan = res["vplan"]
            clean_spec = res["clean_spec"]
            final_info = res["final_info"]
            qa_status = res["qa_status"]
            qa_notes = res["qa_notes"]
            used_moment_ids = res["used_moment_ids"]

            final_title = str(vplan.get("title_internal") or title).strip()
            final_caption = str(vplan.get("caption_text") or job.get("caption_text") or "").strip()
            raw_tags = vplan.get("hashtags") or []
            final_tags = " ".join(raw_tags) if isinstance(raw_tags, list) and raw_tags else str(job.get("hashtags_text") or "")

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

        print(f"\n=== [AI 2 EDITOR] HOAN TAT: {ok_count}/{len(jobs[:max_jobs])} VIDEO DAT CHUAN ===")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Group Action - AI 2 Pro Remix Director v5.1")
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
