#!/usr/bin/env python3
"""
AI GROUP ACTION - AI 3 AUTO REELS PUBLISHER (PHẦN 6)
Đẩy thẳng file MP4 từ out/job_<id>.mp4 lên Facebook Reels qua Meta Graph API v21.0
Không tốn phí lưu trữ trung gian (S3/R2).
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT_DIR / "config"
GRAPH_API_VERSION = "v21.0"
VN_TZ = timezone(timedelta(hours=7))
URL_REGEX = re.compile(r"https?://\S+|www\.\S+|shopee\.vn/\S+|shp\.ee/\S+", re.IGNORECASE)


# ============================================================================
# TIỆN ÍCH CẤU HÌNH, THỜI GIAN & LÀM SẠCH CAPTION
# ============================================================================

def load_json_file(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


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


def utc_now_sqlite() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def sanitize_reels_description(caption: str, hashtags: str) -> str:
    """Hàng rào cứng PB_SAFE_01: Tuyệt đối không để sót bất kỳ link nào trong Caption Reels."""
    clean_cap = URL_REGEX.sub("", str(caption or "")).strip()
    clean_tags = URL_REGEX.sub("", str(hashtags or "")).strip()

    # Loại bỏ các cụm từ kêu gọi click link dễ bị Meta hạ đề xuất
    banned_phrases = [
        r"link\s*(ở|o)\s*(bio|comment|bình\s*luận|dưới)",
        r"bấm\s*vào\s*link",
        r"mua\s*tại\s*link",
    ]
    for pattern in banned_phrases:
        clean_cap = re.sub(pattern, "", clean_cap, flags=re.IGNORECASE).strip()

    parts = [p for p in (clean_cap, clean_tags) if p]
    return "\n\n".join(parts)[:2000]


# ============================================================================
# KẾT NỐI WORKER API (CLOUDFLARE D1 & TELEGRAM)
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
        self, task_type: str, requested_by: str, priority: int, payload: dict, dedupe: bool = False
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


# ============================================================================
# META GRAPH API REELS UPLOADER (3 BƯỚC: START -> RUPLOAD -> FINISH)
# ============================================================================

class MetaReelsPublisher:
    def __init__(self, page_id: str, page_access_token: str):
        self.page_id = page_id
        self.token = page_access_token
        self.base_url = f"https://graph.facebook.com/{GRAPH_API_VERSION}"

    def publish_reel(
        self,
        video_path: Path,
        description: str,
        schedule_unix_ts: Optional[int] = None,
    ) -> Tuple[str, str]:
        if not video_path.exists():
            raise FileNotFoundError(f"Không tìm thấy file video: {video_path}")
        file_size = video_path.stat().st_size
        if file_size < 10_000:
            raise RuntimeError(f"File video quá nhỏ hoặc hỏng ({file_size} bytes).")

        # Bước 1: Khởi tạo phiên upload Reels
        print(f"  [META 1/3] Khởi tạo phiên upload Reels ({file_size / (1024 * 1024):.2f} MB)...")
        start_resp = requests.post(
            f"{self.base_url}/{self.page_id}/video_reels",
            data={
                "upload_phase": "start",
                "access_token": self.token,
            },
            timeout=30,
        )
        start_data = start_resp.json()
        if not start_resp.ok or "error" in start_data or not start_data.get("video_id"):
            err = start_data.get("error", {}).get("message") or start_resp.text[:300]
            raise RuntimeError(f"Meta Start Phase thất bại: {err}")

        video_id = str(start_data["video_id"])
        upload_url = str(
            start_data.get("upload_url")
            or f"https://rupload.facebook.com/video-upload/{GRAPH_API_VERSION}/{video_id}"
        )
        print(f"  [META 1/3] Đã cấp video_id = {video_id}")

        # Bước 2: Đẩy thẳng dữ liệu nhị phân MP4 lên rupload.facebook.com
        print("  [META 2/3] Đang tải file MP4 lên máy chủ Meta...")
        with video_path.open("rb") as f:
            raw_bytes = f.read()

        up_resp = requests.post(
            upload_url,
            headers={
                "Authorization": f"OAuth {self.token}",
                "offset": "0",
                "file_size": str(file_size),
                "Content-Type": "application/octet-stream",
            },
            data=raw_bytes,
            timeout=300,
        )
        up_data = up_resp.json() if up_resp.text.strip().startswith("{") else {}
        if not up_resp.ok or up_data.get("success") is False or "error" in up_data:
            err = up_data.get("error", {}).get("message") or up_resp.text[:300]
            raise RuntimeError(f"Meta Upload Binary thất bại: {err}")
        print("  [META 2/3] Tải file nhị phân thành công.")

        # Bước 3: Chốt xuất bản (PUBLISHED hoặc SCHEDULED)
        finish_payload: Dict[str, Any] = {
            "upload_phase": "finish",
            "video_id": video_id,
            "description": description,
            "access_token": self.token,
        }
        if schedule_unix_ts:
            finish_payload["video_state"] = "SCHEDULED"
            finish_payload["scheduled_publish_time"] = str(schedule_unix_ts)
            print(f"  [META 3/3] Hẹn giờ xuất bản (unix={schedule_unix_ts})...")
        else:
            finish_payload["video_state"] = "PUBLISHED"
            print("  [META 3/3] Đang chốt xuất bản công khai Reels...")

        fin_resp = requests.post(
            f"{self.base_url}/{self.page_id}/video_reels",
            data=finish_payload,
            timeout=60,
        )
        fin_data = fin_resp.json()
        if not fin_resp.ok or "error" in fin_data or fin_data.get("success") is False:
            err = fin_data.get("error", {}).get("message") or fin_resp.text[:300]
            raise RuntimeError(f"Meta Finish Phase thất bại: {err}")

        # Chờ nhanh 6-15 giây kiểm tra trạng thái mã hóa & lấy permalink
        permalink = f"https://www.facebook.com/reel/{video_id}"
        for _ in range(3):
            time.sleep(5)
            try:
                chk = requests.get(
                    f"{self.base_url}/{video_id}",
                    params={"fields": "status,permalink_url", "access_token": self.token},
                    timeout=20,
                ).json()
                if chk.get("permalink_url"):
                    p = str(chk["permalink_url"])
                    permalink = p if p.startswith("http") else f"https://www.facebook.com{p}"
                v_status = (chk.get("status") or {}).get("video_status")
                if v_status == "error":
                    raise RuntimeError(f"Meta báo lỗi xử lý video sau upload: {chk.get('status')}")
                if v_status in ("ready", "processing"):
                    break
            except RuntimeError:
                raise
            except Exception:
                break

        return video_id, permalink


# ============================================================================
# ĐIỀU PHỐI XUẤT BẢN & KIỂM SOÁT TẦN SUẤT AN TOÀN
# ============================================================================

class AGAPublisher:
    def __init__(
        self,
        worker: WorkerClient,
        meta: MetaReelsPublisher,
        page_id: str,
        output_dir: Path,
    ):
        self.worker = worker
        self.meta = meta
        self.page_id = page_id
        self.output_dir = output_dir
        self.seed = load_json_file(CONFIG_DIR / "aga_playbook_seed.json")

    def _check_posting_guardrails(self, page_state: Dict[str, Any], force: bool) -> Tuple[bool, str]:
        if force:
            return True, "Force mode enabled"

        if int(page_state.get("autopilot_enabled", 1)) == 0:
            return False, "Autopilot đang tạm dừng (/pause)."

        if page_state.get("recommendable_status") == "RED":
            return False, "Page đang ở trạng thái RED — khóa đăng bài để bảo vệ trang."

        stage_num = int(page_state.get("growth_stage", 1))
        stage_cfg = self.seed["growth_stages"][f"stage_{stage_num}"]
        daily_limit = int(page_state.get("daily_post_limit") or stage_cfg["posts_per_day"])

        published_jobs = self.worker.get(
            "/api/video-jobs", params={"status": "PUBLISHED", "page_id": self.page_id, "limit": 50}
        ).get("data", [])

        now_utc = datetime.now(timezone.utc)
        today_vn = now_utc.astimezone(VN_TZ).date()
        posts_today = 0
        latest_pub_dt: Optional[datetime] = None

        for j in published_jobs:
            dt = parse_sqlite_utc(j.get("published_at"))
            if not dt:
                continue
            if dt.astimezone(VN_TZ).date() == today_vn:
                posts_today += 1
            if latest_pub_dt is None or dt > latest_pub_dt:
                latest_pub_dt = dt

        if posts_today >= daily_limit:
            return False, f"Đã đạt hạn mức {posts_today}/{daily_limit} Reels trong ngày hôm nay (giờ VN)."

        if latest_pub_dt is not None:
            hours_since = (now_utc - latest_pub_dt).total_seconds() / 3600.0
            if hours_since < 5.5:
                return False, f"Bài gần nhất mới đăng cách đây {hours_since:.1f} giờ (luật PB_POST_01 yêu cầu giãn cách ~6 giờ)."

        return True, f"Đạt chuẩn xuất bản ({posts_today}/{daily_limit} bài hôm nay)."

    def _discover_ready_sidecars(self, target_job_id: Optional[int] = None) -> List[Dict[str, Any]]:
        if not self.output_dir.exists():
            return []
        found: List[Dict[str, Any]] = []
        for jf in sorted(self.output_dir.glob("job_*.json")):
            try:
                data = load_json_file(jf)
                jid = int(data["job_id"])
                if target_job_id is not None and jid != target_job_id:
                    continue
                if data.get("visual_qa_status") == "FAILED":
                    print(f"[SKIP] Job #{jid} bị giữ lại bởi Visual QA.")
                    continue
                vpath = Path(data.get("video_path") or (self.output_dir / f"job_{jid}.mp4"))
                if not vpath.exists():
                    continue
                data["_json_path"] = jf
                data["_video_path"] = vpath
                found.append(data)
            except Exception as exc:
                print(f"[WARN] Không đọc được sidecar {jf.name}: {exc}")
        return found

    def run(
        self,
        job_id: Optional[int] = None,
        max_publish: int = 1,
        schedule_minutes: int = 0,
        dry_run: bool = False,
        force: bool = False,
        keep_files: bool = False,
    ) -> None:
        print("=== [AI 3 PUBLISHER] BẮT ĐẦU CHU TRÌNH XUẤT BẢN REELS ===")
        page_state = self.worker.get("/api/page-state", params={"page_id": self.page_id}).get("data") or {}
        if not page_state:
            raise RuntimeError(f"Không tìm thấy page_id={self.page_id} trong aga_page_state.")

        can_post, reason = self._check_posting_guardrails(page_state, force=force or dry_run)
        if not can_post:
            print(f"[HOLD] {reason}")
            return
        print(f"[GUARD] {reason}")

        candidates = self._discover_ready_sidecars(target_job_id=job_id)
        if not candidates:
            print("[AI 3 PUBLISHER] Không có file MP4 thành phẩm nào trong thư mục out/ cần đăng.")
            return

        schedule_unix_ts = None
        if schedule_minutes >= 15:
            schedule_unix_ts = int((datetime.now(timezone.utc) + timedelta(minutes=schedule_minutes)).timestamp())

        published_count = 0
        for item in candidates[:max_publish]:
            jid = int(item["job_id"])
            brief_id = item.get("brief_id")
            vpath: Path = item["_video_path"]
            jpath: Path = item["_json_path"]
            title = item.get("title_internal") or f"Reels #{jid}"
            content_type = item.get("content_type") or "KEO_FOLLOW"

            description = sanitize_reels_description(
                item.get("caption_text", ""),
                item.get("hashtags_text", ""),
            )
            print(f"\n[PUBLISH] Job #{jid} | {content_type} | {title}")
            print(f"  -> Description sạch ({len(description)} ký tự): {description[:120]!r}")

            if dry_run:
                print(f"  -> [DRY-RUN] Bỏ qua gọi Meta API cho {vpath.name}.")
                tg_tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
                tg_cid = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
                if tg_tok and tg_cid and vpath.exists():
                    try:
                        tg_api = "https" "://api.telegram.org"
                        cap = f"🎬 [DRY-RUN PREVIEW] Job #{jid} | {content_type}\n{title}\n\n{description[:600]}"
                        with vpath.open("rb") as vf:
                            rv = requests.post(
                                f"{tg_api}/bot{tg_tok}/sendVideo",
                                data={"chat_id": tg_cid, "caption": cap[:1000], "supports_streaming": "true"},
                                files={"video": (vpath.name, vf, "video/mp4")},
                                timeout=120,
                            )
                        print(f"  -> [DRY-RUN] Đã gửi video preview về Telegram (ok={rv.ok}).")
                    except Exception as exc:
                        print(f"  -> [WARN] Không gửi được video dry-run qua Telegram: {exc}")
                continue

            try:
                self.worker.patch(f"/api/video-jobs/{jid}", {"status": "PUBLISHING"})
                fb_video_id, fb_permalink = self.meta.publish_reel(
                    video_path=vpath,
                    description=description,
                    schedule_unix_ts=schedule_unix_ts,
                )

                pub_ts = utc_now_sqlite()
                self.worker.patch(
                    f"/api/video-jobs/{jid}",
                    {
                        "fb_video_id": fb_video_id,
                        "fb_permalink": fb_permalink,
                        "scheduled_at": datetime.fromtimestamp(schedule_unix_ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                        if schedule_unix_ts
                        else None,
                        "published_at": pub_ts,
                        "status": "PUBLISHED",
                        "error_message": None,
                    },
                )
                if brief_id:
                    self.worker.patch(f"/api/briefs/{brief_id}", {"status": "USED"})

                # Đặt phiếu Seeding nhẹ cho AI 5 (nếu có kịch bản comment mồi)
                seeding = item.get("seeding_comments") or []
                if seeding:
                    self.worker.enqueue_ai5_task(
                        "SEEDING_COMMENT",
                        "AI3",
                        7,
                        {
                            "page_id": self.page_id,
                            "video_job_id": jid,
                            "fb_video_id": fb_video_id,
                            "fb_permalink": fb_permalink,
                            "comments": seeding[:2],
                        },
                        dedupe=False,
                    )

                # Dọn file tạm sau khi đăng thành công
                if not keep_files:
                    vpath.unlink(missing_ok=True)
                    jpath.unlink(missing_ok=True)

                published_count += 1
                print(f"  -> [SUCCESS] Đã đăng Reels thành công! Video ID: {fb_video_id} | {fb_permalink}")

            except Exception as exc:
                err_text = str(exc)[:600]
                print(f"  -> [ERROR] Lỗi đăng Reels Job #{jid}: {err_text}")
                self.worker.patch(
                    f"/api/video-jobs/{jid}",
                    {"status": "FAILED", "error_message": f"Publish error: {err_text}"},
                )
                self.worker.notify(
                    "URGENT",
                    f"❌ LỖI ĐĂNG REELS JOB #{jid} ({title})\n• Chi tiết: {err_text}\n• Kiểm tra lại META_PAGE_ACCESS_TOKEN hoặc quyền pages_manage_posts.",
                )

        print(f"\n=== [AI 3 PUBLISHER] HOÀN TẤT: ĐÃ ĐĂNG {published_count}/{len(candidates[:max_publish])} REELS ===")


# ============================================================================
# ĐIỂM KHỞI CHẠY CHÍNH
# ============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(description="AI Group Action - AI 3 Reels Publisher")
    parser.add_argument("--job-id", type=int, default=None, help="Chỉ đăng duy nhất 1 job ID cụ thể")
    parser.add_argument("--max-publish", type=int, default=1, help="Số Reels tối đa đăng trong 1 phiên")
    parser.add_argument("--output-dir", default="out", help="Thư mục chứa file MP4 & JSON từ Phần 5")
    parser.add_argument(
        "--schedule-minutes",
        type=int,
        default=0,
        help="Nếu >= 15 sẽ hẹn giờ đăng sau N phút thay vì đăng ngay",
    )
    parser.add_argument("--dry-run", action="store_true", help="Kiểm tra guardrails, không đăng lên Facebook")
    parser.add_argument("--force", action="store_true", help="Bỏ qua kiểm tra giãn cách 6 giờ khi chạy test")
    parser.add_argument("--keep-files", action="store_true", help="Không xóa file MP4 trong out/ sau khi đăng")
    args = parser.parse_args()

    worker_url = os.environ.get("AGA_WORKER_URL", "").strip()
    auth_secret = os.environ.get("AGA_AUTH_SECRET", "").strip()
    page_id = os.environ.get("META_PAGE_ID", "").strip()
    meta_token = os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip()

    missing = [
        k
        for k, v in [
            ("AGA_WORKER_URL", worker_url),
            ("AGA_AUTH_SECRET", auth_secret),
            ("META_PAGE_ID", page_id),
            ("META_PAGE_ACCESS_TOKEN", meta_token),
        ]
        if not v
    ]
    if missing:
        print(f"[FATAL] Thiếu biến môi trường bắt buộc: {', '.join(missing)}")
        sys.exit(1)

    worker = WorkerClient(worker_url, auth_secret)
    meta = MetaReelsPublisher(page_id, meta_token)
    publisher = AGAPublisher(worker, meta, page_id, Path(args.output_dir))
    publisher.run(
        job_id=args.job_id,
        max_publish=args.max_publish,
        schedule_minutes=args.schedule_minutes,
        dry_run=args.dry_run,
        force=args.force,
        keep_files=args.keep_files,
    )


if __name__ == "__main__":
    main()
