#!/usr/bin/env python3
"""
AI GROUP ACTION - AI 2 VISUAL DIRECTOR & AUTO VIDEO EDITOR (PHẦN 5)
Chạy trên GitHub Actions (Ubuntu + FFmpeg)
Thư viện cần cài: requests, edge-tts, Pillow (tùy chọn: yt-dlp)
Đầu ra: out/job_<id>.mp4 + out/job_<id>.json (bàn giao trực tiếp cho Phần 6 aga_publisher.py)
"""

import argparse
import asyncio
import base64
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
GEMINI_MODELS = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-flash-lite"]
BE_VIETNAM_FONT_URL = (
    "https://github.com/google/fonts/raw/main/ofl/bevietnampro/BeVietnamPro-Bold.ttf"
)
SOCIAL_DOMAINS = (
    "tiktok.com",
    "douyin.com",
    "facebook.com",
    "fb.watch",
    "instagram.com",
    "youtube.com",
    "youtu.be",
)


# ============================================================================
# TIỆN ÍCH CHUNG, FFMPEG & JSON
# ============================================================================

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
        raise RuntimeError(f"Lệnh thất bại ({cmd[0]}): {err_tail}")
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
        return {"ok": False, "duration": 0.0, "has_video": False, "has_audio": False}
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

    # Tải font Be Vietnam Pro Bold chuẩn tiếng Việt (chỉ tải 1 lần)
    try:
        r = requests.get(BE_VIETNAM_FONT_URL, timeout=20)
        if r.status_code == 200 and len(r.content) > 10_000:
            cached_font.write_bytes(r.content)
            return str(cached_font)
    except Exception as exc:
        print(f"[WARN] Không tải được BeVietnamPro-Bold.ttf ({exc}), chuyển font hệ thống.")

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


# ============================================================================
# KẾT NỐI WORKER API & GEMINI MULTIMODAL ROTATOR
# ============================================================================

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
                    raise RuntimeError(f"Worker API lỗi [{method} {path}]: {exc}") from exc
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
            print(f"[WARN] Không gửi được Telegram ({tier}): {exc}")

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
            print(f"[WARN] Không tạo được phiếu AI 5 ({task_type}): {exc}")


class GeminiMultimodalRotator:
    FALLBACK_MODELS = [
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-3-flash-preview",
    ]

    def __init__(self, api_keys_csv: str):
        self.keys = [k.strip() for k in api_keys_csv.split(",") if k.strip()]
        if not self.keys:
            raise ValueError("Thiếu biến môi trường GEMINI_API_KEYS")
        self.cursor = random.randint(0, len(self.keys) - 1)
        self._model_cache: Dict[str, List[str]] = {}

    def _discover_models(self, api_key: str) -> List[str]:
        if api_key in self._model_cache:
            return self._model_cache[api_key]
        import urllib.parse
        base = "https" "://generativelanguage.googleapis.com/v1beta/models"
        try:
            r = requests.get(
                f"{base}?key={urllib.parse.quote(api_key, safe='')}&pageSize=100",
                timeout=12,
            )
            if r.ok:
                skip = ("embedding", "aqa", "imagen", "veo", "tts", "audio", "live", "robotics", "computer-use", "image", "deep-research", "learnlm", "gemma")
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
                        sc += 20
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
        import urllib.parse
        base = "https" "://generativelanguage.googleapis.com/v1beta/models"
        last_error = "Không có phản hồi hợp lệ từ Gemini"

        for offset in range(len(self.keys)):
            idx = (self.cursor + offset) % len(self.keys)
            api_key = self.keys[idx]
            discovered = self._discover_models(api_key)
            models = ([preferred_model] if preferred_model in discovered else []) + [
                m for m in discovered if m != preferred_model
            ]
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
                    resp = requests.post(endpoint, json=body, timeout=90)
                    if resp.status_code in (401, 403):
                        last_error = f"HTTP {resp.status_code} (Key #{idx + 1}): {resp.text[:140]}"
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
                    last_error = f"JSON không hợp lệ từ {model}: {text[:180]}"
                except Exception as exc:
                    last_error = str(exc)
                    time.sleep(1.5)

        raise RuntimeError(f"Toàn bộ Gemini keys/models thất bại: {last_error}")

# ============================================================================
# BỘ TẢI TƯ LIỆU SẠCH (TRỰC TIẾP / DL_SERVER / YT-DLP / ẢNH -> CLIP)
# ============================================================================

