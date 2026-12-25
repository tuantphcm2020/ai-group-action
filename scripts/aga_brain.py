#!/usr/bin/env python3
"""
AI GROUP ACTION - CORE BRAIN & SELF-LEARNING ENGINE (PRO REMIX v5.1)
Chay tren GitHub Actions | Thu vien: requests
Modes:
  --mode daily     : AI 4 loc nguyen lieu (Shopee Affiliate + Dong bo FULL_ANCHOR tu Telegram Storage)
                     -> AI 1 <-> AI 3 -> Day hang doi AI 2 Pro Remix Director v5.1
  --mode insights  : Keo Meta Insights (12H/48H/7D), phat hien Viral/Shadowban, mo khoa link an toan
  --mode weekly    : Hop tu hoc toi Chu nhat -> Cap nhat Playbook -> Gui bao cao Tang 3 Telegram
"""

import argparse
import json
import os
import random
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT_DIR / "config"
GRAPH_API_VERSION = "v21.0"
CURRENT_ENGINE_TAG = "remix_v5"

HTTPS_SCHEME = "https" + "://"
GEMINI_HOST = ".".join(("generativelanguage", "googleapis", "com"))
VERTEX_HOST = ".".join(("aiplatform", "googleapis", "com"))
GRAPH_HOST = ".".join(("graph", "facebook", "com"))

DECOR_VIDEO_PLATFORMS = {"TG_ANCHOR", "DECOR_VIDEO", "DOUYIN", "TIKTOK", "REELS", "SHOPEE_VIDEO", "PINTEREST"}
URL_REGEX = re.compile(r"https?://\S+|www\.\S+|shopee\.vn/\S+|shp\.ee/\S+", re.IGNORECASE)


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


def parse_sqlite_utc(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    s = ts.strip().replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(s[:26], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


class WorkerClient:
    def __init__(self, base_url: str, auth_secret: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {auth_secret}",
            "Content-Type": "application/json",
        })

    def request(self, method: str, path: str, params: Optional[dict] = None, payload: Optional[dict] = None) -> Dict[str, Any]:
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

    def enqueue_ai5_task(self, task_type: str, requested_by: str, priority: int, payload: dict, dedupe: bool = True) -> None:
        try:
            self.post("/api/ai5/tasks", {
                "task_type": task_type,
                "requested_by": requested_by,
                "priority": priority,
                "payload_json": payload,
                "dedupe_pending": dedupe,
            })
        except Exception as exc:
            print(f"[WARN] Khong tao duoc phieu AI 5 ({task_type}): {exc}")


class GeminiRotator:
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
        user_payload: Dict[str, Any],
        temperature: float = 0.4,
        preferred_model: str = "gemini-2.5-flash",
    ) -> Dict[str, Any]:
        user_text = json.dumps(user_payload, ensure_ascii=False)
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
                        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
                        "generationConfig": {
                            "temperature": temperature,
                            "responseMimeType": "application/json",
                        },
                    }
                    try:
                        resp = requests.post(endpoint, json=body, timeout=60)
                        if resp.status_code in (401, 403):
                            last_error = f"HTTP {resp.status_code} (Key #{idx + 1})"
                            key_rejected = True
                            break
                        if resp.status_code == 429:
                            last_error = f"HTTP 429 (Key #{idx + 1}, {model})"
                            time.sleep(1.2)
                            continue
                        if resp.status_code == 404:
                            last_error = f"HTTP 404 ({model})"
                            continue
                        if resp.status_code >= 500:
                            last_error = f"HTTP {resp.status_code} Gemini server"
                            time.sleep(1.5)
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
                        time.sleep(1)
                if not key_rejected:
                    break

        raise RuntimeError(f"Toan bo Gemini API keys/models deu that bai: {last_error}")


