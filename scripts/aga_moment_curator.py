#!/usr/bin/env python3
"""
AI GROUP ACTION v6 - AI 4 MOMENT CURATOR, PLAYBOOK SELF-LEARNING & VIRAL HOOK EXTRACTOR
Luong xu ly:
  1. Tai ngu canh tu hoc v6 tu D1: Playbook AI4 + Top 3 Thang/Thua + niche_group.
  2. Lay video ung vien tu aga_channel_candidates (hoac link truc tiep --direct-urls).
  3. Tai video qua DL_SERVER -> du phong yt-dlp -> tai truc tiep.
  4. Nen proxy 360p 2fps cho Gemini Vision XEM TRUC TIEP cham diem hay/do (1-10) theo dung Playbook.
  5. Video hay -> cat 1-3 khoanh khac dat gia (2.0-4.5s) + ban FULL_ANCHOR (neu >= 8.4/10).
     Dong thoi boc tach cong thuc Hook 3 giay dau & cau truc ke chuyen luu vao /api/v6/viral-hooks.
  6. Chuan hoa 1080x1920 H.264 + AAC im lang (< 17.5 MB) -> Day Telegram Storage -> Xac minh getFile -> Luu D1.
"""

import argparse
import base64
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

HTTPS_SCHEME = "https" + "://"
GEMINI_HOST = ".".join(("generativelanguage", "googleapis", "com"))
VERTEX_HOST = ".".join(("aiplatform", "googleapis", "com"))
TG_API_HOST = ".".join(("api", "telegram", "org"))

DOM_TIKTOK = ".".join(("tiktok", "com"))
DOM_DOUYIN = ".".join(("douyin", "com"))
DOM_IESDOUYIN = ".".join(("iesdouyin", "com"))
DOM_FACEBOOK = ".".join(("facebook", "com"))
DOM_FB = ".".join(("fb", "com"))
DOM_FBWATCH = ".".join(("fb", "watch"))
DOM_IG = ".".join(("instagram", "com"))
DOM_PINIT = ".".join(("pin", "it"))
DOM_SHPEE = ".".join(("shp", "ee"))

VALID_ROLES = {
    "HOOK_STOPPER",
    "PROBLEM_MESSY",
    "SATISFYING_TRANSITION",
    "AESTHETIC_VIBE",
    "DURABILITY_TEST",
    "FULL_KEO_FOLLOW",
}
VALID_TONES = {"WARM", "COOL", "NEUTRAL", "BRIGHT", "DARK"}
MAX_TG_FILE_BYTES = 17_500_000
URL_FINDER = re.compile(r"https?://[^\s,;'\"<>]+", re.IGNORECASE)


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


def run_cmd(cmd: List[str], check: bool = True, timeout: int = 180) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-900:]
        raise RuntimeError(f"Lenh {cmd[0]} that bai (rc={proc.returncode}): {tail}")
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
        "ok": duration > 0.2 and has_video,
        "duration": duration,
        "has_video": has_video,
        "has_audio": has_audio,
        "width": int(v_stream.get("width") or 0),
        "height": int(v_stream.get("height") or 0),
    }


def detect_platform(url: str) -> str:
    low = str(url or "").lower()
    if DOM_TIKTOK in low:
        return "TIKTOK"
    if DOM_DOUYIN in low or DOM_IESDOUYIN in low:
        return "DOUYIN"
    if DOM_FACEBOOK in low or DOM_FB in low or DOM_FBWATCH in low or DOM_IG in low:
        return "REELS"
    if "pinterest." in low or DOM_PINIT in low:
        return "PINTEREST"
    if "shopee." in low or DOM_SHPEE in low:
        return "SHOPEE"
    return "OTHER"


def make_moment_hash(source_url: str, clip_type: str, start_sec: float, end_sec: float) -> str:
    raw = f"{source_url.strip()}|{clip_type.upper()}|{start_sec:.1f}|{end_sec:.1f}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def extract_urls(raw_text: str) -> List[str]:
    found = URL_FINDER.findall(raw_text or "")
    out: List[str] = []
    seen = set()
    for u in found:
        c = u.rstrip(").],!?;:")
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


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


class GeminiVisionCurator:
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
    ) -> Dict[str, Any]:
        last_error = "Khong co phan hoi hop le tu Gemini"
        for offset in range(len(self.keys)):
            idx = (self.cursor + offset) % len(self.keys)
            api_key = self.keys[idx]
            models = self._discover_models(api_key)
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
                            time.sleep(2.0)
                            continue
                        resp.raise_for_status()
                        data = resp.json()
                        text = data["candidates"][0]["content"]["parts"][0]["text"]
                        parsed = safe_json_loads(text)
                        if isinstance(parsed, dict):
                            self.cursor = (idx + 1) % len(self.keys)
                            return parsed
                        last_error = f"JSON khong hop le tu {model}: {text[:160]}"
                    except Exception as exc:
                        last_error = str(exc)
                        time.sleep(1.2)
                if not key_rejected:
                    break
        raise RuntimeError(f"Toan bo Gemini API keys/models that bai: {last_error}")