class MediaDownloader:
    def __init__(self, dl_server_url: str = ""):
        self.dl_server_url = dl_server_url.rstrip("/")
        self.server_awake = False

    def wake_dl_server(self) -> None:
        if not self.dl_server_url or self.server_awake:
            return
        print(f"[MEDIA] Đánh thức DL server: {self.dl_server_url}")
        for attempt in range(3):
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

    def _is_social_url(self, url: str) -> bool:
        host = urlparse(url).netloc.lower()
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
                    resp = requests.post(ep, json=data, timeout=60, stream=True)
                else:
                    resp = requests.get(ep, params=data, timeout=60, stream=True)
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
            print(f"[WARN] yt-dlp không tải được {url[:60]}: {exc}")
            return False

    def _download_direct_file(self, url: str, target_path: Path) -> bool:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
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
            print(f"[WARN] Lỗi tải trực tiếp {url[:60]}: {exc}")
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
                    "ffmpeg",
                    "-y",
                    "-loop",
                    "1",
                    "-i",
                    str(img_path),
                    "-vf",
                    vf,
                    "-t",
                    str(dur),
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(out_mp4),
                ],
                check=True,
                timeout=90,
            )
            return out_mp4.exists() and ffprobe_media(out_mp4)["has_video"]
        except Exception as exc:
            print(f"[WARN] Không chuyển ảnh thành clip được: {exc}")
            return False

    def fetch_clips(self, raw_urls: List[str], work_dir: Path, width: int, height: int) -> List[Dict[str, Any]]:
        clips: List[Dict[str, Any]] = []
        raw_dir = work_dir / "raw_media"
        raw_dir.mkdir(parents=True, exist_ok=True)

        for idx, url in enumerate(raw_urls[:8], start=1):
            if not isinstance(url, str) or not url.strip():
                continue
            url = url.strip()
            clip_id = f"clip_{idx:02d}"
            out_mp4 = raw_dir / f"{clip_id}.mp4"
            tmp_file = raw_dir / f"{clip_id}_dl.tmp"

            # Hỗ trợ file local khi chạy test ở Phần 8
            if os.path.isfile(url):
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

            # Kiểm tra xem file tải về là ảnh hay video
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
            if meta["ok"] and meta["has_video"] and meta["duration"] >= 1.0:
                clips.append(
                    {
                        "clip_id": clip_id,
                        "path": str(out_mp4),
                        "source_url": url,
                        "duration_sec": round(meta["duration"], 2),
                        "is_from_image": is_image,
                    }
                )
                print(f"  [MEDIA] Sẵn sàng {clip_id}: {meta['duration']:.1f}s (image={is_image})")

        return clips


# ============================================================================
# TỔNG HỢP GIỌNG ĐỌC EDGE-TTS KÈM MỐC THỜI GIAN CHÍNH XÁC
# ============================================================================

async def _edge_tts_save(text: str, voice: str, rate: str, out_mp3: Path) -> None:
    comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await comm.save(str(out_mp3))


def synthesize_scene_voiceover(
    scenes: List[Dict[str, Any]],
    brand_audio: Dict[str, Any],
    work_dir: Path,
) -> Tuple[Path, List[Dict[str, Any]], float]:
    tts_dir = work_dir / "tts"
    tts_dir.mkdir(parents=True, exist_ok=True)
    primary_voice = brand_audio.get("primary_voice_vi", "vi-VN-HoaiMyNeural")
    fallback_voice = brand_audio.get("fallback_voice_vi", "vi-VN-NamMinhNeural")
    rate = brand_audio.get("speech_rate", "+6%")
    pause_sec = 0.16

    silence_wav = tts_dir / "silence.wav"
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=mono",
            "-t",
            str(pause_sec),
            "-c:a",
            "pcm_s16le",
            str(silence_wav),
        ]
    )

    timestamps: List[Dict[str, Any]] = []
    concat_entries: List[Path] = []
    cursor_sec = 0.0

    for i, sc in enumerate(scenes, start=1):
        text = str(sc.get("voiceover") or "").strip()
        if not text:
            continue
        if i > 1:
            time.sleep(0.8)  # Giãn nhịp tránh Microsoft ngắt kết nối 1006

        seg_mp3 = tts_dir / f"seg_{i:02d}.mp3"
        seg_wav = tts_dir / f"seg_{i:02d}.wav"

        ok = False
        used_gtts = False
        for voice in (primary_voice, fallback_voice):
            for attempt in range(2):
                try:
                    asyncio.run(_edge_tts_save(text, voice, rate, seg_mp3))
                    if seg_mp3.exists() and seg_mp3.stat().st_size > 1000:
                        ok = True
                        break
                except Exception as exc:
                    print(f"  [WARN] Edge-TTS ({voice}, lan {attempt + 1}) canh {i}: {exc}")
                    time.sleep(1.8 * (attempt + 1))
            if ok:
                break

        # Dự phòng tự động sang gTTS tiếng Việt nếu IP GitHub bị Microsoft chặn
        if not ok:
            try:
                from gtts import gTTS

                gTTS(text=text, lang="vi", slow=False).save(str(seg_mp3))
                if seg_mp3.exists() and seg_mp3.stat().st_size > 1000:
                    ok = True
                    used_gtts = True
                    print(f"  [TTS] Canh {i} chuyen sang du phong gTTS thanh cong.")
            except Exception as exc:
                print(f"  [WARN] Du phong gTTS loi o canh {i}: {exc}")

        if not ok:
            raise RuntimeError(f"Không thể tạo giọng đọc TTS cho cảnh {i}")

        af_chain = "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB"
        if used_gtts:
            af_chain = f"atempo=1.12,{af_chain}"

        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(seg_mp3),
                "-ar",
                "44100",
                "-ac",
                "1",
                "-af",
                af_chain,
                "-c:a",
                "pcm_s16le",
                str(seg_wav),
            ]
        )
        dur = ffprobe_media(seg_wav)["duration"]
        if dur < 0.3:
            dur = 0.8

        word_count = len([w for w in re.split(r"\s+", text) if w])
        wps = round(word_count / max(dur, 0.1), 2)
        timestamps.append(
            {
                "scene_index": int(sc.get("scene_index") or i),
                "start_sec": round(cursor_sec, 2),
                "end_sec": round(cursor_sec + dur, 2),
                "duration_sec": round(dur, 2),
                "text": text,
                "on_screen_text": str(sc.get("on_screen_text") or "").strip(),
                "visual_direction": str(sc.get("visual_direction") or "").strip(),
                "word_count": word_count,
                "words_per_sec": wps,
            }
        )
        concat_entries.append(seg_wav)
        cursor_sec += dur
        if i < len(scenes):
            concat_entries.append(silence_wav)
            cursor_sec += pause_sec

    if not concat_entries:
        raise RuntimeError("Kịch bản không có lời thoại nào để tạo giọng đọc.")

    list_file = tts_dir / "concat_audio.txt"
    list_file.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in concat_entries),
        encoding="utf-8",
    )
    voiceover_wav = tts_dir / "voiceover_full.wav"
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-af",
            "loudnorm=I=-15:TP=-1.5:LRA=9",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(voiceover_wav),
        ]
    )
    total_dur = round(ffprobe_media(voiceover_wav)["duration"], 2)
    return voiceover_wav, timestamps, total_dur