class MetaGraphClient:
    def __init__(self, page_id: str, access_token: str):
        self.page_id = page_id
        self.token = access_token

    def get_page_followers(self) -> Optional[int]:
        if not self.token or not self.page_id:
            return None
        url = f"{HTTPS_SCHEME}{GRAPH_HOST}/{GRAPH_API_VERSION}/{self.page_id}"
        try:
            resp = requests.get(
                url,
                params={"fields": "followers_count,fan_count,name", "access_token": self.token},
                timeout=20,
            )
            data = resp.json()
            if "error" in data:
                print(f"[WARN] Meta get_page_followers loi: {data['error'].get('message')}")
                return None
            val = data.get("followers_count")
            if val is None:
                val = data.get("fan_count")
            return int(val) if val is not None else None
        except Exception as exc:
            print(f"[WARN] Khong doc duoc followers tu Meta: {exc}")
            return None

    def get_video_metrics(self, fb_video_id: str) -> Dict[str, Any]:
        metrics = {
            "views_total": 0,
            "views_3s": 0,
            "retention_3s_pct": 0.0,
            "avg_watch_time_sec": 0.0,
            "completion_rate_pct": 0.0,
            "non_follower_reach_pct": 0.0,
            "likes_count": 0,
            "comments_count": 0,
            "shares_count": 0,
            "new_follows": 0,
            "video_length_sec": 0.0,
            "ok": False,
        }
        if not self.token or not fb_video_id:
            return metrics

        base_url = f"{HTTPS_SCHEME}{GRAPH_HOST}/{GRAPH_API_VERSION}/{fb_video_id}"
        try:
            resp = requests.get(
                base_url,
                params={
                    "fields": "id,views,length,likes.summary(true).limit(0),comments.summary(true).limit(0)",
                    "access_token": self.token,
                },
                timeout=25,
            )
            data = resp.json()
            if "error" not in data:
                metrics["ok"] = True
                metrics["views_total"] = int(data.get("views") or 0)
                metrics["video_length_sec"] = float(data.get("length") or 0.0)
                metrics["likes_count"] = int(data.get("likes", {}).get("summary", {}).get("total_count") or 0)
                metrics["comments_count"] = int(data.get("comments", {}).get("summary", {}).get("total_count") or 0)
        except Exception as exc:
            print(f"[WARN] Loi doc basic fields cho video {fb_video_id}: {exc}")

        insight_url = f"{base_url}/video_insights"
        metric_sets = [
            "blue_reels_play_count,post_video_avg_time_watched,post_video_views,post_video_followers",
            "total_video_views,total_video_views_unique,total_video_avg_time_watched,total_video_complete_views,total_video_impressions_unique,total_video_impressions_viral_unique",
        ]
        raw_map: Dict[str, float] = {}
        for mset in metric_sets:
            try:
                r = requests.get(insight_url, params={"metric": mset, "access_token": self.token}, timeout=25)
                d = r.json()
                if "data" in d:
                    metrics["ok"] = True
                    for item in d["data"]:
                        name = item.get("name")
                        vals = item.get("values") or []
                        if name and vals:
                            val = vals[0].get("value")
                            if isinstance(val, (int, float)):
                                raw_map[name] = float(val)
            except Exception:
                continue

        views_play = int(raw_map.get("blue_reels_play_count") or raw_map.get("total_video_views") or metrics["views_total"])
        views_3s = int(raw_map.get("post_video_views") or raw_map.get("total_video_views") or metrics["views_total"])
        avg_ms = raw_map.get("post_video_avg_time_watched") or raw_map.get("total_video_avg_time_watched") or 0.0
        avg_sec = round(avg_ms / 1000.0, 2) if avg_ms > 120 else round(avg_ms, 2)

        metrics["views_total"] = max(metrics["views_total"], views_play, views_3s)
        metrics["views_3s"] = views_3s
        metrics["avg_watch_time_sec"] = avg_sec
        metrics["new_follows"] = int(raw_map.get("post_video_followers") or 0)

        if metrics["views_total"] > 0 and views_3s > 0:
            metrics["retention_3s_pct"] = round(min(100.0, (views_3s / metrics["views_total"]) * 100.0), 1)
        if metrics["video_length_sec"] > 0 and avg_sec > 0:
            metrics["completion_rate_pct"] = round(min(150.0, (avg_sec / metrics["video_length_sec"]) * 100.0), 1)
        elif raw_map.get("total_video_complete_views") and metrics["views_total"] > 0:
            metrics["completion_rate_pct"] = round(
                min(100.0, (raw_map["total_video_complete_views"] / metrics["views_total"]) * 100.0), 1
            )

        imp_total = raw_map.get("total_video_impressions_unique") or 0.0
        imp_viral = raw_map.get("total_video_impressions_viral_unique") or 0.0
        if imp_total > 0:
            metrics["non_follower_reach_pct"] = round(min(100.0, (imp_viral / imp_total) * 100.0), 1)

        return metrics