class VideoFetcher:
    def __init__(self, dl_server_url: str = ""):
        self.dl_server_url = dl_server_url.rstrip("/")
        self.server_awake = False

    def wake_dl_server(self) -> None:
        if not self.dl_server_url or self.server_awake:
            return
        print(f"  [DL] Dang danh thuc Render DL server: {self.dl_server_url}")
        for _ in range(3):
            try:
                r = requests.get(f"{self.dl_server_url}/health", timeout=30)
                if r.status_code < 500:
                    self.server_awake = True
                    return
            except Exception:
                try:
                    requests.get(self.dl_server_url, timeout=30)
                    self.server_awake = True
                    return
                except Exception:
                    time.sleep(4)

    def _download_direct(self, url: str, target: Path) -> bool:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        }
        try:
            r = requests.get(url, headers=headers, timeout=60, stream=True, allow_redirects=True)
            if r.status_code != 200:
                return False
            ctype = r.headers.get("Content-Type", "").lower()
            if "text/html" in ctype or "image/" in ctype:
                return False
            with target.open("wb") as f:
                for chunk in r.iter_content(131072):
                    if chunk:
                        f.write(chunk)
            return target.exists() and target.stat().st_size > 25_000 and ffprobe_media(target)["ok"]
        except Exception:
            return False

    def _download_via_dl_server(self, url: str, target: Path) -> bool:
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
                    with target.open("wb") as f:
                        for chunk in resp.iter_content(131072):
                            if chunk:
                                f.write(chunk)
                    if target.exists() and target.stat().st_size > 25_000 and ffprobe_media(target)["ok"]:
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
                        if self._download_direct(direct, target):
                            return True
            except Exception:
                continue
        return False

    def _download_via_ytdlp(self, url: str, target: Path) -> bool:
        ytdlp_bin = shutil.which("yt-dlp")
        cmd_prefix = [ytdlp_bin] if ytdlp_bin else [sys.executable, "-m", "yt_dlp"]
        out_tpl = str(target.with_suffix(".%(ext)s"))
        try:
            pr = run_cmd(
                cmd_prefix
                + [
                    "-f",
                    "bv*[height<=1920][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
                    "--merge-output-format",
                    "mp4",
                    "--no-playlist",
                    "--max-filesize",
                    "120M",
                    "-o",
                    out_tpl,
                    url,
                ],
                check=False,
                timeout=120,
            )
            if pr.returncode != 0:
                return False
            if target.exists() and target.stat().st_size > 25_000 and ffprobe_media(target)["ok"]:
                return True
            for cand in target.parent.glob(target.stem + ".*"):
                if cand.stat().st_size > 25_000 and ffprobe_media(cand)["ok"]:
                    shutil.move(str(cand), str(target))
                    return True
        except Exception:
            return False
        return False

    def download(self, url: str, target: Path) -> bool:
        if os.path.isfile(url):
            shutil.copy(url, target)
            return ffprobe_media(target)["ok"]
        if self._download_via_dl_server(url, target):
            return True
        if self._download_via_ytdlp(url, target):
            return True
        if self._download_direct(url, target):
            return True
        return False


def fetch_ai4_learning_context(worker: WorkerClient, page_id: str = "") -> Dict[str, Any]:
    """
    v6 (Yeu cau #2): Nap Playbook cua AI 4 + Top 3 video thang/thua + niche_group
    de AI 4 mang 2 biet loai canh nao dang keo view manh ma uu tien cat nhieu hon.
    """
    ctx: Dict[str, Any] = {
        "niche_group": "HOME_DECOR",
        "playbook_rules": [],
        "top_winning_hooks": [],
        "bottom_losing_hooks": [],
    }
    try:
        cfg_params = {"page_id": page_id} if page_id else None
        cfg_res = worker.get("/api/v6/config", params=cfg_params)
        cfg = cfg_res.get("data") or {}
        if cfg.get("niche_group"):
            ctx["niche_group"] = str(cfg["niche_group"]).upper()
    except Exception as exc:
        print(f"[WARN] Khong tai duoc /api/v6/config ({exc}) -> dung niche mac dinh HOME_DECOR.")

    try:
        pb_res = worker.get("/api/playbook", params={"target_ai": "AI4"})
        ctx["playbook_rules"] = [
            {
                "rule_code": r.get("rule_code"),
                "category": r.get("category"),
                "rule_text": r.get("rule_text"),
                "confidence": r.get("confidence_score"),
            }
            for r in (pb_res.get("data") or [])
        ]
    except Exception as exc:
        print(f"[WARN] Khong tai duoc Playbook AI4: {exc}")

    try:
        tb_params: Dict[str, Any] = {"days": 30, "limit": 3}
        if page_id:
            tb_params["page_id"] = page_id
        tb_res = worker.get("/api/v6/top-bottom", params=tb_params)
        ctx["top_winning_hooks"] = [
            {
                "title": w.get("title_internal") or "",
                "actual_hook": w.get("actual_hook_text") or "",
                "views": w.get("views_total") or 0,
                "retention_3s_pct": w.get("retention_3s_pct") or 0,
            }
            for w in (tb_res.get("top_winners") or [])
        ]
        ctx["bottom_losing_hooks"] = [
            {
                "title": l.get("title_internal") or "",
                "actual_hook": l.get("actual_hook_text") or "",
                "views": l.get("views_total") or 0,
            }
            for l in (tb_res.get("bottom_losers") or [])
        ]
    except Exception as exc:
        print(f"[WARN] Khong tai duoc /api/v6/top-bottom: {exc}")

    return ctx