# ============================================================================
# VẼ KHUNG HOOK & PHỤ ĐỀ CHUẨN REELS SAFE ZONE (PILLOW PNG OVERLAY)
# ============================================================================

def wrap_text_lines(text: str, font: ImageFont.FreeTypeFont, max_width: int, max_words_line: int = 6) -> List[str]:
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
    max_words_line: int = 6,
) -> Path:
    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Khóa chặt tọa độ trong vùng an toàn Reels (Safe Zone)
    left_px = int(canvas_w * (float(safe_zone.get("left_margin_pct", 6)) / 100.0))
    right_margin_px = int(canvas_w * (float(safe_zone.get("right_margin_pct", 18)) / 100.0))
    top_min_px = int(canvas_h * (float(safe_zone.get("top_margin_pct", 14)) / 100.0))
    bottom_max_px = int(canvas_h * (1.0 - float(safe_zone.get("bottom_margin_pct", 28)) / 100.0))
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

    line_metrics = []
    max_line_w = 0
    total_text_h = 0
    line_gap = int(font_size * 0.28)
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=font)
        lw, lh = bb[2] - bb[0], bb[3] - bb[1]
        line_metrics.append((ln, lw, lh, bb[1]))
        max_line_w = max(max_line_w, lw)
        total_text_h += lh
    total_text_h += line_gap * (len(lines) - 1)

    box_w = min(safe_w, max_line_w + pad_x * 2)
    box_h = total_text_h + pad_y * 2

    # Căn giữa bên trong vùng an toàn (lệch nhẹ sang trái để né cột nút Like/Share bên phải)
    box_x = left_px + (safe_w - box_w) // 2
    target_y = int(canvas_h * (float(y_pct) / 100.0))
    box_y = max(top_min_px, min(target_y, bottom_max_px - box_h))

    radius = int(font_size * 0.42)
    # Đổ bóng nhẹ cho chiều sâu ấm cúng
    draw.rounded_rectangle(
        [box_x + 4, box_y + 6, box_x + box_w + 4, box_y + box_h + 6],
        radius=radius,
        fill=(0, 0, 0, 75),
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
        draw.text((tx, cur_y - top_offset), ln, font=font, fill=txt_rgba)
        cur_y += lh + line_gap

    img.save(out_png)
    return out_png


# ============================================================================
# XƯỞNG DỰNG VIDEO AI 2 (VISION TAG -> AI 2 PLAN -> FFMPEG RENDER -> VISUAL QA)
# ============================================================================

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

    def _build_ai2_prompt(self) -> Tuple[str, float, str]:
        global_rules = self.prompts.get("global_rules", [])
        agent = self.prompts["agents"]["ai2_visual_director"]
        lines = global_rules + [""] + agent["system_prompt"]
        lines.append("\nOUTPUT JSON SCHEMA BẮT BUỘC:")
        lines.append(json.dumps(agent["output_schema"], ensure_ascii=False))
        return "\n".join(lines), float(agent.get("temperature", 0.25)), agent.get("model_preference", "gemini-2.5-flash")

    def _tag_clips_with_vision(self, clips: List[Dict[str, Any]], work_dir: Path) -> List[Dict[str, Any]]:
        frames_dir = work_dir / "vision_frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        tagged_all: List[Dict[str, Any]] = []

        sys_prompt = (
            "Bạn là kỹ sư phân tích hình ảnh hậu kỳ nội thất/decor/cây cảnh. "
            "Nhận các khung hình kèm mốc giây từ 1 video gốc, hãy chia thành các phân đoạn cảnh sạch (mỗi đoạn 1.5-3.5 giây), "
            "ghi chú ngắn gọn cảnh đang quay gì, có dính logo/chữ nền tảng khác không, và chấm chất lượng thị giác 1-10. "
            "Chỉ trả về 1 đối tượng JSON thuần: "
            '{"segments":[{"start_sec":0.0,"end_sec":2.5,"description":"...","shot_mood":"PROBLEM|TRANSFORMATION|DETAIL|COZY_RESULT","has_watermark":false,"quality_score":8}]}'
        )

        for clip in clips:
            clip_id = clip["clip_id"]
            dur = float(clip["duration_sec"])
            step = max(1.5, dur / 6.0)
            times = []
            t = 0.2
            while t < dur - 0.2 and len(times) < 6:
                times.append(round(t, 2))
                t += step
            if not times:
                times = [0.0]

            parts: List[Dict[str, Any]] = [
                {
                    "text": json.dumps(
                        {"clip_id": clip_id, "duration_sec": dur, "sampled_timestamps": times},
                        ensure_ascii=False,
                    )
                }
            ]
            for idx_t, ts in enumerate(times):
                f_jpg = frames_dir / f"{clip_id}_{idx_t}.jpg"
                run_cmd(
                    [
                        "ffmpeg",
                        "-y",
                        "-ss",
                        str(ts),
                        "-i",
                        clip["path"],
                        "-vframes",
                        "1",
                        "-vf",
                        "scale=360:-2",
                        "-q:v",
                        "5",
                        str(f_jpg),
                    ],
                    check=False,
                    timeout=30,
                )
                if f_jpg.exists():
                    b64 = base64.b64encode(f_jpg.read_bytes()).decode("ascii")
                    parts.append({"text": f"Frame at t={ts}s:"})
                    parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64}})

            segments = []
            try:
                res = self.gemini.call_json(sys_prompt, parts, temperature=0.2)
                segments = res.get("segments") or []
            except Exception as exc:
                print(f"  [WARN] Gemini Vision gắn thẻ {clip_id} lỗi ({exc}), dùng chia đoạn mặc định.")

            if not segments:
                segments = [
                    {
                        "start_sec": 0.0,
                        "end_sec": min(dur, 2.5),
                        "description": "Cảnh sản phẩm decor thực tế",
                        "shot_mood": "DETAIL",
                        "has_watermark": False,
                        "quality_score": 7,
                    }
                ]

            tagged_all.append(
                {
                    "clip_id": clip_id,
                    "duration_sec": dur,
                    "segments": segments,
                }
            )
            print(f"  [VISION] Đã gắn thẻ {len(segments)} cảnh cho {clip_id}.")

        return tagged_all

    def _normalize_edit_spec(
        self,
        edit_spec: Dict[str, Any],
        clips: List[Dict[str, Any]],
        tts_timestamps: List[Dict[str, Any]],
        total_dur: float,
    ) -> Dict[str, Any]:
        """Chuẩn hóa & khóa an toàn bản vẽ dựng JSON để FFmpeg không bao giờ lệch khung hoặc hụt giây."""
        clip_map = {c["clip_id"]: c for c in clips}
        clip_ids = list(clip_map.keys())
        max_shot = float(self.seed["brand_kit"]["visual_anti_unoriginal"].get("max_static_clip_sec", 2.5))
        motions = ["zoom_in_slow", "zoom_out_slow", "pan_gentle"]

        raw_cuts = edit_spec.get("timeline_cuts") or []
        sanitized: List[Dict[str, Any]] = []
        cursor = 0.0
        idx_fallback = 0

        def add_cut(cid: str, s_start: float, dur_need: float, motion: str) -> None:
            nonlocal cursor
            cinfo = clip_map.get(cid) or clip_map[clip_ids[0]]
            c_dur = float(cinfo["duration_sec"])
            # Cắt nhỏ nếu đoạn dài quá 2.5 giây (chống nội dung không nguyên bản)
            remaining = dur_need
            local_start = max(0.0, min(s_start, max(0.0, c_dur - 0.8)))
            sub_idx = 0
            while remaining > 0.15:
                seg_d = min(remaining, max_shot)
                if local_start + seg_d > c_dur:
                    local_start = 0.0
                    seg_d = min(seg_d, max(0.6, c_dur - 0.05))
                sanitized.append(
                    {
                        "cut_index": len(sanitized) + 1,
                        "source_clip_id": cinfo["clip_id"],
                        "source_start_sec": round(local_start, 2),
                        "source_end_sec": round(local_start + seg_d, 2),
                        "timeline_start_sec": round(cursor, 2),
                        "timeline_end_sec": round(cursor + seg_d, 2),
                        "motion_effect": motion if sub_idx % 2 == 0 else motions[len(sanitized) % len(motions)],
                    }
                )
                cursor += seg_d
                remaining -= seg_d
                local_start = (local_start + seg_d) % max(0.8, c_dur - 0.5)
                sub_idx += 1

        for rc in raw_cuts:
            if cursor >= total_dur - 0.05:
                break
            cid = str(rc.get("source_clip_id") or "")
            if cid not in clip_map:
                cid = clip_ids[idx_fallback % len(clip_ids)]
                idx_fallback += 1
            t_start = float(rc.get("timeline_start_sec") or cursor)
            t_end = float(rc.get("timeline_end_sec") or (t_start + 2.2))
            dur_need = max(0.8, min(t_end - t_start, total_dur - cursor))
            s_start = float(rc.get("source_start_sec") or 0.0)
            motion = str(rc.get("motion_effect") or motions[len(sanitized) % len(motions)])
            if motion not in ("zoom_in_slow", "zoom_out_slow", "pan_gentle", "static_cut"):
                motion = "zoom_in_slow"
            add_cut(cid, s_start, dur_need, motion)

        # Bù thêm cảnh nếu timeline vẫn ngắn hơn tổng thời lượng giọng đọc
        while cursor < total_dur - 0.08:
            cid = clip_ids[idx_fallback % len(clip_ids)]
            idx_fallback += 1
            need = min(max_shot, total_dur - cursor)
            add_cut(cid, 0.0, max(0.4, need), motions[len(sanitized) % len(motions)])

        # Chuẩn hóa phụ đề theo đúng mốc thời gian thật của giọng đọc
        subs = edit_spec.get("subtitle_blocks") or []
        valid_subs = []
        for sb in subs:
            txt = str(sb.get("text") or "").strip()
            st = float(sb.get("start_sec") or 0.0)
            en = float(sb.get("end_sec") or 0.0)
            if txt and en > st + 0.2 and st < total_dur:
                valid_subs.append(
                    {
                        "start_sec": round(max(0.0, st), 2),
                        "end_sec": round(min(total_dur, en), 2),
                        "text": txt,
                        "y_pct": float(sb.get("y_pct") or 64),
                    }
                )
        if not valid_subs:
            for ts in tts_timestamps:
                txt = ts.get("on_screen_text") or ts.get("text")
                if txt:
                    valid_subs.append(
                        {
                            "start_sec": ts["start_sec"],
                            "end_sec": ts["end_sec"],
                            "text": txt,
                            "y_pct": 64.0,
                        }
                    )

        hook = edit_spec.get("hook_banner") or {}
        if not hook.get("text") and tts_timestamps:
            hook = {
                "text": tts_timestamps[0].get("on_screen_text") or tts_timestamps[0].get("text", "")[:40],
                "start_sec": 0.0,
                "end_sec": min(3.0, total_dur),
                "y_pct": 17,
                "bg_hex": self.seed["brand_kit"]["colors"]["bg_box_accent"],
                "text_hex": self.seed["brand_kit"]["colors"]["text_on_accent"],
            }

        return {
            "render_profile": self.render_profile,
            "total_duration_sec": round(total_dur, 2),
            "color_grade_preset": edit_spec.get("color_grade_preset") or "warm_cozy_soft",
            "bgm_mood": edit_spec.get("bgm_mood") or "lofi_warm_acoustic",
            "bgm_volume_db": float(edit_spec.get("bgm_volume_db") or -20),
            "hook_banner": hook,
            "timeline_cuts": sanitized,
            "subtitle_blocks": valid_subs,
        }

    def _pick_bgm_file(self, mood: str) -> Optional[Path]:
        if not BGM_DIR.exists():
            return None
        mood_dir = BGM_DIR / mood
        candidates: List[Path] = []
        if mood_dir.exists():
            candidates = list(mood_dir.glob("*.mp3")) + list(mood_dir.glob("*.wav"))
        if not candidates:
            candidates = list(BGM_DIR.rglob("*.mp3")) + list(BGM_DIR.rglob("*.wav"))
        return random.choice(candidates) if candidates else None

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

        # Bước 1: Dựng từng cut riêng biệt (zoom/pan + chỉnh màu ấm + làm nét nhẹ)
        color_filter = "eq=contrast=1.04:brightness=0.015:saturation=1.07,colorbalance=rs=0.035:gs=0.01:bs=-0.025,unsharp=5:5:0.5:5:5:0.0"
        seg_paths: List[Path] = []

        for cut in spec["timeline_cuts"]:
            c_idx = cut["cut_index"]
            src_path = clip_map[cut["source_clip_id"]]
            ss = float(cut["source_start_sec"])
            dur = max(0.35, float(cut["source_end_sec"]) - ss)
            motion = cut.get("motion_effect", "zoom_in_slow")
            seg_out = cuts_dir / f"seg_{c_idx:03d}.mp4"

            base_vf = f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height}"
            if motion == "zoom_in_slow":
                motion_vf = (
                    f"{base_vf},"
                    f"zoompan=z='min(1+0.0010*on,1.07)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
                )
            elif motion == "zoom_out_slow":
                motion_vf = (
                    f"{base_vf},"
                    f"zoompan=z='max(1.07-0.0010*on,1.0)':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps}"
                )
            elif motion == "pan_gentle":
                pw, ph = int(width * 1.06), int(height * 1.06)
                motion_vf = (
                    f"fps={fps},scale={pw}:{ph}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop={pw}:{ph},"
                    f"crop={width}:{height}:x='(iw-ow)*min(t/{dur:.2f},1)':y='(ih-oh)/2'"
                )
            else:
                motion_vf = base_vf

            full_vf = f"{motion_vf},{color_filter},setsar=1"
            run_cmd(
                [
                    "ffmpeg",
                    "-y",
                    "-ss",
                    f"{ss:.2f}",
                    "-t",
                    f"{dur:.2f}",
                    "-i",
                    src_path,
                    "-vf",
                    full_vf,
                    "-r",
                    str(fps),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "19",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(seg_out),
                ],
                timeout=120,
            )
            seg_paths.append(seg_out)

        # Bước 2: Ghép nối các cut thành video nền liền mạch
        concat_txt = cuts_dir / "concat_video.txt"
        concat_txt.write_text(
            "\n".join(f"file '{p.resolve().as_posix()}'" for p in seg_paths),
            encoding="utf-8",
        )
        base_video = work_dir / "base_concat.mp4"
        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_txt),
                "-c",
                "copy",
                str(base_video),
            ]
        )

        # Bước 3: Tạo lớp đồ họa PNG (Hook Banner + Phụ đề) chuẩn Safe Zone
        ov_dir = work_dir / "overlays"
        ov_dir.mkdir(parents=True, exist_ok=True)
        bk = self.seed["brand_kit"]
        safe_zone = bk["reels_safe_zone_pct"]
        typo = bk["typography"]
        colors = bk["colors"]
        overlays: List[Tuple[Path, float, float]] = []

        hook = spec.get("hook_banner") or {}
        if hook.get("text"):
            h_png = ov_dir / "hook.png"
            create_text_card_png(
                out_png=h_png,
                canvas_w=width,
                canvas_h=height,
                text=str(hook["text"]),
                y_pct=float(hook.get("y_pct", 17)),
                bg_hex=str(hook.get("bg_hex") or colors["bg_box_accent"]),
                text_hex=str(hook.get("text_hex") or colors["text_on_accent"]),
                font_path=self.font_path,
                font_size=int(typo.get("hook_font_size_1080p", 64) * scale_factor),
                safe_zone=safe_zone,
                bg_alpha=242,
                max_words_line=int(typo.get("max_words_per_caption_line", 6)),
            )
            overlays.append((h_png, float(hook.get("start_sec", 0.0)), float(hook.get("end_sec", 3.0))))

        for s_idx, sb in enumerate(spec.get("subtitle_blocks") or [], start=1):
            s_png = ov_dir / f"sub_{s_idx:02d}.png"
            create_text_card_png(
                out_png=s_png,
                canvas_w=width,
                canvas_h=height,
                text=str(sb["text"]),
                y_pct=float(sb.get("y_pct", 64)),
                bg_hex=colors["bg_box_primary"],
                text_hex=colors["text_primary"],
                font_path=self.font_path,
                font_size=int(typo.get("subtitle_font_size_1080p", 48) * scale_factor),
                safe_zone=safe_zone,
                bg_alpha=225,
                max_words_line=int(typo.get("max_words_per_caption_line", 6)),
            )
            overlays.append((s_png, float(sb["start_sec"]), float(sb["end_sec"])))

        # Bước 4: Hòa trộn âm thanh (Voiceover + BGM -20dB nếu có) & xuất MP4 xóa sạch metadata
        bgm_path = self._pick_bgm_file(spec.get("bgm_mood", "lofi_warm_acoustic"))
        cmd = ["ffmpeg", "-y", "-i", str(base_video), "-i", str(voiceover_wav)]
        bgm_input_idx = None
        if bgm_path:
            cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]
            bgm_input_idx = 2

        ov_start_idx = 3 if bgm_path else 2
        for png_path, _, _ in overlays:
            cmd += ["-i", str(png_path)]

        filter_lines: List[str] = []
        v_cur = "[0:v]"
        for idx_o, (_, st, en) in enumerate(overlays):
            in_lbl = f"[{ov_start_idx + idx_o}:v]"
            out_lbl = f"[v{idx_o + 1}]"
            filter_lines.append(
                f"{v_cur}{in_lbl}overlay=0:0:enable='between(t,{st:.2f},{en:.2f})'{out_lbl}"
            )
            v_cur = out_lbl

        if bgm_path and bgm_input_idx is not None:
            bgm_db = float(spec.get("bgm_volume_db", -20))
            filter_lines.append(
                f"[{bgm_input_idx}:a]volume={bgm_db}dB[bgm];"
                f"[1:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            )
            a_map = "[aout]"
        else:
            a_map = "1:a"

        total_dur = float(spec["total_duration_sec"])
        if filter_lines:
            fc_script = work_dir / "filter_complex.txt"
            fc_script.write_text(";\n".join(filter_lines), encoding="utf-8")
            cmd += ["-filter_complex_script", str(fc_script), "-map", v_cur, "-map", a_map]
        else:
            cmd += ["-map", "0:v", "-map", "1:a"]

        cmd += [
            "-t",
            f"{total_dur:.2f}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-map_metadata",
            "-1",
            str(final_mp4),
        ]
        run_cmd(cmd, timeout=300)

    def _run_visual_qa(self, final_mp4: Path, work_dir: Path) -> Tuple[str, str]:
        meta = ffprobe_media(final_mp4)
        if not meta["ok"] or not meta["has_video"] or not meta["has_audio"]:
            return "FAILED", "File MP4 thiếu luồng hình ảnh hoặc âm thanh."

        qa_dir = work_dir / "qa"
        qa_dir.mkdir(parents=True, exist_ok=True)
        sample_ts = [min(1.5, meta["duration"] * 0.2), meta["duration"] * 0.55]
        parts: List[Dict[str, Any]] = [
            {
                "text": (
                    "Kiểm tra nhanh 2 khung hình từ Reels dọc 9:16 đã dựng. "
                    "Đánh giá xem chữ có bị cắt mất ngoài viền màn hình, có lỗi hiển thị màu đen toàn màn hình, "
                    "hoặc có logo nền tảng khác lộ rõ không. Trả JSON thuần: "
                    '{"passed":true,"notes":"ngắn gọn 1 câu"}'
                )
            }
        ]
        for i, ts in enumerate(sample_ts):
            jpg = qa_dir / f"qa_{i}.jpg"
            run_cmd(
                [
                    "ffmpeg",
                    "-y",
                    "-ss",
                    f"{ts:.2f}",
                    "-i",
                    str(final_mp4),
                    "-vframes",
                    "1",
                    "-vf",
                    "scale=420:-2",
                    "-q:v",
                    "4",
                    str(jpg),
                ],
                check=False,
            )
            if jpg.exists():
                b64 = base64.b64encode(jpg.read_bytes()).decode("ascii")
                parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64}})

        try:
            res = self.gemini.call_json(
                "Bạn là chuyên viên QA hậu kỳ video Reels. Chỉ trả về JSON thuần.",
                parts,
                temperature=0.1,
            )
            passed = bool(res.get("passed", True))
            notes = str(res.get("notes") or "Đạt chuẩn hiển thị Safe Zone.")
            return ("PASSED" if passed else "FAILED"), notes
        except Exception as exc:
            # Không chặn video sạch nếu Vision QA tạm thời hết quota
            return "SKIPPED", f"QA bỏ qua do lỗi API ({exc}), ffprobe hợp lệ {meta['duration']:.1f}s."

    def process_job(self, job: Dict[str, Any], dry_run: bool = False) -> bool:
        job_id = int(job["id"])
        script_id = int(job["script_id"])
        title = job.get("title_internal") or f"Job #{job_id}"
        print(f"\n=== [AI 2 EDITOR] XỬ LÝ VIDEO JOB #{job_id}: {title} ===")

        if not dry_run:
            self.worker.patch(f"/api/video-jobs/{job_id}", {"status": "TAGGING"})

        script_data = safe_json_loads(job.get("script_json"), {})
        scenes = script_data.get("scenes") or []
        raw_media = safe_json_loads(job.get("raw_media_urls_json"), [])
        if not scenes:
            raise RuntimeError(f"Job #{job_id} không có mảng scenes trong script_json.")
        if not raw_media:
            self.worker.enqueue_ai5_task(
                "SCAN_SHOPEE_PRODUCTS",
                "AI2",
                2,
                {"brief_id": job.get("brief_id"), "reason": f"Job #{job_id} thiếu media nguồn"},
                dedupe=True,
            )
            raise RuntimeError(f"Job #{job_id} không có raw_media_urls_json để dựng.")

        width, height, _ = self._resolution()
        with tempfile.TemporaryDirectory(prefix=f"aga_job_{job_id}_") as tmp:
            work_dir = Path(tmp)

            # 1. Tải kho tư liệu thật
            clips = self.downloader.fetch_clips(raw_media, work_dir, width, height)
            # UPGRADE_V2_DROP_STATIC: Uu tien 100% clip video dong neu da du >= 12 giay
            _real_clips = [c for c in clips if not (c.get('is_image') if isinstance(c, dict) else getattr(c, 'is_image', False))]
            _real_dur = sum(float((c.get('duration') if isinstance(c, dict) else getattr(c, 'duration', 0)) or 0) for c in _real_clips)
            if len(_real_clips) >= 2 and _real_dur >= 12.0 and len(_real_clips) < len(clips):
                print(f'  [MEDIA FILTER] Đã đủ {_real_dur:.1f}s video động thật ({len(_real_clips)} clip) -> loại bỏ {len(clips) - len(_real_clips)} ảnh tĩnh Shopee!')
                clips = _real_clips
            if not clips:
                raise RuntimeError(f"Job #{job_id}: Không tải được clip/ảnh hợp lệ nào từ {len(raw_media)} link.")

            # 2. Gemini Vision gắn thẻ cảnh
            scene_tags = self._tag_clips_with_vision(clips, work_dir)

            # 3. Tạo giọng đọc Edge-TTS kèm mốc giây
            voiceover_wav, tts_timestamps, total_dur = synthesize_scene_voiceover(
                scenes, self.seed["brand_kit"]["audio"], work_dir
            )
            avg_wps = round(
                sum(x["word_count"] for x in tts_timestamps) / max(total_dur, 0.1), 2
            )
            print(f"  [TTS] Xong giọng đọc: {total_dur:.2f}s | Tốc độ TB: {avg_wps} từ/giây")

            if not dry_run:
                self.worker.patch(
                    f"/api/video-jobs/{job_id}",
                    {
                        "status": "EDITING",
                        "scene_tags_json": scene_tags,
                        "tts_timestamps_json": tts_timestamps,
                        "duration_sec": total_dur,
                    },
                )

            # 4. AI 2 lập bản vẽ dựng JSON (có quyền phủ quyết Veto)
            playbook_ai2 = self.worker.get("/api/playbook", params={"target_ai": "AI2"}).get("data", [])
            sys_ai2, temp_ai2, model_ai2 = self._build_ai2_prompt()
            ai2_input = {
                "render_profile": self.render_profile,
                "brand_kit": self.seed["brand_kit"],
                "active_playbook_rules": [
                    {"rule_code": r["rule_code"], "rule_text": r["rule_text"]} for r in playbook_ai2
                ],
                "script_summary": {
                    "title_internal": title,
                    "hook_type": script_data.get("hook_type"),
                    "total_voiceover_duration_sec": total_dur,
                    "avg_words_per_sec": avg_wps,
                },
                "tts_timestamps": tts_timestamps,
                "available_scene_tags": scene_tags,
            }
            raw_spec = self.gemini.call_json(
                sys_ai2,
                [{"text": json.dumps(ai2_input, ensure_ascii=False)}],
                temperature=temp_ai2,
                preferred_model=model_ai2,
            )

            # Xử lý quyền phủ quyết của AI 2
            if str(raw_spec.get("decision", "")).upper() == "VETO_BACK_TO_AI1":
                reason = raw_spec.get("veto_reason") or "AI 2 phủ quyết do lời thoại quá dài hoặc thiếu cảnh khớp."
                print(f"  [AI 2 VETO] {reason}")
                if not dry_run:
                    self.worker.patch(
                        f"/api/video-jobs/{job_id}",
                        {"status": "FAILED", "error_message": f"AI2 Veto: {reason}"},
                    )
                    self.worker.patch(
                        f"/api/scripts/{script_id}",
                        {"status": "REJECTED_BY_VETO", "veto_reason": f"AI2 Veto: {reason}"},
                    )
                    self.worker.notify("URGENT", f"⚠️ AI 2 PHỦ QUYẾT JOB #{job_id} ({title})\n• Lý do: {reason}")
                return False

            # Chuẩn hóa bản vẽ dựng để FFmpeg chạy không lỗi
            clean_spec = self._normalize_edit_spec(raw_spec, clips, tts_timestamps, total_dur)
            print(
                f"  [AI 2 PLAN] {len(clean_spec['timeline_cuts'])} cuts | "
                f"{len(clean_spec['subtitle_blocks'])} phụ đề | BGM: {clean_spec['bgm_mood']}"
            )

            # 5. Xuất video MP4 chuẩn 9:16
            final_mp4 = self.output_dir / f"job_{job_id}.mp4"
            self._render_ffmpeg(clean_spec, clips, voiceover_wav, work_dir, final_mp4)
            final_info = ffprobe_media(final_mp4)
            print(
                f"  [RENDER] Xuất thành công {final_mp4.name} "
                f"({final_info['width']}x{final_info['height']}, {final_info['duration']:.2f}s, "
                f"{final_mp4.stat().st_size / (1024 * 1024):.2f} MB)"
            )

            # 6. Visual QA tự kiểm tra khung hình
            qa_status, qa_notes = self._run_visual_qa(final_mp4, work_dir)
            print(f"  [VISUAL QA] {qa_status}: {qa_notes}")

            # Lưu file metadata đi kèm cho Phần 6 (aga_publisher.py) đọc ngay
            meta_sidecar = self.output_dir / f"job_{job_id}.json"
            meta_sidecar.write_text(
                json.dumps(
                    {
                        "job_id": job_id,
                        "script_id": script_id,
                        "brief_id": job.get("brief_id"),
                        "page_id": job.get("page_id") or self.page_id,
                        "video_path": str(final_mp4.resolve()),
                        "duration_sec": round(final_info["duration"], 2),
                        "title_internal": title,
                        "content_type": job.get("content_type") or "KEO_FOLLOW",
                        "caption_text": job.get("caption_text") or "",
                        "hashtags_text": job.get("hashtags_text") or "",
                        "seeding_comments": safe_json_loads(job.get("seeding_comments_json"), []),
                        "affiliate_url": job.get("affiliate_url") or job.get("brief_affiliate_url"),
                        "visual_qa_status": qa_status,
                        "visual_qa_notes": qa_notes,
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
                if qa_status == "FAILED":
                    self.worker.notify(
                        "URGENT",
                        f"🛑 VISUAL QA GIỮ LẠI JOB #{job_id} ({title})\n• Lý do: {qa_notes}",
                    )
                    return False

            return True

    def run(self, job_id: Optional[int] = None, max_jobs: int = 2, dry_run: bool = False) -> None:
        page_state = self.worker.get("/api/page-state", params={"page_id": self.page_id}).get("data") or {}
        if not dry_run and int(page_state.get("autopilot_enabled", 1)) == 0:
            print("[PAUSE] Autopilot đang tắt (/pause). Dừng xưởng dựng AI 2.")
            return

        jobs = self.worker.get(
            "/api/video-jobs", params={"status": "QUEUED", "page_id": self.page_id, "limit": max_jobs}
        ).get("data", [])
        if job_id is not None:
            jobs = [j for j in jobs if int(j["id"]) == job_id]
        if not jobs:
            print("[AI 2 EDITOR] Không có video job nào ở trạng thái QUEUED.")
            return

        ok_count = 0
        for job in jobs[:max_jobs]:
            jid = int(job["id"])
            try:
                if self.process_job(job, dry_run=dry_run):
                    ok_count += 1
            except Exception as exc:
                err_text = str(exc)[:600]
                print(f"[ERROR] Lỗi dựng Job #{jid}: {err_text}")
                if not dry_run:
                    retries = int(job.get("retry_count") or 0) + 1
                    next_status = "FAILED" if retries >= 2 else "QUEUED"
                    self.worker.patch(
                        f"/api/video-jobs/{jid}",
                        {"status": next_status, "error_message": err_text, "retry_count": retries},
                    )
                    if next_status == "FAILED":
                        self.worker.notify("URGENT", f"❌ Lỗi dựng video Job #{jid}: {err_text}")

        print(f"\n=== [AI 2 EDITOR] HOÀN TẤT: {ok_count}/{len(jobs[:max_jobs])} VIDEO ĐẠT CHUẨN ===")


# ============================================================================
# ĐIỂM KHỞI CHẠY CHÍNH
# ============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(description="AI Group Action - AI 2 Auto Video Editor")
    parser.add_argument("--job-id", type=int, default=None, help="Chỉ dựng duy nhất 1 job ID cụ thể")
    parser.add_argument("--max-jobs", type=int, default=2, help="Số video tối đa dựng mỗi phiên chạy")
    parser.add_argument("--output-dir", default="out", help="Thư mục lưu file MP4 thành phẩm")
    parser.add_argument("--render-profile", choices=["standard_1080p", "high_2k"], default="standard_1080p")
    parser.add_argument("--dry-run", action="store_true", help="Chạy dựng thử không ghi đè trạng thái D1")
    args = parser.parse_args()

    worker_url = os.environ.get("AGA_WORKER_URL", "").strip()
    auth_secret = os.environ.get("AGA_AUTH_SECRET", "").strip()
    gemini_keys = os.environ.get("GEMINI_API_KEYS", "").strip()
    page_id = os.environ.get("META_PAGE_ID", "").strip()
    dl_server_url = os.environ.get("DL_SERVER_URL", "").strip()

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
        print(f"[FATAL] Thiếu biến môi trường bắt buộc: {', '.join(missing)}")
        sys.exit(1)

    worker = WorkerClient(worker_url, auth_secret)
    gemini = GeminiMultimodalRotator(gemini_keys)
    downloader = MediaDownloader(dl_server_url)
    editor = AGAEditor(
        worker=worker,
        gemini=gemini,
        downloader=downloader,
        page_id=page_id,
        output_dir=Path(args.output_dir),
        render_profile=args.render_profile,
    )
    editor.run(job_id=args.job_id, max_jobs=args.max_jobs, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