class AGABrain:
    def __init__(self, worker: WorkerClient, gemini: GeminiRotator, meta: MetaGraphClient, page_id: str):
        self.worker = worker
        self.gemini = gemini
        self.meta = meta
        self.page_id = page_id
        self.seed = load_json_file(CONFIG_DIR / "aga_playbook_seed.json")
        self.prompts = load_json_file(CONFIG_DIR / "aga_prompts_4ai.json")

    def build_system_prompt(self, agent_key: str, mode_key: Optional[str] = None) -> Tuple[str, float, str]:
        global_rules = self.prompts.get("global_rules", [])
        agent = self.prompts["agents"][agent_key]
        model = agent.get("model_preference", "gemini-2.5-flash")
        if mode_key:
            mode_cfg = agent["modes"][mode_key]
            lines = global_rules + [""] + mode_cfg["system_prompt"]
            schema = mode_cfg["output_schema"]
            temp = float(mode_cfg.get("temperature", 0.4))
        else:
            lines = global_rules + [""] + agent["system_prompt"]
            schema = agent["output_schema"]
            temp = float(agent.get("temperature", 0.4))

        lines.append("\nOUTPUT JSON SCHEMA BẮT BUỘC:")
        lines.append(json.dumps(schema, ensure_ascii=False))
        return "\n".join(lines), temp, model

    def get_active_playbook(self, target_ai: str) -> List[Dict[str, Any]]:
        res = self.worker.get("/api/playbook", params={"target_ai": target_ai})
        return [
            {
                "rule_code": r["rule_code"],
                "category": r["category"],
                "rule_text": r["rule_text"],
                "confidence": r["confidence_score"],
                "is_locked_core": r["is_locked_core"],
            }
            for r in res.get("data", [])
        ]

    def sync_page_followers(self, page_state: Dict[str, Any]) -> Dict[str, Any]:
        followers = self.meta.get_page_followers()
        if followers is None:
            return page_state
        if followers != int(page_state.get("followers_count") or 0):
            resp = self.worker.post("/api/page-state", {
                "page_id": self.page_id,
                "followers_count": followers,
            })
            page_state["followers_count"] = followers
            page_state["growth_stage"] = resp.get("growth_stage", page_state.get("growth_stage", 1))
            print(f"[SYNC] Cap nhat followers = {followers}, growth_stage = {page_state['growth_stage']}")
        return page_state

    def _sync_full_anchors_to_briefs(self, limit: int = 8) -> int:
        """
        Dong bo cac video FULL_ANCHOR xuat sac tu kho aga_moment_bank (Telegram Storage)
        sang aga_market_briefs (status=BRIEFED, content_type=KEO_FOLLOW) de AI 1 & AI 2 dung ngay.
        LUU Y: Luon de shopee_url="" de AGA Affiliate Auto-Bridge KHONG bao gio nham voi san pham Shopee.
        """
        try:
            res = self.worker.get(
                "/api/moments",
                params={"status": "ACTIVE", "clip_type": "FULL_ANCHOR", "limit": limit},
            )
            anchors = res.get("data") or []
        except Exception as exc:
            print(f"[WARN] Khong doc duoc FULL_ANCHOR tu Moment Bank: {exc}")
            return 0

        synced = 0
        for m in anchors:
            if int(m.get("use_count") or 0) > 0:
                continue
            mid = int(m["id"])
            tg_fid = str(m.get("tg_file_id") or "").strip()
            if not tg_fid:
                continue
            desc = str(m.get("visual_description") or f"Ý tưởng decor không gian #{mid}").strip()
            cat = str(m.get("category") or "DECOR").upper()
            score = float(m.get("aesthetic_score") or 8.8)
            src_plat = str(m.get("source_platform") or "REELS").upper()
            orig_url = str(m.get("source_url") or "").strip()

            try:
                post_res = self.worker.post(
                    "/api/briefs",
                    {
                        "source_platform": "TG_ANCHOR",
                        "content_type": "KEO_FOLLOW",
                        "product_name": desc[:68],
                        "category": cat,
                        "shopee_item_id": f"tg_anchor_{mid}",
                        "shopee_url": "",
                        "affiliate_url": "",
                        "price_vnd": 0,
                        "commission_rate": 0,
                        "rating": 5.0,
                        "sold_count": 100,
                        "in_stock": 1,
                        "raw_reviews_json": [],
                        "raw_media_urls_json": [f"tgfile://{tg_fid}"],
                        "competitor_ref_json": {
                            "anchor_moment_id": mid,
                            "origin_platform": src_plat,
                            "source_url": orig_url,
                            "color_tone": m.get("color_tone") or "WARM",
                            "visual_description": desc,
                            "is_decor_video": True,
                        },
                        "status": "RAW",
                    },
                )
                inserted = post_res.get("inserted_ids") or []
                if inserted:
                    brief_id = int(inserted[0])
                    self.worker.patch(
                        f"/api/briefs/{brief_id}",
                        {
                            "status": "BRIEFED",
                            "ai4_score": score,
                            "content_type": "KEO_FOLLOW",
                            "category": cat,
                            "ai4_pain_points_json": [
                                "Góc phòng hoặc bàn làm việc đơn điệu, thiếu điểm nhấn",
                                "Muốn đổi mới không gian gọn đẹp nhưng chưa có ý tưởng thực tế",
                            ],
                            "ai4_angle_brief": json.dumps(
                                {
                                    "angle": f"Video chủ đạo chất lượng cao từ Telegram Storage (Moment #{mid}, {score}/10): {desc}. AI 2 Pro Remix v5 sẽ xem trực tiếp và kết hợp thêm khoảnh khắc Hook/Vibe khớp tông.",
                                    "visual_selling_points": [desc[:120]],
                                    "is_decor_video": True,
                                    "anchor_moment_id": mid,
                                },
                                ensure_ascii=False,
                            ),
                        },
                    )
                    synced += 1
                    print(f"  -> [TG ANCHOR SYNC] Nap Brief #{brief_id} (KEO_FOLLOW) tu FULL_ANCHOR Moment #{mid} ({cat}, {score}/10)")
            except Exception as exc:
                print(f"  -> [WARN] Loi dong bo FULL_ANCHOR #{mid}: {exc}")

        return synced

    def run_daily(self) -> None:
        print("=== [AGA BRAIN • PRO REMIX v5.1] BAT DAU CHU TRINH DAILY ===")
        page_res = self.worker.get("/api/page-state", params={"page_id": self.page_id})
        page_state = page_res.get("data")
        if not page_state:
            raise RuntimeError(f"Khong tim thay page_id={self.page_id} trong bang aga_page_state")

        if int(page_state.get("autopilot_enabled", 1)) == 0:
            print("[PAUSE] Autopilot dang tat (/pause). Dung chu trinh daily.")
            return

        if page_state.get("recommendable_status") == "RED":
            self.worker.notify("URGENT", "🛑 Page đang ở trạng thái RED. Tạm ngưng tạo kịch bản mới để bảo vệ Page.")
            return

        page_state = self.sync_page_followers(page_state)
        stage_num = int(page_state.get("growth_stage", 1))
        stage_cfg = self.seed["growth_stages"][f"stage_{stage_num}"]
        daily_limit = int(page_state.get("daily_post_limit") or stage_cfg["posts_per_day"])

        self._sync_full_anchors_to_briefs(limit=8)

        stock = self.worker.get("/api/briefs/stock-count")
        total_ready = int(stock.get("total_ready", 0))
        min_req = int(self.seed["operations_guardrails"]["buffer_stock_min_briefs"])
        print(f"[STOCK] Kho dem hien co: {total_ready}/{min_req} (RAW={stock.get('raw_count')}, BRIEFED={stock.get('briefed_count')})")
        if total_ready < min_req:
            self.worker.enqueue_ai5_task(
                "SCAN_SHOPEE_PRODUCTS",
                "AI4",
                3,
                {"target_count": max(10, min_req - total_ready + 5), "reason": "Daily buffer check low stock"},
                dedupe=True,
            )
            if total_ready < 4:
                self.worker.notify("URGENT", f"📦 CẢNH BÁO CẠN KHO NGUYÊN LIỆU!\n• Kho đệm chỉ còn {total_ready} sản phẩm/video.\n• Hãy mở PC chạy AI 5 hoặc quét thêm kênh MXH.")

        self._run_ai4_batch(limit=8)

        raw_queued = self.worker.get("/api/video-jobs", params={"status": "QUEUED", "page_id": self.page_id, "limit": 20}).get("data", [])
        queued_jobs = []
        for qj in raw_queued:
            if str(qj.get("tts_engine") or "") != CURRENT_ENGINE_TAG:
                jid_old = qj["id"]
                print(f"[UPGRADE V5] Huy Job nhap cu #{jid_old} ({qj.get('tts_engine')}) de chay luong Pro Remix v5.")
                try:
                    self.worker.patch(f"/api/video-jobs/{jid_old}", {"status": "FAILED", "error_message": "Archived by Pro Remix v5 upgrade"})
                except Exception as exc:
                    print(f"  [WARN] Khong huy duoc Job cu #{jid_old}: {exc}")
            else:
                queued_jobs.append(qj)

        rendered_jobs = self.worker.get("/api/video-jobs", params={"status": "RENDERED", "page_id": self.page_id, "limit": 20}).get("data", [])
        pending_pipeline = len(queued_jobs) + len(rendered_jobs)
        slots_to_create = max(0, daily_limit - pending_pipeline)
        print(f"[PIPELINE] Video cho dung/dang: {pending_pipeline} | Han muc ngay: {daily_limit} | Can tao moi: {slots_to_create}")

        if slots_to_create == 0:
            print("[OK] Da du kich ban trong hang doi cho hom nay.")
            return

        recent_scripts = self.worker.get("/api/scripts", params={"page_id": self.page_id, "limit": 10}).get("data", [])
        created_count = 0
        for slot_idx in range(slots_to_create):
            desired_type = self._pick_next_content_type(recent_scripts, stage_cfg)
            is_experiment = ((len(recent_scripts) + slot_idx + 1) % 5 == 0)
            ok = self._produce_one_script_with_critic(page_state, desired_type, is_experiment)
            if ok:
                created_count += 1
                recent_scripts.append({"content_type": desired_type})

        print(f"=== [AGA BRAIN] HOAN TAT DAILY: DA DUYET {created_count}/{slots_to_create} KICH BAN MOI ===")

    def _run_ai4_batch(self, limit: int = 8) -> None:
        raw_briefs = self.worker.get("/api/briefs", params={"status": "RAW", "limit": limit}).get("data", [])
        if not raw_briefs:
            print("[AI 4] Khong co brief RAW moi can phan tich.")
            return

        sys_prompt, temp, model = self.build_system_prompt("ai4_market_hunter")
        playbook_ai4 = self.get_active_playbook("AI4")

        for b in raw_briefs:
            brief_id = b["id"]
            src_plat = str(b.get("source_platform") or "").upper()
            media_urls = safe_json_loads(b.get("raw_media_urls_json"), [])
            has_media = len(media_urls) > 0

            if src_plat in DECOR_VIDEO_PLATFORMS:
                if not has_media:
                    self.worker.patch(f"/api/briefs/{brief_id}", {"status": "REJECTED", "ai4_score": 0, "reject_reason": "Thieu link video nguon"})
                    continue
                comp_ref = safe_json_loads(b.get("competitor_ref_json"), {})
                note = str((comp_ref or {}).get("visual_description") or (comp_ref or {}).get("note") or "Biến hóa không gian đẹp mắt.")
                self.worker.patch(f"/api/briefs/{brief_id}", {
                    "status": "BRIEFED",
                    "ai4_score": 9.1,
                    "content_type": "KEO_FOLLOW",
                    "category": b.get("category") or "DECOR",
                    "ai4_pain_points_json": ["Không gian trống trải, thiếu điểm nhấn thẩm mỹ"],
                    "ai4_angle_brief": json.dumps({
                        "angle": f"Video decor thẩm mỹ cao ({src_plat}) để kéo view & follow. Ghi chú: {note}",
                        "visual_selling_points": [note[:120]],
                        "is_decor_video": True,
                    }, ensure_ascii=False),
                })
                print(f"  -> [AI 4 APPROVED • DECOR] Brief #{brief_id} ({src_plat}) -> KEO_FOLLOW")
                continue

            print(f"[AI 4] Dang tham dinh Brief #{brief_id}: {b['product_name']}")
            payload = {
                "active_playbook_rules": playbook_ai4,
                "raw_product_data": {
                    "product_name": b.get("product_name"),
                    "category": b.get("category"),
                    "source_platform": b.get("source_platform"),
                    "price_vnd": b.get("price_vnd"),
                    "commission_rate": b.get("commission_rate"),
                    "rating": b.get("rating"),
                    "sold_count": b.get("sold_count"),
                    "in_stock": b.get("in_stock"),
                    "raw_reviews": safe_json_loads(b.get("raw_reviews_json"), []),
                    "raw_media_urls": media_urls,
                    "competitor_ref": safe_json_loads(b.get("competitor_ref_json"), {}),
                },
            }
            try:
                res = self.gemini.call_json(sys_prompt, payload, temperature=temp, preferred_model=model)
                score = float(res.get("ai4_score") or 0)
                decision = str(res.get("decision") or "REJECTED").upper()

                if decision == "APPROVED" and score >= 7.5 and int(b.get("in_stock", 1)) == 1 and has_media:
                    self.worker.patch(f"/api/briefs/{brief_id}", {
                        "status": "BRIEFED",
                        "ai4_score": score,
                        "content_type": res.get("recommended_content_type") or b.get("content_type") or "AFFILIATE",
                        "category": res.get("category") or b.get("category") or "DECOR",
                        "ai4_pain_points_json": res.get("target_pain_points") or [],
                        "ai4_angle_brief": json.dumps({
                            "angle": res.get("angle_brief_for_ai1"),
                            "visual_selling_points": res.get("visual_selling_points", []),
                            "competitor_pattern_note": res.get("competitor_pattern_note"),
                            "suggested_series_name": res.get("suggested_series_name"),
                        }, ensure_ascii=False),
                    })
                    print(f"  -> [AI 4 APPROVED] Diem {score}/10 | Loai: {res.get('recommended_content_type')}")
                else:
                    reason = res.get("reject_reason") or ("Thieu media that" if not has_media else f"Diem thap ({score}/10)")
                    self.worker.patch(f"/api/briefs/{brief_id}", {
                        "status": "REJECTED",
                        "ai4_score": score,
                        "reject_reason": reason,
                    })
                    print(f"  -> [AI 4 VETO] Tu choi Brief #{brief_id}: {reason}")
            except Exception as exc:
                print(f"  -> [ERROR] AI 4 loi voi Brief #{brief_id}: {exc}")

    def _pick_next_content_type(self, recent_scripts: List[Dict[str, Any]], stage_cfg: Dict[str, Any]) -> str:
        target_aff_ratio = float(stage_cfg["ratio_affiliate_pct"]) / 100.0
        if not recent_scripts:
            return "KEO_FOLLOW"
        aff_count = sum(1 for s in recent_scripts if s.get("content_type") == "AFFILIATE")
        current_aff_ratio = aff_count / max(1, len(recent_scripts))
        return "AFFILIATE" if current_aff_ratio < target_aff_ratio else "KEO_FOLLOW"

    def _select_brief(self, desired_type: str) -> Optional[Dict[str, Any]]:
        def _score_brief(b: Dict[str, Any]) -> float:
            media = safe_json_loads(b.get("raw_media_urls_json"), [])
            src_plat = str(b.get("source_platform") or "").upper()
            video_cnt = 0
            for u in media:
                low = str(u or "").lower().split("?")[0]
                is_img = (
                    any(low.endswith(e) for e in (".jpg", ".jpeg", ".png", ".webp", ".gif", "_tn"))
                    or ("img" + "." + "susercontent" + "." + "com") in low
                    or ("cf" + "." + "shopee" + "." + "vn/file/") in low
                )
                if low and not is_img:
                    video_cnt += 1
            aff = str(b.get("affiliate_url") or "").lower()
            has_aff = (("s" + "." + "shopee" + "." + "vn") in aff) or (("shp" + "." + "ee") in aff) or (("shope" + "." + "ee") in aff)
            sc = float(b.get("ai4_score") or 7.5) * 5.0
            if desired_type == "KEO_FOLLOW":
                if src_plat == "TG_ANCHOR":
                    sc += 320.0
                elif src_plat in DECOR_VIDEO_PLATFORMS:
                    sc += 240.0
            if video_cnt > 0:
                sc += 120.0 + min(3, video_cnt) * 15.0
            if desired_type == "AFFILIATE" and has_aff:
                sc += 60.0
            return sc

        res = self.worker.get("/api/briefs", params={"status": "BRIEFED", "content_type": desired_type, "limit": 30})
        items = [x for x in res.get("data", []) if int(x.get("in_stock", 1)) == 1]
        if items:
            items.sort(key=_score_brief, reverse=True)
            return items[0]
        res_any = self.worker.get("/api/briefs", params={"status": "BRIEFED", "limit": 30})
        items_any = [x for x in res_any.get("data", []) if int(x.get("in_stock", 1)) == 1]
        if items_any:
            items_any.sort(key=_score_brief, reverse=True)
            return items_any[0]
        return None

    def _produce_one_script_with_critic(self, page_state: Dict[str, Any], desired_type: str, is_experiment: bool) -> bool:
        brief = self._select_brief(desired_type)
        if not brief:
            print("[WARN] Het Brief o trang thai BRIEFED de viet kich ban.")
            self.worker.enqueue_ai5_task("SCAN_SHOPEE_PRODUCTS", "AI1", 2, {"target_count": 15, "reason": "No BRIEFED briefs available"}, dedupe=True)
            return False

        brief_id = brief["id"]
        src_plat = str(brief.get("source_platform") or "SHOPEE").upper()
        effective_type = "KEO_FOLLOW" if src_plat in DECOR_VIDEO_PLATFORMS else desired_type
        print(f"[AI 1] Bat dau lap de cuong ({effective_type}, nguon={src_plat}) tu Brief #{brief_id}: {brief['product_name']}")

        sys_ai1, temp_ai1, model_ai1 = self.build_system_prompt("ai1_content_director")
        sys_ai3, temp_ai3, model_ai3 = self.build_system_prompt("ai3_ops_growth", mode_key="critic_script")
        playbook_ai1 = self.get_active_playbook("AI1")
        playbook_ai3 = self.get_active_playbook("AI3")
        max_revisions = int(self.seed["operations_guardrails"]["max_veto_revisions_before_escalate"])

        critic_feedback = None
        last_script_data = None
        last_critic_data = None
        best_safe: Optional[Tuple[float, int, Dict[str, Any], Dict[str, Any]]] = None

        for rev in range(1, max_revisions + 1):
            ai1_payload: Dict[str, Any] = {
                "page_state": {
                    "page_name": page_state.get("page_name"),
                    "followers_count": page_state.get("followers_count"),
                    "growth_stage": page_state.get("growth_stage"),
                },
                "assignment": {
                    "required_content_type": effective_type,
                    "is_experiment": is_experiment,
                    "revision_round": rev,
                    "remix_v5_note": "AI 2 Pro Remix Director v5 sẽ xem video gốc + chọn thêm khoảnh khắc đắt giá từ Telegram Moment Bank rồi chốt lời thoại khớp 100% hình ảnh.",
                },
                "active_playbook_rules": playbook_ai1,
                "market_brief": {
                    "product_name": brief.get("product_name"),
                    "category": brief.get("category"),
                    "source_platform": src_plat,
                    "price_vnd": brief.get("price_vnd"),
                    "pain_points": safe_json_loads(brief.get("ai4_pain_points_json"), []),
                    "ai4_angle_brief": safe_json_loads(brief.get("ai4_angle_brief"), brief.get("ai4_angle_brief")),
                    "media_count": len(safe_json_loads(brief.get("raw_media_urls_json"), [])),
                },
                "critic_feedback_to_fix": critic_feedback,
            }
            if last_script_data is not None:
                ai1_payload["previous_draft_to_improve"] = last_script_data

            script_data = self.gemini.call_json(sys_ai1, ai1_payload, temperature=temp_ai1, preferred_model=model_ai1)
            last_script_data = script_data

            if str(script_data.get("decision", "")).upper() == "VETO_BRIEF":
                reason = script_data.get("veto_reason") or "AI 1 danh gia Brief khong du manh lam Hook"
                self.worker.patch(f"/api/briefs/{brief_id}", {"status": "REJECTED", "reject_reason": f"AI1 Veto: {reason}"})
                print(f"  -> [AI 1 VETO BRIEF] {reason}")
                return False

            caption_raw = str(script_data.get("caption_text") or "")
            caption_has_link = bool(URL_REGEX.search(caption_raw))
            if caption_has_link:
                script_data["caption_text"] = URL_REGEX.sub("", caption_raw).strip()

            long_scenes: List[str] = []
            for s_idx, sc in enumerate(script_data.get("scenes") or [], start=1):
                vo = str(sc.get("voiceover") or "").strip()
                wc = len([w for w in vo.split() if w])
                if wc > 11:
                    long_scenes.append(f"Cảnh {s_idx} đang dài {wc} từ (cần rút <= 10 từ): '{vo}'")

            ai3_payload = {
                "growth_stage": page_state.get("growth_stage"),
                "required_content_type": effective_type,
                "active_playbook_rules": playbook_ai3,
                "caption_contained_url_before_strip": caption_has_link,
                "code_word_count_warnings": long_scenes,
                "candidate_script": script_data,
            }
            critic_data = self.gemini.call_json(sys_ai3, ai3_payload, temperature=temp_ai3, preferred_model=model_ai3)
            last_critic_data = critic_data

            c_decision = str(critic_data.get("decision") or "REVISE").upper()
            c_score = float(critic_data.get("overall_score") or 0)
            if c_score < 8.5 and c_decision == "PASS":
                c_decision = "REVISE"
            safety_ok = bool(critic_data.get("safety_check_passed", False)) and not caption_has_link
            print(
                f"  -> [Vong {rev}/{max_revisions}] AI 3 cham: {c_decision} | "
                f"Diem: {c_score}/10 | An toan: {safety_ok} | Canh >11 tu: {len(long_scenes)}"
            )

            if safety_ok and c_decision != "VETO":
                if best_safe is None or c_score > best_safe[0]:
                    best_safe = (c_score, rev, script_data, critic_data)

            if c_decision == "PASS" and safety_ok and c_score >= 8.5:
                saved = self._save_script_and_enqueue_job(brief, script_data, critic_data, effective_type, rev, status="APPROVED")
                print(f"  -> [APPROVED] Da luu Script #{saved['script_id']} va tao Video Job #{saved['job_id']} (QUEUED • Pro Remix v5).")
                return True

            if c_decision == "VETO":
                reason = "; ".join(critic_data.get("drop_off_risks") or ["AI 3 phu quyet hoan toan"])
                self._save_script_only(brief, script_data, critic_data, effective_type, rev, status="REJECTED_BY_VETO", veto_reason=reason)
                self.worker.patch(f"/api/briefs/{brief_id}", {"status": "REJECTED", "reject_reason": f"AI3 Veto: {reason}"})
                print(f"  -> [AI 3 VETO] Da huy kich ban: {reason}")
                return False

            critic_feedback = {
                "drop_off_risks": critic_data.get("drop_off_risks", []),
                "required_fixes_for_ai1": critic_data.get("required_fixes_for_ai1", []),
                "exact_long_scenes_to_shorten": long_scenes,
            }

        if best_safe is not None and best_safe[0] >= 8.0:
            b_score, b_rev, b_script, b_critic = best_safe
            saved = self._save_script_and_enqueue_job(brief, b_script, b_critic, effective_type, b_rev, status="APPROVED")
            print(
                f"  -> [APPROVED • BEST DRAFT {b_score}/10 sau {max_revisions} vong] "
                f"Da luu Script #{saved['script_id']} va tao Video Job #{saved['job_id']} (QUEUED • Pro Remix v5)."
            )
            return True

        veto_note = f"Be tac sau {max_revisions} vong phan bien AI 1 <-> AI 3."
        if last_script_data:
            self._save_script_only(brief, last_script_data, last_critic_data or {}, effective_type, max_revisions, status="ESCALATED", veto_reason=veto_note)
        self.worker.notify(
            "URGENT",
            f"🆘 BẾ TẮC CHẤT LƯỢNG KỊCH BẢN (Brief #{brief_id})\n"
            f"• Sản phẩm: {brief['product_name']}\n"
            f"• AI 1 và AI 3 phản biện {max_revisions} vòng chưa đạt chuẩn.\n"
            f"• Lỗi cuối AI 3 chỉ ra: {', '.join((last_critic_data or {}).get('drop_off_risks', []))}"
        )
        return False

    def _save_script_only(
        self,
        brief: Dict[str, Any],
        script_data: Dict[str, Any],
        critic_data: Dict[str, Any],
        content_type: str,
        rev: int,
        status: str,
        veto_reason: Optional[str] = None,
    ) -> int:
        comp_ref = safe_json_loads(brief.get("competitor_ref_json"), {}) or {}
        enriched_script = dict(script_data)
        enriched_script["brief_context"] = {
            "brief_id": brief.get("id"),
            "product_name": brief.get("product_name"),
            "category": brief.get("category"),
            "source_platform": brief.get("source_platform"),
            "shopee_url": brief.get("shopee_url") or comp_ref.get("source_url") or "",
            "price_vnd": brief.get("price_vnd"),
            "content_type": content_type,
            "anchor_moment_id": comp_ref.get("anchor_moment_id"),
            "pain_points": safe_json_loads(brief.get("ai4_pain_points_json"), []),
            "ai4_angle_brief": safe_json_loads(brief.get("ai4_angle_brief"), brief.get("ai4_angle_brief")),
        }
        hashtags = script_data.get("hashtags") or []
        hashtags_str = " ".join(hashtags) if isinstance(hashtags, list) else str(hashtags)
        res = self.worker.post("/api/scripts", {
            "brief_id": brief["id"],
            "page_id": self.page_id,
            "content_type": content_type,
            "series_name": script_data.get("series_name"),
            "title_internal": script_data.get("title_internal") or brief["product_name"][:60],
            "hook_type": script_data.get("hook_type"),
            "is_experiment": bool(script_data.get("is_experiment")),
            "experiment_hypothesis": script_data.get("experiment_hypothesis"),
            "script_json": enriched_script,
            "caption_text": script_data.get("caption_text") or "",
            "hashtags_text": hashtags_str,
            "seeding_comments_json": script_data.get("seeding_comments") or [],
            "ai1_self_score_json": script_data.get("self_score") or {},
            "ai3_critic_json": critic_data,
            "revision_count": rev,
            "status": status,
            "veto_reason": veto_reason,
        })
        return int(res["id"])

    def _save_script_and_enqueue_job(
        self,
        brief: Dict[str, Any],
        script_data: Dict[str, Any],
        critic_data: Dict[str, Any],
        content_type: str,
        rev: int,
        status: str,
    ) -> Dict[str, int]:
        script_id = self._save_script_only(brief, script_data, critic_data, content_type, rev, status=status)
        self.worker.patch(f"/api/briefs/{brief['id']}", {"status": "SELECTED"})
        aff_url = brief.get("affiliate_url") if content_type == "AFFILIATE" else None
        job_res = self.worker.post("/api/video-jobs", {
            "script_id": script_id,
            "brief_id": brief["id"],
            "page_id": self.page_id,
            "tts_engine": CURRENT_ENGINE_TAG,
            "affiliate_url": aff_url,
            "status": "QUEUED",
        })
        return {"script_id": script_id, "job_id": int(job_res["id"])}

    def run_insights_sync(self) -> None:
        print("=== [AGA BRAIN] DONG BO META INSIGHTS ===")
        page_state = self.worker.get("/api/page-state", params={"page_id": self.page_id}).get("data") or {}
        page_state = self.sync_page_followers(page_state)
        stage_num = int(page_state.get("growth_stage", 1))
        stage_cfg = self.seed["growth_stages"][f"stage_{stage_num}"]
        guard = self.seed["operations_guardrails"]

        jobs = self.worker.get("/api/video-jobs", params={"status": "PUBLISHED", "page_id": self.page_id, "limit": 30}).get("data", [])
        now_utc = datetime.now(timezone.utc)
        zero_reach_streak = 0
        synced = 0

        for job in jobs:
            fb_video_id = job.get("fb_video_id")
            pub_dt = parse_sqlite_utc(job.get("published_at"))
            if not fb_video_id or not pub_dt:
                continue

            age_hours = (now_utc - pub_dt).total_seconds() / 3600.0
            if age_hours > 240:
                continue

            m = self.meta.get_video_metrics(fb_video_id)
            if not m["ok"]:
                continue

            window = "12H" if age_hours < 24 else ("48H" if age_hours < 120 else "7D")
            tier = "AVERAGE"
            if window == "12H" and m["views_total"] >= int(guard["viral_spike_alert_views_12h"]):
                tier = "VIRAL_SPIKE"
            elif window in ("48H", "7D") and m["views_total"] < 150 and m["non_follower_reach_pct"] < 5.0:
                tier = "SHADOWBAN_ALERT"
                zero_reach_streak += 1
            elif m["views_total"] >= 10000 or m["retention_3s_pct"] >= 60.0:
                tier = "TOP_WINNER"
            elif window in ("48H", "7D") and m["views_total"] < 500:
                tier = "UNDERPERFORM"

            self.worker.post("/api/performance", {
                "video_job_id": job["id"],
                "script_id": job.get("script_id"),
                "page_id": self.page_id,
                "fb_video_id": fb_video_id,
                "checkpoint_window": window,
                "views_total": m["views_total"],
                "views_3s": m["views_3s"],
                "retention_3s_pct": m["retention_3s_pct"],
                "avg_watch_time_sec": m["avg_watch_time_sec"],
                "completion_rate_pct": m["completion_rate_pct"],
                "non_follower_reach_pct": m["non_follower_reach_pct"],
                "likes_count": m["likes_count"],
                "comments_count": m["comments_count"],
                "shares_count": m["shares_count"],
                "new_follows": m["new_follows"],
                "performance_tier": tier,
            })
            synced += 1

            if (
                job.get("content_type") == "AFFILIATE"
                and job.get("affiliate_url")
                and int(job.get("affiliate_link_unlocked") or 0) == 0
                and stage_cfg.get("affiliate_unlock_policy") == "ASKED_OR_THRESHOLD"
            ):
                min_h = float(stage_cfg.get("min_hours_before_auto_comment") or 2)
                min_v = int(stage_cfg.get("min_views_before_auto_comment") or 1000)
                if age_hours >= min_h and m["views_total"] >= min_v:
                    self.worker.patch(f"/api/video-jobs/{job['id']}", {"affiliate_link_unlocked": 1})
                    print(f"[UNLOCK] Da mo khoa tha link an toan cho Video Job #{job['id']} ({m['views_total']} views).")

        if zero_reach_streak >= int(guard["shadowban_alert_consecutive_zero_reach"]):
            self.worker.post("/api/page-state", {
                "page_id": self.page_id,
                "consecutive_zero_reach": zero_reach_streak,
                "recommendable_status": "SHADOWBAN",
                "health_notes": f"{zero_reach_streak} video liên tiếp có reach người lạ dưới 5%",
            })
        elif synced > 0:
            self.worker.post("/api/page-state", {
                "page_id": self.page_id,
                "consecutive_zero_reach": zero_reach_streak,
            })

        print(f"=== [AGA BRAIN] DA DONG BO {synced} VIDEO INSIGHTS ===")

    def run_weekly_reflection(self) -> None:
        print("=== [AGA BRAIN] BAT DAU PHIEN HOP TU HOC TUAN ===")
        self.run_insights_sync()

        page_state = self.worker.get("/api/page-state", params={"page_id": self.page_id}).get("data") or {}
        perf_logs = self.worker.get("/api/performance", params={"page_id": self.page_id, "days": 7}).get("data", [])
        playbook_all = self.get_active_playbook("ALL")

        if not perf_logs:
            self.worker.notify(
                "WEEKLY",
                f"📅 TỔNG KẾT TUẦN — {page_state.get('page_name', 'Trang Trí Nhà Đẹp')}\n"
                "• Tuần này chưa có dữ liệu video đã đăng để rút kinh nghiệm.\n"
                "• Hệ thống giữ nguyên 100% Playbook hiện tại."
            )
            return

        latest_by_video: Dict[str, Dict[str, Any]] = {}
        for row in perf_logs:
            vid = row["fb_video_id"]
            if vid not in latest_by_video:
                latest_by_video[vid] = row
        weekly_videos = list(latest_by_video.values())

        sys_prompt, temp, model = self.build_system_prompt("ai3_ops_growth", mode_key="weekly_reflection")
        payload = {
            "page_state": {
                "page_name": page_state.get("page_name"),
                "followers_count": page_state.get("followers_count"),
                "growth_stage": page_state.get("growth_stage"),
                "recommendable_status": page_state.get("recommendable_status"),
            },
            "total_unique_videos_this_week": len(weekly_videos),
            "active_playbook_rules": playbook_all,
            "weekly_video_performance": weekly_videos,
        }

        report = self.gemini.call_json(sys_prompt, payload, temperature=temp, preferred_model=model)
        updates = report.get("playbook_updates") or []
        applied_info = "Chưa thay đổi luật (giữ nguyên để tích lũy thêm dữ liệu)."
        if len(weekly_videos) >= 4 and updates:
            apply_res = self.worker.post("/api/playbook/apply", {"updates": updates})
            applied_list = apply_res.get("applied", [])
            if applied_list:
                applied_info = ", ".join(f"{x['action']} {x['rule_code']}" for x in applied_list)
        elif updates:
            applied_info = f"Có {len(updates)} đề xuất nhưng chưa áp dụng vì tuần mới có {len(weekly_videos)} video (cần >= 4)."

        if report.get("shadowban_warning"):
            self.worker.enqueue_ai5_task(
                "CHECK_PAGE_HEALTH",
                "AI3",
                1,
                {"page_id": self.page_id, "reason": "Weekly reflection detected shadowban pattern"},
                dedupe=True,
            )

        summary_text = report.get("week_summary_telegram") or "Đã hoàn tất phân tích dữ liệu tuần."
        exp_next = report.get("next_week_20pct_experiment") or "Tiếp tục thử nghiệm góc Before-After mới."
        msg = (
            f"{summary_text}\n\n"
            f"🧠 Cập nhật Playbook: {applied_info}\n"
            f"🧪 Thử nghiệm 20% tuần tới: {exp_next}"
        )
        self.worker.notify("WEEKLY", msg)
        print("=== [AGA BRAIN] HOAN TAT HOP TU HOC TUAN ===")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Group Action - Brain & Self-Learning Engine (v5.1)")
    parser.add_argument("--mode", choices=["daily", "insights", "weekly"], required=True)
    args = parser.parse_args()

    worker_url = os.environ.get("AGA_WORKER_URL", "").strip()
    auth_secret = os.environ.get("AGA_AUTH_SECRET", "").strip()
    gemini_keys = os.environ.get("GEMINI_API_KEYS", "").strip()
    page_id = os.environ.get("META_PAGE_ID", "").strip()
    meta_token = os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip()

    missing = [k for k, v in [
        ("AGA_WORKER_URL", worker_url),
        ("AGA_AUTH_SECRET", auth_secret),
        ("GEMINI_API_KEYS", gemini_keys),
        ("META_PAGE_ID", page_id),
    ] if not v]
    if missing:
        print(f"[FATAL] Thieu bien moi truong bat buoc: {', '.join(missing)}")
        sys.exit(1)

    worker = WorkerClient(worker_url, auth_secret)
    gemini = GeminiRotator(gemini_keys)
    meta = MetaGraphClient(page_id, meta_token)
    brain = AGABrain(worker, gemini, meta, page_id)

    try:
        if args.mode == "daily":
            brain.run_daily()
        elif args.mode == "insights":
            brain.run_insights_sync()
        elif args.mode == "weekly":
            brain.run_weekly_reflection()
    except Exception as exc:
        err_msg = f"❌ Lỗi hệ thống ở aga_brain.py (--mode {args.mode}): {exc}"
        print(err_msg)
        worker.notify("URGENT", err_msg)
        sys.exit(1)
    finally:
        worker.session.close()


if __name__ == "__main__":
    main()