def save_viral_hook_if_worthy(
    worker: WorkerClient,
    ai_res: Dict[str, Any],
    candidate: Dict[str, Any],
    det_cat: str,
    overall_score: float,
    niche_group: str = "HOME_DECOR",
) -> Optional[Dict[str, Any]]:
    """
    v6 Swipe File: Neu video nguon co Hook 3 giay dau xuat sac -> luu vao /api/v6/viral-hooks
    de AI 1 hoc cong thuc gay to mo & cau truc ke chuyen.
    """
    vh = ai_res.get("viral_hook")
    if not isinstance(vh, dict) or not bool(vh.get("worthy")):
        return None
    hook_text = str(vh.get("hook_text") or "").strip()
    if len(hook_text) < 5:
        return None

    v_score = float(vh.get("viral_score") or overall_score or 0.0)
    views_cnt = int(candidate.get("views_count") or 0)
    if v_score < 7.8 and overall_score < 8.0 and views_cnt < 20000:
        return None

    v_url = str(candidate.get("video_url") or "").strip()
    plat = str(candidate.get("platform") or detect_platform(v_url)).upper()
    payload = {
        "niche_group": niche_group,
        "source_platform": plat,
        "source_url": v_url or None,
        "category": det_cat,
        "hook_text": hook_text[:300],
        "hook_visual_pattern": str(vh.get("hook_visual_pattern") or "").strip()[:300],
        "hook_formula": str(vh.get("hook_formula") or "TO_MO_THI_GIAC").strip().upper()[:120],
        "story_structure": str(vh.get("story_structure") or "").strip()[:300],
        "views_count": views_cnt,
        "viral_score": round(max(v_score, overall_score), 2),
        "status": "ACTIVE",
    }
    try:
        res = worker.post("/api/v6/viral-hooks", payload)
        saved_rows = res.get("data") or []
        return saved_rows[0] if saved_rows else None
    except Exception as exc:
        print(f"  -> [WARN] Khong luu duoc Viral Hook vao /api/v6/viral-hooks: {exc}")
        return None


def make_vision_proxy(src_mp4: Path, out_mp4: Path) -> Optional[Path]:
    """Nen nhe 360p 2fps toi da 45s de Gemini Vision xem truc tiep chuyen dong."""
    try:
        run_cmd(
            [
                "ffmpeg", "-y", "-i", str(src_mp4), "-t", "45",
                "-vf", "fps=2,scale=360:-2:flags=fast_bilinear",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "33",
                "-pix_fmt", "yuv420p", "-an", str(out_mp4),
            ],
            check=True,
            timeout=60,
        )
        if out_mp4.exists() and 2_000 < out_mp4.stat().st_size <= 4_500_000:
            return out_mp4
    except Exception:
        pass
    return None


def build_storyboard_parts(src_mp4: Path, dur: float, work_dir: Path) -> List[Dict[str, Any]]:
    parts: List[Dict[str, Any]] = []
    step = max(1.5, min(dur, 45.0) / 8.0)
    t = 0.3
    idx = 0
    while t < min(dur, 45.0) - 0.2 and idx < 8:
        jpg = work_dir / f"sb_{idx}.jpg"
        run_cmd(
            [
                "ffmpeg", "-y", "-ss", f"{t:.2f}", "-i", str(src_mp4),
                "-vframes", "1", "-vf", "scale=360:-2", "-q:v", "5", str(jpg),
            ],
            check=False,
            timeout=25,
        )
        if jpg.exists():
            b64 = base64.b64encode(jpg.read_bytes()).decode("ascii")
            parts.append({"text": f"[Frame t={t:.1f}s / {dur:.1f}s]"})
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64}})
        t += step
        idx += 1
    return parts


def cut_and_compress_clip(
    src_mp4: Path,
    out_mp4: Path,
    start_sec: float,
    end_sec: float,
    max_bytes: int = MAX_TG_FILE_BYTES,
) -> Dict[str, Any]:
    """
    Cat doan [start_sec, end_sec] chuan doc 1080x1920 30fps + AAC im lang (tranh Telegram bien thanh GIF).
    Tu dong ha kich thuoc/bitrate neu vuot nguong 17.5 MB de luon tai nguoc duoc qua getFile (< 20 MB).
    """
    dur = max(1.0, end_sec - start_sec)
    profiles = [
        (1080, 1920, 22, "6500k"),
        (1080, 1920, 26, "4200k"),
        (720, 1280, 25, "3200k"),
    ]

    for w, h, crf, maxrate in profiles:
        pw = int(round(w * 1.04))
        ph = int(round(h * 1.04))
        pw += pw % 2
        ph += ph % 2
        vf = (
            f"fps=30,scale={pw}:{ph}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h},setsar=1"
        )
        run_cmd(
            [
                "ffmpeg", "-y",
                "-ss", f"{start_sec:.2f}",
                "-t", f"{dur:.2f}",
                "-i", str(src_mp4),
                "-f", "lavfi", "-t", f"{dur:.2f}", "-i", "anullsrc=r=44100:cl=mono",
                "-map", "0:v:0", "-map", "1:a:0",
                "-vf", vf,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
                "-maxrate", maxrate, "-bufsize", maxrate,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "64k",
                "-shortest", "-movflags", "+faststart", "-map_metadata", "-1",
                str(out_mp4),
            ],
            check=True,
            timeout=120,
        )
        if out_mp4.exists() and out_mp4.stat().st_size <= max_bytes:
            meta = ffprobe_media(out_mp4)
            if meta["ok"] and meta["has_audio"]:
                return {
                    "ok": True,
                    "size_bytes": out_mp4.stat().st_size,
                    "duration_sec": round(meta["duration"], 2),
                    "width": meta["width"],
                    "height": meta["height"],
                }

    raise RuntimeError(f"Khong the nen clip xuong duoi {max_bytes} bytes.")


def upload_moment_to_telegram(
    tg_token: str,
    tg_storage_chat_id: str,
    mp4_path: Path,
    caption: str,
) -> Dict[str, Any]:
    """Day clip len Telegram Storage va xac minh ngay getFile thanh cong (< 20 MB)."""
    tg_api_base = f"{HTTPS_SCHEME}{TG_API_HOST}/bot{tg_token}"
    with mp4_path.open("rb") as f:
        r_up = requests.post(
            f"{tg_api_base}/sendVideo",
            data={
                "chat_id": tg_storage_chat_id,
                "caption": caption[:1000],
                "supports_streaming": "true",
            },
            files={"video": (mp4_path.name, f, "video/mp4")},
            timeout=90,
        )
    up_js = r_up.json()
    if not r_up.ok or not up_js.get("ok"):
        raise RuntimeError(f"Telegram sendVideo that bai: {up_js}")

    res_msg = up_js["result"]
    msg_id = int(res_msg["message_id"])
    media_obj = res_msg.get("video") or res_msg.get("document") or res_msg.get("animation")
    if not media_obj or not media_obj.get("file_id"):
        raise RuntimeError(f"Khong nhan duoc file_id tu Telegram: {res_msg}")

    file_id = str(media_obj["file_id"])
    unique_id = str(media_obj.get("file_unique_id") or "")

    r_gf = requests.get(
        f"{tg_api_base}/getFile",
        params={"file_id": file_id},
        timeout=25,
    )
    gf_js = r_gf.json()
    if not r_gf.ok or not gf_js.get("ok") or not (gf_js.get("result") or {}).get("file_path"):
        requests.post(
            f"{tg_api_base}/deleteMessage",
            json={"chat_id": tg_storage_chat_id, "message_id": msg_id},
            timeout=15,
        )
        raise RuntimeError(f"Xac minh getFile that bai (da tu xoa tin nhan loi): {gf_js}")

    return {
        "tg_chat_id": tg_storage_chat_id,
        "tg_message_id": msg_id,
        "tg_file_id": file_id,
        "tg_file_unique_id": unique_id,
    }


def analyze_video_for_moments(
    gemini: GeminiVisionCurator,
    src_mp4: Path,
    duration_sec: float,
    candidate: Dict[str, Any],
    work_dir: Path,
    learning_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    lctx = learning_ctx or {}
    sys_prompt = (
        "Bạn là AI 4 — Giám đốc Thẩm định Hình ảnh, Săn Khoảnh Khắc Reels (Moment Bank) kiêm Nhà Phân Tích Hook Viral.\n"
        "NHIỆM VỤ 1 (Lọc & Cắt Khoảnh Khắc theo Playbook đang kích hoạt):\n"
        "- Tham khảo danh sách 'active_playbook_rules' và 'top_winning_hooks' để ưu tiên chấm điểm cao (cộng +0.5 điểm) và cắt những loại cảnh/góc phòng/bối cảnh đang kéo view mạnh trên Fanpage.\n"
        "- LOẠI THẲNG (verdict='REJECT' hoặc overall_quality_score < 7.0) nếu: quay mờ, rung lắc khó chịu, ánh sáng tối bẩn, kho xưởng bừa bộn, chữ giá đỏ/logo dày đặc che giữa khung hình, slide ảnh tĩnh nhàm chán.\n"
        "- CHỌN (verdict='ACCEPT' & overall_quality_score >= 7.0): cắt 1 đến 3 khoảnh khắc sạch nhất (không trùng mốc giây, mỗi đoạn dài 2.0–4.5 giây) với moment_role chuẩn:\n"
        "  • HOOK_STOPPER: chuyển động mở đầu cực hút mắt trong 2-3 giây đầu.\n"
        "  • PROBLEM_MESSY: cảnh bừa bộn/chật chội/lỗi sai không gian gây đồng cảm.\n"
        "  • SATISFYING_TRANSITION: cảnh biến hóa Trước-Sau, bật đèn, sắp xếp đã mắt.\n"
        "  • AESTHETIC_VIBE: góc phòng/không gian/cây xanh chill, ánh sáng đẹp.\n"
        "  • DURABILITY_TEST: cảnh thử độ bền, thao tác tay chứng minh chất lượng.\n"
        "- Đặt is_full_anchor_worthy=true CHỈ KHI toàn bộ video rất xuất sắc (overall_quality_score >= 8.4), có một đoạn liền mạch 10–24 giây cực đẹp và sạch để làm Video Chủ Đạo kéo Follow.\n\n"
        "NHIỆM VỤ 2 (Trích xuất Thư viện Hook Viral — Swipe File v6):\n"
        "- Quan sát kỹ 3 giây đầu và mạch kể của video. Nếu video có cách mở đầu ấn tượng, gây tò mò hoặc lượt xem cao, điền đầy đủ đối tượng 'viral_hook' với worthy=true:\n"
        "  • hook_text: Viết lại thành 1 câu Hook tiếng Việt ngắn gọn sắc bén (6–12 từ) diễn đạt đúng ý tưởng gây tò mò của 3 giây đầu (dịch tự nhiên sang tiếng Việt nếu chữ gốc là tiếng Trung/Anh).\n"
        "  • hook_visual_pattern: Mô tả hành động thị giác cụ thể trong 3 giây đầu tạo sự chú ý.\n"
        "  • hook_formula: 1 mã công thức ngắn IN HOA KHÔNG DẤU (VD: TRUOC_SAU_BIEN_HOA, LOI_SAI_CANH_BAO, CON_SO_DIEN_TICH, THU_DO_BEN, TO_MO_THI_GIAC, GOC_PHONG_CHILL).\n"
        "  • story_structure: Tóm tắt nhịp kể 3–4 bước ngăn cách bằng dấu ' -> '.\n"
        "  • viral_score: Chấm sức hút của công thức Hook này (1–10).\n"
        "- Nếu video mở đầu bình thường không có công thức đáng học, đặt viral_hook.worthy=false.\n\n"
        "CHỈ TRẢ VỀ 1 JSON THUẦN ĐÚNG SCHEMA:\n"
        '{"verdict":"ACCEPT|REJECT","overall_quality_score":8.5,"curator_notes":"Nhận xét ngắn gọn 1 câu","detected_category":"DECOR|PHOI_KHONG_GIAN|CAY_CANH|BAN_GHE|GENERAL","is_full_anchor_worthy":false,"anchor_start_sec":0.0,"anchor_end_sec":15.0,"anchor_description":"...","anchor_color_tone":"WARM|COOL|NEUTRAL|BRIGHT|DARK","moments":[{"start_sec":0.5,"end_sec":3.5,"moment_role":"HOOK_STOPPER","visual_description":"Mô tả chính xác 100% những gì đang diễn ra trong đoạn này","color_tone":"WARM","aesthetic_score":8.6,"has_heavy_text_or_logo":false}],"viral_hook":{"worthy":true,"hook_text":"...","hook_visual_pattern":"...","hook_formula":"TRUOC_SAU_BIEN_HOA","story_structure":"...","viral_score":8.5}}'
    )

    meta_text = json.dumps(
        {
            "platform": candidate.get("platform"),
            "category_hint": candidate.get("category") or "DECOR",
            "title": candidate.get("title") or "",
            "views_count": candidate.get("views_count") or 0,
            "video_duration_sec": round(duration_sec, 2),
            "active_playbook_rules": lctx.get("playbook_rules") or [],
            "top_winning_hooks": lctx.get("top_winning_hooks") or [],
            "bottom_losing_hooks": lctx.get("bottom_losing_hooks") or [],
        },
        ensure_ascii=False,
    )

    proxy = make_vision_proxy(src_mp4, work_dir / "vision_proxy.mp4")
    if proxy:
        raw_b = proxy.read_bytes()
        parts = [
            {"text": f"THÔNG TIN VIDEO NGUỒN & PLAYBOOK TỰ HỌC v6:\n{meta_text}\nHãy xem video đính kèm và phân tích:"},
            {"inlineData": {"mimeType": "video/mp4", "data": base64.b64encode(raw_b).decode("ascii")}},
        ]
        try:
            return gemini.call_json(sys_prompt, parts, temperature=0.25)
        except Exception as exc:
            print(f"  [WARN] Gemini xem video inline loi ({exc}) -> chuyen sang Storyboard khung hinh.")

    sb_parts = [{"text": f"THÔNG TIN VIDEO NGUỒN & PLAYBOOK TỰ HỌC v6:\n{meta_text}"}] + build_storyboard_parts(src_mp4, duration_sec, work_dir)
    return gemini.call_json(sys_prompt, sb_parts, temperature=0.25)


def curate_candidate(
    candidate: Dict[str, Any],
    worker: WorkerClient,
    gemini: GeminiVisionCurator,
    fetcher: VideoFetcher,
    tg_token: str,
    tg_storage_chat_id: str,
    min_moment_score: float = 7.5,
    learning_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    cand_id = candidate.get("id")
    v_url = str(candidate.get("video_url") or "").strip()
    plat = str(candidate.get("platform") or detect_platform(v_url)).upper()
    ch_id = candidate.get("channel_id")
    cat_default = str(candidate.get("category") or "DECOR").upper()
    niche_group = str((learning_ctx or {}).get("niche_group") or "HOME_DECOR").upper()

    print(f"\n=== [CURATOR v6] Ung vien #{cand_id or 'DIRECT'} [{plat}] {v_url} ===")
    with tempfile.TemporaryDirectory(prefix="aga_curate_") as td:
        work_dir = Path(td)
        src_mp4 = work_dir / "source.mp4"

        if not fetcher.download(v_url, src_mp4):
            note = "Khong tai duoc video (private/xoa/anh tinh hoac nen tang chan)."
            print(f"  -> [SKIP] {note}")
            if cand_id:
                worker.patch(f"/api/channel-candidates/{cand_id}", {"status": "DOWNLOAD_FAILED", "curator_notes": note})
            return {"status": "DOWNLOAD_FAILED", "moments_saved": 0, "hooks_saved": 0}

        meta = ffprobe_media(src_mp4)
        dur = float(meta.get("duration") or 0.0)
        if not meta["ok"] or dur < 2.5:
            note = f"Video loi hoac qua ngan ({dur:.1f}s)."
            print(f"  -> [REJECT] {note}")
            if cand_id:
                worker.patch(f"/api/channel-candidates/{cand_id}", {"status": "REJECTED", "curator_score": 0, "curator_notes": note})
            return {"status": "REJECTED", "moments_saved": 0, "hooks_saved": 0}

        print(f"  [OK] Da tai video nguon ({meta['width']}x{meta['height']}, {dur:.1f}s). Dang goi Gemini Vision loc (v6 Playbook)...")
        ai_res = analyze_video_for_moments(gemini, src_mp4, dur, candidate, work_dir, learning_ctx=learning_ctx)
        verdict = str(ai_res.get("verdict") or "REJECT").upper()
        overall_score = float(ai_res.get("overall_quality_score") or 0.0)
        notes = str(ai_res.get("curator_notes") or "").strip()[:300]
        det_cat = str(ai_res.get("detected_category") or cat_default).upper()
        print(f"  [VISION] Verdict={verdict} | Score={overall_score:.1f}/10 | Cat={det_cat} | {notes}")

        # Trich xuat cong thuc Hook Viral luu vao Swipe File v6
        hooks_saved = 0
        saved_hook = save_viral_hook_if_worthy(worker, ai_res, candidate, det_cat, overall_score, niche_group=niche_group)
        if saved_hook:
            hooks_saved = 1
            print(
                f"  -> [VIRAL HOOK v6] Da luu cong thuc #{saved_hook.get('id')} "
                f"[{saved_hook.get('hook_formula')}]: \"{str(saved_hook.get('hook_text') or '')[:80]}\""
            )

        if verdict != "ACCEPT" or overall_score < 7.0:
            if cand_id:
                worker.patch(
                    f"/api/channel-candidates/{cand_id}",
                    {
                        "status": "REJECTED",
                        "curator_score": overall_score,
                        "curator_notes": notes or "Khong dat chuan tham my Reels.",
                        "moments_extracted": 0,
                    },
                )
            return {"status": "REJECTED", "moments_saved": 0, "hooks_saved": hooks_saved}

        to_extract: List[Dict[str, Any]] = []

        for m in (ai_res.get("moments") or [])[:3]:
            if bool(m.get("has_heavy_text_or_logo")):
                continue
            m_score = float(m.get("aesthetic_score") or overall_score)
            if m_score < min_moment_score:
                continue
            st = max(0.0, min(float(m.get("start_sec") or 0.0), max(0.0, dur - 2.0)))
            en = min(dur, float(m.get("end_sec") or (st + 3.0)))
            if en - st > 4.6:
                en = st + 4.5
            if en - st < 1.8:
                en = min(dur, st + 2.2)
            if en - st < 1.5:
                continue
            role = str(m.get("moment_role") or "AESTHETIC_VIBE").upper()
            if role not in VALID_ROLES:
                role = "AESTHETIC_VIBE"
            tone = str(m.get("color_tone") or "WARM").upper()
            if tone not in VALID_TONES:
                tone = "WARM"
            desc = str(m.get("visual_description") or notes or "Khoảnh khắc decor thẩm mỹ").strip()
            to_extract.append(
                {
                    "clip_type": "MOMENT",
                    "moment_role": role,
                    "start_sec": round(st, 2),
                    "end_sec": round(en, 2),
                    "visual_description": desc,
                    "color_tone": tone,
                    "aesthetic_score": round(m_score, 2),
                }
            )

        if bool(ai_res.get("is_full_anchor_worthy")) and overall_score >= 8.4 and dur >= 8.0:
            a_st = max(0.0, min(float(ai_res.get("anchor_start_sec") or 0.0), max(0.0, dur - 8.0)))
            a_en = min(dur, float(ai_res.get("anchor_end_sec") or min(dur, a_st + 20.0)))
            if a_en - a_st > 24.0:
                a_en = a_st + 24.0
            if a_en - a_st >= 8.0:
                a_tone = str(ai_res.get("anchor_color_tone") or "WARM").upper()
                if a_tone not in VALID_TONES:
                    a_tone = "WARM"
                to_extract.append(
                    {
                        "clip_type": "FULL_ANCHOR",
                        "moment_role": "FULL_KEO_FOLLOW",
                        "start_sec": round(a_st, 2),
                        "end_sec": round(a_en, 2),
                        "visual_description": str(ai_res.get("anchor_description") or notes or "Video decor chủ đạo kéo Follow").strip(),
                        "color_tone": a_tone,
                        "aesthetic_score": round(overall_score, 2),
                    }
                )

        if not to_extract:
            if cand_id:
                worker.patch(
                    f"/api/channel-candidates/{cand_id}",
                    {
                        "status": "REJECTED",
                        "curator_score": overall_score,
                        "curator_notes": f"Khong co khoanh khac sach >= {min_moment_score}. {notes}",
                        "moments_extracted": 0,
                    },
                )
            return {"status": "REJECTED", "moments_saved": 0, "hooks_saved": hooks_saved}

        saved_count = 0
        for idx_m, item in enumerate(to_extract, start=1):
            clip_file = work_dir / f"{item['clip_type'].lower()}_{idx_m:02d}.mp4"
            try:
                comp = cut_and_compress_clip(src_mp4, clip_file, item["start_sec"], item["end_sec"])
                cap = (
                    f"[{item['clip_type']} | {item['moment_role']} | {item['aesthetic_score']}/10 | {det_cat} | {item['color_tone']}]\n"
                    f"{item['visual_description'][:260]}\n"
                    f"Nguon ({plat}): {v_url}"
                )
                tg_info = upload_moment_to_telegram(tg_token, tg_storage_chat_id, clip_file, cap)
                m_hash = make_moment_hash(v_url, item["clip_type"], item["start_sec"], item["end_sec"])
                worker.post(
                    "/api/moments",
                    {
                        "channel_id": ch_id,
                        "source_platform": plat,
                        "source_url": v_url,
                        "source_video_hash": m_hash,
                        "clip_type": item["clip_type"],
                        "moment_role": item["moment_role"],
                        "category": det_cat,
                        "visual_description": item["visual_description"],
                        "color_tone": item["color_tone"],
                        "aesthetic_score": item["aesthetic_score"],
                        "duration_sec": comp["duration_sec"],
                        "source_start_sec": item["start_sec"],
                        "source_end_sec": item["end_sec"],
                        "tg_chat_id": tg_info["tg_chat_id"],
                        "tg_message_id": tg_info["tg_message_id"],
                        "tg_file_id": tg_info["tg_file_id"],
                        "tg_file_unique_id": tg_info["tg_file_unique_id"],
                        "file_size_bytes": comp["size_bytes"],
                        "status": "ACTIVE",
                    },
                )
                saved_count += 1
                mb = comp["size_bytes"] / (1024 * 1024)
                print(
                    f"  -> [SAVED #{saved_count}] {item['clip_type']}/{item['moment_role']} "
                    f"({comp['duration_sec']}s, {mb:.2f} MB, tg_msg={tg_info['tg_message_id']}): {item['visual_description'][:60]}"
                )
                time.sleep(1.2)
            except Exception as exc:
                print(f"  -> [WARN] Loi cat/luu khoanh khac #{idx_m}: {exc}")

        final_status = "CURATED" if saved_count > 0 else "FAILED"
        if cand_id:
            worker.patch(
                f"/api/channel-candidates/{cand_id}",
                {
                    "status": final_status,
                    "curator_score": overall_score,
                    "curator_notes": notes,
                    "moments_extracted": saved_count,
                },
            )
        return {"status": final_status, "moments_saved": saved_count, "hooks_saved": hooks_saved}


def main() -> None:
    parser = argparse.ArgumentParser(description="AGA v6 - AI 4 Moment Curator, Playbook Self-Learning & Viral Hook Extractor")
    parser.add_argument("--max-candidates", type=int, default=5, help="So video ung vien toi da loc moi phien")
    parser.add_argument("--min-moment-score", type=float, default=7.5, help="Diem toi thieu de luu 1 khoanh khac")
    parser.add_argument("--direct-urls", default="", help="Dan truc tiep 1 hoac nhieu link video de loc ngay")
    parser.add_argument("--category", default="DECOR", help="Chuyen muc mac dinh cho direct-urls")
    args = parser.parse_args()

    worker_url = os.environ.get("AGA_WORKER_URL", "").strip()
    auth_secret = os.environ.get("AGA_AUTH_SECRET", "").strip()
    gemini_keys = os.environ.get("GEMINI_API_KEYS", "").strip()
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_storage = os.environ.get("TELEGRAM_STORAGE_CHAT_ID", "").strip()
    dl_server = os.environ.get("DL_SERVER_URL", "").strip()
    page_id = os.environ.get("META_PAGE_ID", "").strip()

    missing = [
        k
        for k, v in (
            ("AGA_WORKER_URL", worker_url),
            ("AGA_AUTH_SECRET", auth_secret),
            ("GEMINI_API_KEYS", gemini_keys),
            ("TELEGRAM_BOT_TOKEN", tg_token),
            ("TELEGRAM_STORAGE_CHAT_ID", tg_storage),
        )
        if not v
    ]
    if missing:
        raise SystemExit(f"[FATAL] Thieu bien moi truong bat buoc: {', '.join(missing)}")

    worker = WorkerClient(worker_url, auth_secret)
    gemini = GeminiVisionCurator(gemini_keys)
    fetcher = VideoFetcher(dl_server)

    try:
        learning_ctx = fetch_ai4_learning_context(worker, page_id=page_id)
        print(
            f"[AI 4 LEARNING v6] Niche={learning_ctx['niche_group']} | "
            f"Playbook={len(learning_ctx['playbook_rules'])} luat | "
            f"Top Win={len(learning_ctx['top_winning_hooks'])} | Bottom Loss={len(learning_ctx['bottom_losing_hooks'])}"
        )

        candidates: List[Dict[str, Any]] = []
        direct_list = extract_urls(args.direct_urls)
        if direct_list:
            print(f"[DIRECT MODE] Dang ky {len(direct_list)} link video truc tiep vao D1...")
            reg_items = [
                {
                    "platform": detect_platform(u),
                    "video_url": u,
                    "title": "Direct import by Owner",
                    "views_count": 99999,
                    "category": args.category.upper(),
                    "status": "PENDING",
                }
                for u in direct_list
            ]
            worker.post("/api/channel-candidates", {"items": reg_items})
            all_pending = worker.get("/api/channel-candidates", params={"status": "PENDING", "limit": 100}).get("data") or []
            url_set = set(direct_list)
            candidates = [c for c in all_pending if c.get("video_url") in url_set]
            if not candidates:
                candidates = [{"id": None, "platform": detect_platform(u), "video_url": u, "category": args.category.upper()} for u in direct_list]
        else:
            candidates = worker.get(
                "/api/channel-candidates",
                params={"status": "PENDING", "limit": max(1, min(args.max_candidates, 25))},
            ).get("data") or []

        if not candidates:
            print("[CURATOR] Khong co video ung vien PENDING nao can loc. Hay chay AI 5 Channel Scanner tren PC truoc.")
            return

        print(f"=== [AI 4 CURATOR v6] BAT DAU LOC {len(candidates)} VIDEO UNG VIEN ===")
        curated_videos = 0
        rejected_videos = 0
        failed_videos = 0
        total_moments = 0
        total_hooks = 0

        for cand in candidates[: max(1, args.max_candidates)]:
            try:
                res = curate_candidate(
                    cand,
                    worker=worker,
                    gemini=gemini,
                    fetcher=fetcher,
                    tg_token=tg_token,
                    tg_storage_chat_id=tg_storage,
                    min_moment_score=args.min_moment_score,
                    learning_ctx=learning_ctx,
                )
                st = res.get("status")
                total_moments += int(res.get("moments_saved") or 0)
                total_hooks += int(res.get("hooks_saved") or 0)
                if st == "CURATED":
                    curated_videos += 1
                elif st == "REJECTED":
                    rejected_videos += 1
                else:
                    failed_videos += 1
            except Exception as exc:
                failed_videos += 1
                print(f"  -> [ERROR] Loi khong mong muon voi ung vien #{cand.get('id')}: {exc}")
                if cand.get("id"):
                    try:
                        worker.patch(f"/api/channel-candidates/{cand['id']}", {"status": "FAILED", "curator_notes": str(exc)[:250]})
                    except Exception:
                        pass

        summary = (
            f"🎬 AI 4 MOMENT CURATOR v6 HOÀN TẤT\n"
            f"• Đã duyệt: {curated_videos} video hay | Loại bỏ: {rejected_videos} video dở | Lỗi tải: {failed_videos}\n"
            f"• Khoảnh khắc lưu mới (Telegram Storage): +{total_moments} clip sạch\n"
            f"• Thư viện Hook Viral (v6 Swipe File): +{total_hooks} công thức mở đầu mới."
        )
        print("\n" + summary)
        if curated_videos > 0 or total_moments > 0 or total_hooks > 0:
            worker.notify("DAILY", summary)
    finally:
        worker.session.close()


if __name__ == "__main__":
    main()
