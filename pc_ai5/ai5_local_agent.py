#!/usr/bin/env python3
"""
AI GROUP ACTION - AI 5 LOCAL EYE & HAND AGENT (PHẦN 7)
Chạy trên Windows PC (IP dân cư thật) với hồ sơ trình duyệt Playwright cô lập.
Chế độ chạy:
  python ai5_local_agent.py --setup-login   : Mở trình duyệt để đăng nhập lần đầu Shopee/Affiliate/Facebook
  python ai5_local_agent.py --once          : Xử lý hết phiếu chờ + tự nạp kho đệm đủ 15 sản phẩm rồi thoát
  python ai5_local_agent.py --check-health  : Chỉ soi nhanh Trạng thái & Đề xuất trang ngay lập tức
  python ai5_local_agent.py --loop          : Chạy trực canh nền (kiểm tra phiếu mỗi 20 phút)
"""

import argparse
import base64
import json
import os
import random
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

import requests
from dotenv import load_dotenv
from playwright.sync_api import BrowserContext, Page, sync_playwright

# Khắc phục lỗi font tiếng Việt / emoji trên CMD Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / "ai5_browser_profile"
SHOTS_DIR = BASE_DIR / "screenshots"
SHOTS_DIR.mkdir(parents=True, exist_ok=True)

GEMINI_MODELS = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-flash-lite"]

# Danh sách từ khóa chủ lực ngách Bàn ghế, Đồ Decor & Cây cảnh trang trí
DEFAULT_NICHE_QUERIES = [
    ("bàn làm việc gỗ tối giản", "BAN_GHE"),
    ("ghế làm việc decor phòng ngủ", "BAN_GHE"),
    ("kệ gỗ decor bàn làm việc", "DECOR"),
    ("đèn bàn gỗ trang trí phòng ngủ", "DECOR"),
    ("gương toàn thân khung gỗ decor", "DECOR"),
    ("cây cảnh trong nhà dễ chăm", "CAY_CANH"),
    ("chậu cây gốm tối giản để bàn", "CAY_CANH"),
    ("thảm trải sàn phòng ngủ tối giản", "PHOI_KHONG_GIAN"),
]

# Hàng rào Đèn Đỏ tuyệt đối (PB_SAFE_03)
RED_LIGHT_URL_PATTERNS = [
    "delete_page",
    "settings/roles",
    "page_roles",
    "support/appeal",
    "adsmanager",
    "billing_hub",
    "payout",
    "security/password",
    "account/payment",
]

BLOCKER_SIGNATURES = {
    "SHOPEE_LOGIN": ["/buyer/login", "verify/captcha", "verify/traffic", "xác minh để tiếp tục"],
    "FB_CHECKPOINT": ["/checkpoint/", "/two_step_verification", "/login/", "tài khoản của bạn đã bị khóa"],
}


# ============================================================================
# TIỆN ÍCH CHUNG
# ============================================================================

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


def human_sleep(min_s: float = 1.5, max_s: float = 3.5) -> None:
    time.sleep(random.uniform(min_s, max_s))


def parse_vn_number(text: str) -> int:
    """Chuyển đổi chuỗi kiểu '1,2k', '450k', '299.000₫' sang số nguyên."""
    if not text:
        return 0
    s = str(text).lower().strip().replace("₫", "").replace("đ", "").replace(" ", "")
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(k|tr|m)?", s)
    if not m:
        return 0
    num_str, unit = m.group(1), m.group(2)
    if unit == "k":
        return int(float(num_str.replace(",", ".")) * 1000)
    if unit in ("tr", "m"):
        return int(float(num_str.replace(",", ".")) * 1_000_000)
    digits = re.sub(r"[^\d]", "", num_str)
    return int(digits) if digits else 0


def extract_shopee_item_id(url: str) -> Optional[str]:
    if not url:
        return None
    m1 = re.search(r"-i\.(\d+)\.(\d+)", url)
    if m1:
        return f"{m1.group(1)}_{m1.group(2)}"
    m2 = re.search(r"/product/(\d+)/(\d+)", url)
    if m2:
        return f"{m2.group(1)}_{m2.group(2)}"
    return None


def utc_now_sqlite() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ============================================================================
# KẾT NỐI CLOUDFLARE WORKER & TELEGRAM GỬI ẢNH CHỤP MÀN HÌNH
# ============================================================================

class WorkerClient:
    def __init__(self, base_url: str, auth_secret: str, tg_token: str = "", tg_chat_id: str = ""):
        self.base_url = base_url.rstrip("/")
        self.tg_token = tg_token
        self.tg_chat_id = tg_chat_id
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
            print(f"[WARN] Không gửi được Telegram text: {exc}")

    def send_screenshot_telegram(self, img_path: Path, caption: str) -> None:
        if not self.tg_token or not self.tg_chat_id or not img_path.exists():
            self.notify("URGENT", caption)
            return
        try:
            with img_path.open("rb") as f:
                resp = requests.post(
                    f"https://api.telegram.org/bot{self.tg_token}/sendPhoto",
                    data={"chat_id": self.tg_chat_id, "caption": caption[:1000]},
                    files={"photo": f},
                    timeout=30,
                )
            if not resp.ok:
                self.notify("URGENT", caption)
        except Exception as exc:
            print(f"[WARN] Lỗi gửi ảnh Telegram: {exc}")
            self.notify("URGENT", caption)


# ============================================================================
# GEMINI VISION (MẮT NHÌN ĐỌC MÀN HÌNH CHO AI 5)
# ============================================================================

class GeminiVisionClient:
    FALLBACK_MODELS = [
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-3-flash-preview",
    ]

    def __init__(self, api_keys_csv: str):
        self.keys = [k.strip() for k in api_keys_csv.split(",") if k.strip()]
        self.cursor = random.randint(0, max(0, len(self.keys) - 1)) if self.keys else 0
        self._model_cache: Dict[str, List[str]] = {}

    def _discover_models(self, api_key: str) -> List[str]:
        if api_key in self._model_cache:
            return self._model_cache[api_key]
        import urllib.parse
        base = "https" "://generativelanguage.googleapis.com/v1beta/models"
        try:
            r = requests.get(f"{base}?key={urllib.parse.quote(api_key, safe='')}&pageSize=100", timeout=12)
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

    def analyze_image_json(self, img_path: Path, prompt: str, extra_text: str = "") -> Dict[str, Any]:
        import urllib.parse
        if not self.keys or not img_path.exists():
            return {}
        base = "https" "://generativelanguage.googleapis.com/v1beta/models"
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        parts: List[Dict[str, Any]] = [{"text": prompt}]
        if extra_text:
            parts.append({"text": f"Dữ liệu chữ phụ trợ trên trang:\n{extra_text[:4000]}"})
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64}})

        for offset in range(len(self.keys)):
            idx = (self.cursor + offset) % len(self.keys)
            api_key = self.keys[idx]
            for model in self._discover_models(api_key):
                endpoint = f"{base}/{model}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
                body = {
                    "contents": [{"role": "user", "parts": parts}],
                    "generationConfig": {"temperature": 0.15, "responseMimeType": "application/json"},
                }
                try:
                    resp = requests.post(endpoint, json=body, timeout=60)
                    if resp.status_code in (401, 403):
                        break
                    if resp.status_code in (404, 429) or not resp.ok:
                        continue
                    text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = safe_json_loads(text)
                    if isinstance(parsed, dict):
                        self.cursor = (idx + 1) % len(self.keys)
                        return parsed
                except Exception:
                    continue
        return {}

# ============================================================================
# HÀM BẢO VỆ AN TOÀN ĐÈN ĐỎ & PHÁT HIỆN CAPTCHA / CHECKPOINT
# ============================================================================

def is_red_light_url(url: str) -> bool:
    low = (url or "").lower()
    return any(p in low for p in RED_LIGHT_URL_PATTERNS)


def detect_blocker(page: Page) -> Optional[str]:
    url = (page.url or "").lower()
    try:
        body_text = (page.inner_text("body") or "")[:2500].lower()
    except Exception:
        body_text = ""

    for sig_type, markers in BLOCKER_SIGNATURES.items():
        for mk in markers:
            if mk in url or mk in body_text:
                return f"{sig_type} ({mk})"
    return None


def capture_jpeg(page: Page, name_prefix: str) -> Path:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = SHOTS_DIR / f"{name_prefix}_{ts}.jpg"
    try:
        page.screenshot(path=str(out), type="jpeg", quality=75, full_page=False)
    except Exception as exc:
        print(f"[WARN] Không chụp được màn hình {name_prefix}: {exc}")
    return out


# ============================================================================
# AI 5 BROWSER AGENT (MẮT NHÌN & TAY THAO TÁC)
# ============================================================================

class AI5LocalAgent:
    def __init__(
        self,
        worker: WorkerClient,
        vision: GeminiVisionClient,
        page_id: str,
        headless: bool = False,
        allow_seeding: bool = False,
    ):
        self.worker = worker
        self.vision = vision
        self.page_id = page_id
        self.headless = headless
        self.allow_seeding = allow_seeding

    def _launch_context(self, p) -> BrowserContext:
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        return p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=self.headless,
            locale="vi-VN",
            timezone_id="Asia/Ho_Chi_Minh",
            viewport={"width": 1366, "height": 840},
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
            ],
        )

    def _safe_goto(self, page: Page, url: str, timeout: int = 45000) -> None:
        if is_red_light_url(url):
            raise PermissionError(f"CHẶN HÀNH ĐỘNG ĐÈN ĐỎ (PB_SAFE_03): {url}")
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)
        human_sleep(2.0, 3.8)

    # ------------------------------------------------------------------------
    # CHẾ ĐỘ ĐĂNG NHẬP LẦN ĐẦU (LƯU HỒ SƠ CÔ LẬP)
    # ------------------------------------------------------------------------

    def run_login_setup(self) -> None:
        print("=== [AI 5] MỞ TRÌNH DUYỆT CÔ LẬP ĐỂ ĐĂNG NHẬP LẦN ĐẦU ===")
        print(f"Thư mục lưu hồ sơ: {PROFILE_DIR}")
        print("Hãy đăng nhập vào cả 3 tab: (1) Shopee, (2) Shopee Affiliate, (3) Facebook quản trị Page.")
        print("Đăng nhập xong, quay lại cửa sổ đen này nhấn ENTER để lưu phiên và đóng trình duyệt.")
        with sync_playwright() as p:
            ctx = self._launch_context(p)
            page1 = ctx.pages[0] if ctx.pages else ctx.new_page()
            page1.goto("https://shopee.vn/buyer/login", wait_until="domcontentloaded")
            page2 = ctx.new_page()
            page2.goto("https://affiliate.shopee.vn/", wait_until="domcontentloaded")
            page3 = ctx.new_page()
            page3.goto("https://www.facebook.com/", wait_until="domcontentloaded")
            input("\n>>> Sau khi đăng nhập xong cả 3 trang, nhấn phím ENTER tại đây để lưu và thoát...")
            ctx.close()
        print("[OK] Đã lưu phiên đăng nhập an toàn trong ai5_browser_profile!")

    # ------------------------------------------------------------------------
    # TÁC VỤ 1: SOI SỨC KHỎE & ĐỀ XUẤT FANPAGE (META API KHÔNG CÓ)
    # ------------------------------------------------------------------------

    def task_check_page_health(self, ctx: BrowserContext, payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
        target_page_id = str(payload.get("page_id") or self.page_id)
        page = ctx.new_page()
        try:
            urls_to_try = [
                f"https://www.facebook.com/profile_status/?id={target_page_id}",
                "https://www.facebook.com/professional_dashboard/page_recommendation/",
            ]
            shot_path = None
            page_text = ""

            for u in urls_to_try:
                self._safe_goto(page, u)
                blocker = detect_blocker(page)
                if blocker:
                    shot = capture_jpeg(page, "fb_blocker")
                    note = f"Facebook yêu cầu đăng nhập/xác minh ({blocker}) khi soi Trạng thái trang."
                    self.worker.send_screenshot_telegram(shot, f"🆘 [AI 5] {note}\nMở start_ai5.bat chọn mục [2] để đăng nhập lại.")
                    return "NEEDS_HUMAN", {"blocker": blocker, "url": page.url}, note

                human_sleep(2.5, 4.0)
                page_text = (page.inner_text("body") or "")[:3500]
                shot_path = capture_jpeg(page, "fb_page_health")
                if any(k in page_text.lower() for k in ("đề xuất", "recommend", "trạng thái trang", "page status", "vi phạm")):
                    break

            prompt = (
                "Bạn là chuyên gia kiểm tra sức khỏe Fanpage Facebook. Hãy nhìn ảnh chụp màn hình Trạng thái trang / Đề xuất trang này "
                "và phân loại chính xác recommendable_status:\n"
                "- GREEN: Trang có thể đề xuất, không có vi phạm hoặc tích xanh bình thường.\n"
                "- YELLOW: Có cảnh báo nhẹ, bài viết bị gắn cờ, hạn chế một phần tính năng.\n"
                "- RED: Đề xuất trang bị tắt / không thể đề xuất / vi phạm nghiêm trọng / gậy nội dung không nguyên bản.\n"
                "- UNKNOWN: Màn hình chưa mở đúng trang Trạng thái trang hoặc bị lỗi tải.\n"
                'Trả về JSON thuần: {"recommendable_status":"GREEN|YELLOW|RED|UNKNOWN","health_notes":"tóm tắt 1-2 câu tiếng Việt cụ thể"}'
            )
            ai_view = self.vision.analyze_image_json(shot_path, prompt, extra_text=page_text) if shot_path else {}
            status_val = str(ai_view.get("recommendable_status") or "UNKNOWN").upper()
            if status_val not in ("GREEN", "YELLOW", "RED", "UNKNOWN"):
                status_val = "UNKNOWN"
            notes = str(ai_view.get("health_notes") or "Đã chụp kiểm tra màn hình Facebook.")

            # Cập nhật thẳng trạng thái sức khỏe Page lên Cloudflare D1
            self.worker.post(
                "/api/page-state",
                {
                    "page_id": target_page_id,
                    "recommendable_status": status_val,
                    "health_notes": notes,
                    "last_health_check_at": utc_now_sqlite(),
                },
            )
            if status_val in ("YELLOW", "RED") and shot_path:
                self.worker.send_screenshot_telegram(
                    shot_path,
                    f"🚨 [AI 5 SOI PAGE] Trạng thái: {status_val}\n• Ghi chú: {notes}",
                )
            print(f"  [AI 5 HEALTH] Kết quả soi Page {target_page_id}: {status_val} — {notes}")
            return "DONE", {"recommendable_status": status_val, "health_notes": notes}, notes
        finally:
            page.close()

    # ------------------------------------------------------------------------
    # TÁC VỤ 2: QUÉT SẢN PHẨM SHOPEE + BÓC REVIEW 1-3 SAO + ĐỔI LINK AFFILIATE
    # ------------------------------------------------------------------------

    def _convert_affiliate_link(self, ctx: BrowserContext, shopee_url: str) -> str:
        """Chuyển đổi link sản phẩm Shopee sang link Affiliate bằng cổng affiliate.shopee.vn."""
        if not shopee_url:
            return ""
        page = ctx.new_page()
        try:
            self._safe_goto(page, "https://affiliate.shopee.vn/offer/custom_link")
            if detect_blocker(page) or "login" in page.url.lower():
                print("  [WARN] Chưa đăng nhập Shopee Affiliate -> tạm giữ link Shopee gốc.")
                return shopee_url

            human_sleep(1.5, 2.5)
            textarea = page.locator("textarea").first
            if textarea.count() == 0:
                return shopee_url

            textarea.fill(shopee_url)
            human_sleep(0.8, 1.5)
            btn = page.locator("button:has-text('Lấy link'), button:has-text('Get Link'), button[type='submit']").first
            if btn.count() > 0:
                btn.click()
                human_sleep(2.5, 4.0)

            # Tìm link rút gọn trả về (s.shopee.vn hoặc shp.ee)
            body_html = page.content()
            m = re.search(r"https://(?:s\.shopee\.vn|shp\.ee|shope\.ee)/[A-Za-z0-9_-]+", body_html)
            if m:
                aff = m.group(0)
                print(f"  [AFF] Đổi link thành công: {aff}")
                return aff
            return shopee_url
        except Exception as exc:
            print(f"  [WARN] Lỗi đổi link Affiliate ({exc}), dùng tạm link gốc.")
            return shopee_url
        finally:
            page.close()

    def _inspect_shopee_product(self, ctx: BrowserContext, product_url: str, category: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Mở trang sản phẩm Shopee, kiểm tra tồn kho, lấy ảnh/video sạch và review 1-3 sao."""
        page = ctx.new_page()
        try:
            self._safe_goto(page, product_url)
            blocker = detect_blocker(page)
            if blocker:
                shot = capture_jpeg(page, "shopee_blocker")
                self.worker.send_screenshot_telegram(
                    shot,
                    f"🆘 [AI 5] Shopee yêu cầu xác minh/đăng nhập ({blocker}).\nHãy mở start_ai5.bat -> mục [2] để giải Captcha/đăng nhập lại.",
                )
                return None, f"BLOCKER:{blocker}"

            human_sleep(2.2, 3.8)
            # Cuộn nhẹ để Shopee tải đầy đủ ảnh, mô tả và khu vực đánh giá
            for pos in (600, 1400, 2200):
                page.evaluate(f"window.scrollTo(0, {pos})")
                human_sleep(0.9, 1.6)

            dom_data = page.evaluate(
                """() => {
                    const title = document.querySelector('h1')?.innerText?.trim() || document.title || '';
                    const bodyText = (document.body.innerText || '').slice(0, 6000);
                    const imgs = Array.from(document.querySelectorAll('img'))
                        .map(i => i.src || i.getAttribute('data-src') || '')
                        .filter(s => s.startsWith('http') && (s.includes('susercontent') || s.includes('shopee')) && !s.includes('avatar') && !s.includes('_tn'))
                        .slice(0, 8);
                    const videos = Array.from(document.querySelectorAll('video, video source'))
                        .map(v => v.src || '')
                        .filter(s => s.startsWith('http'))
                        .slice(0, 3);
                    return { title, bodyText, imgs: [...new Set(imgs)], videos: [...new Set(videos)] };
                }"""
            )

            # Cố gắng bấm bộ lọc đánh giá 1-3 sao để bóc nỗi đau thực tế khách hàng
            low_star_reviews: List[str] = []
            for star_label in ("3 Sao", "2 Sao", "1 Sao", "3 Star", "2 Star"):
                try:
                    btn = page.locator(f"div.product-rating-overview__filter:has-text('{star_label}')").first
                    if btn.count() > 0:
                        btn.click(timeout=3000)
                        human_sleep(1.2, 2.0)
                        revs = page.evaluate(
                            """() => Array.from(document.querySelectorAll('.shopee-product-rating__main, [class*="rating"]'))
                                .map(el => (el.innerText || '').trim())
                                .filter(t => t.length > 25 && t.length < 450)
                                .slice(0, 4)"""
                        )
                        low_star_reviews.extend(revs)
                        if len(low_star_reviews) >= 5:
                            break
                except Exception:
                    continue

            # Cuộn lên đầu chụp 1 ảnh để Gemini Vision đọc chính xác giá, sao, lượt bán, tồn kho (không sợ Shopee đổi class CSS)
            page.evaluate("window.scrollTo(0, 0)")
            human_sleep(0.8, 1.2)
            shot = capture_jpeg(page, "shopee_prod")
            vision_prompt = (
                "Đọc trang sản phẩm Shopee trong ảnh và văn bản đính kèm. Trả về JSON thuần chính xác:\n"
                '{"product_name":"tên sản phẩm gọn","price_vnd":250000,"rating":4.8,"sold_count":120,'
                '"in_stock":true,"summary_pain_points":["nỗi đau khách phàn nàn 1","nỗi đau 2"]}'
            )
            extra_txt = f"TITLE: {dom_data.get('title')}\nREVIEWS:\n" + "\n---\n".join(low_star_reviews[:6]) + "\nPAGE:\n" + dom_data.get("bodyText", "")[:2500]
            parsed = self.vision.analyze_image_json(shot, vision_prompt, extra_text=extra_txt)

            product_name = str(parsed.get("product_name") or dom_data.get("title") or "").strip()[:150]
            price_vnd = int(parsed.get("price_vnd") or 0)
            rating = float(parsed.get("rating") or 0.0)
            sold_count = int(parsed.get("sold_count") or 0)
            in_stock = bool(parsed.get("in_stock", True))
            if "hết hàng" in dom_data.get("bodyText", "").lower()[:1500]:
                in_stock = False

            reviews_clean = list(dict.fromkeys([r.strip() for r in (low_star_reviews + (parsed.get("summary_pain_points") or [])) if r and len(r.strip()) > 10]))[:8]
            media_urls = (dom_data.get("videos") or []) + (dom_data.get("imgs") or [])
            media_urls = list(dict.fromkeys([u for u in media_urls if u.startswith("http")]))[:6]

            item_data = {
                "source_platform": "SHOPEE",
                "content_type": "AFFILIATE",
                "product_name": product_name,
                "category": category,
                "shopee_item_id": extract_shopee_item_id(product_url),
                "shopee_url": product_url.split("?")[0],
                "affiliate_url": None,
                "price_vnd": price_vnd,
                "rating": rating,
                "sold_count": sold_count,
                "in_stock": 1 if in_stock else 0,
                "raw_reviews_json": reviews_clean,
                "raw_media_urls_json": media_urls,
                "status": "RAW",
            }
            return item_data, None
        finally:
            page.close()

    def task_scan_shopee_products(self, ctx: BrowserContext, payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
        target_count = int(payload.get("target_count") or int(os.environ.get("AI5_DEFAULT_BATCH_TARGET", "15")))
        target_count = max(3, min(target_count, 25))
        custom_kw = payload.get("keyword")
        queries = [(custom_kw, payload.get("category") or "DECOR")] if custom_kw else random.sample(DEFAULT_NICHE_QUERIES, k=min(4, len(DEFAULT_NICHE_QUERIES)))

        collected: List[Dict[str, Any]] = []
        seen_urls = set()
        search_page = ctx.new_page()

        try:
            for kw, cat in queries:
                if len(collected) >= target_count:
                    break
                search_url = f"https://shopee.vn/search?keyword={quote_plus(kw)}&sortBy=sales"
                print(f"  [AI 5 SHOPEE] Quét từ khóa: '{kw}' ({cat})")
                self._safe_goto(search_page, search_url)

                blocker = detect_blocker(search_page)
                if blocker:
                    shot = capture_jpeg(search_page, "shopee_search_blocker")
                    note = f"Gặp chặn Shopee ({blocker}) khi tìm '{kw}'."
                    self.worker.send_screenshot_telegram(shot, f"🆘 [AI 5] {note}\nMở start_ai5.bat chọn [2] để xác minh.")
                    return "NEEDS_HUMAN", {"collected_before_stop": len(collected)}, note

                # Cuộn để tải danh sách sản phẩm bán chạy
                search_page.evaluate("window.scrollTo(0, 1200)")
                human_sleep(2.0, 3.2)

                links = search_page.evaluate(
                    """() => Array.from(document.querySelectorAll('a[href*="-i."]'))
                        .map(a => a.href)
                        .filter(h => h && h.includes('shopee.vn/'))"""
                )
                links = list(dict.fromkeys(links))[:10]
                print(f"    -> Tìm thấy {len(links)} link sản phẩm ứng viên.")

                for link in links:
                    if len(collected) >= target_count:
                        break
                    clean_link = link.split("?")[0]
                    if clean_link in seen_urls:
                        continue
                    seen_urls.add(clean_link)

                    item, err = self._inspect_shopee_product(ctx, clean_link, cat)
                    if err and err.startswith("BLOCKER:"):
                        if collected:
                            self.worker.post("/api/briefs", {"items": collected})
                        return "NEEDS_HUMAN", {"pushed": len(collected)}, f"Dừng an toàn do {err}"

                    if not item or not item.get("product_name"):
                        continue

                    # Lọc chuẩn PB_PROD_01 ngay tại PC để kho đệm sạch
                    if item["in_stock"] != 1:
                        print(f"    -> Bỏ qua (Hết hàng): {item['product_name'][:45]}")
                        continue
                    if item["rating"] > 0 and item["rating"] < 4.7:
                        print(f"    -> Bỏ qua (Sao thấp {item['rating']}): {item['product_name'][:45]}")
                        continue
                    if item["sold_count"] > 0 and item["sold_count"] < 50:
                        print(f"    -> Bỏ qua (Lượt bán thấp {item['sold_count']}): {item['product_name'][:45]}")
                        continue
                    if not item["raw_media_urls_json"]:
                        print(f"    -> Bỏ qua (Không lấy được ảnh/clip): {item['product_name'][:45]}")
                        continue

                    item["affiliate_url"] = self._convert_affiliate_link(ctx, item["shopee_url"])
                    collected.append(item)
                    print(f"    -> [OK #{len(collected)}/{target_count}] {item['product_name'][:50]} | ⭐{item['rating']} | Đã bán {item['sold_count']}")
                    human_sleep(2.0, 4.0)

            pushed_ids = []
            if collected:
                res = self.worker.post("/api/briefs", {"items": collected})
                pushed_ids = res.get("inserted_ids", [])
            summary = f"Đã gom và đẩy {len(pushed_ids)}/{len(collected)} sản phẩm mới vào kho đệm D1."
            print(f"  [AI 5 SHOPEE] {summary}")
            return "DONE", {"pushed_count": len(pushed_ids), "inserted_ids": pushed_ids}, summary
        finally:
            search_page.close()

    # ------------------------------------------------------------------------
    # TÁC VỤ 3: GOOGLE LENS TÌM SẢN PHẨM THAY THẾ KHI HẾT HÀNG
    # ------------------------------------------------------------------------

    def task_google_lens_fallback(self, ctx: BrowserContext, payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
        image_url = str(payload.get("image_url") or "").strip()
        brief_id = payload.get("brief_id")
        category = payload.get("category") or "DECOR"
        if not image_url:
            return "FAILED", {}, "Thiếu image_url để tìm Google Lens."

        page = ctx.new_page()
        tmp_img = None
        try:
            # Tải ảnh gốc tạm về PC để upload lên Google Lens
            r = requests.get(image_url, timeout=25)
            r.raise_for_status()
            tmp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
            tmp_file.write(r.content)
            tmp_file.close()
            tmp_img = Path(tmp_file.name)

            self._safe_goto(page, "https://www.google.com/?hl=vi")
            lens_btn = page.locator("[aria-label*='Tìm kiếm bằng hình ảnh'], [aria-label*='Search by image']").first
            if lens_btn.count() > 0:
                lens_btn.click()
                human_sleep(1.5, 2.5)
                file_input = page.locator("input[type='file']").first
                file_input.set_input_files(str(tmp_img))
                human_sleep(4.5, 6.5)
            else:
                self._safe_goto(page, f"https://lens.google.com/uploadbyurl?url={quote_plus(image_url)}")
                human_sleep(4.0, 6.0)

            shopee_links = page.evaluate(
                """() => Array.from(document.querySelectorAll('a[href]'))
                    .map(a => a.href)
                    .filter(h => h.includes('shopee.vn') && (h.includes('-i.') || h.includes('/product/')))"""
            )
            shopee_links = list(dict.fromkeys(shopee_links))[:5]
            print(f"  [GOOGLE LENS] Tìm thấy {len(shopee_links)} link Shopee thay thế.")

            for cand_url in shopee_links:
                item, err = self._inspect_shopee_product(ctx, cand_url, category)
                if err:
                    return "NEEDS_HUMAN", {}, err
                if item and item["in_stock"] == 1 and (item["rating"] == 0 or item["rating"] >= 4.7):
                    aff = self._convert_affiliate_link(ctx, item["shopee_url"])
                    item["affiliate_url"] = aff
                    if brief_id:
                        self.worker.patch(
                            f"/api/briefs/{brief_id}",
                            {
                                "affiliate_url": aff,
                                "price_vnd": item["price_vnd"],
                                "rating": item["rating"],
                                "sold_count": item["sold_count"],
                                "in_stock": 1,
                                "raw_media_urls_json": item["raw_media_urls_json"],
                                "status": "RAW",
                            },
                        )
                    else:
                        self.worker.post("/api/briefs", {"items": [item]})
                    return "DONE", {"replacement_url": item["shopee_url"], "affiliate_url": aff}, "Tìm thấy sản phẩm thay thế còn hàng qua Google Lens."

            return "FAILED", {"checked_links": len(shopee_links)}, "Google Lens không tìm thấy shop thay thế còn hàng đạt chuẩn."
        finally:
            page.close()
            if tmp_img and tmp_img.exists():
                tmp_img.unlink(missing_ok=True)

    # ------------------------------------------------------------------------
    # TÁC VỤ 4: KIỂM TRA TỒN KHO ĐƠN LẺ (TỰ GỌI LENS NẾU HẾT HÀNG)
    # ------------------------------------------------------------------------

    def task_check_stock_and_reviews(self, ctx: BrowserContext, payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
        shopee_url = str(payload.get("shopee_url") or "")
        brief_id = payload.get("brief_id")
        category = payload.get("category") or "DECOR"
        if not shopee_url:
            return "FAILED", {}, "Thiếu shopee_url"

        item, err = self._inspect_shopee_product(ctx, shopee_url, category)
        if err:
            return "NEEDS_HUMAN", {}, err
        if not item:
            return "FAILED", {}, "Không đọc được thông tin sản phẩm."

        if item["in_stock"] == 0:
            if brief_id:
                self.worker.patch(f"/api/briefs/{brief_id}", {"in_stock": 0, "status": "OUT_OF_STOCK"})
            if item.get("raw_media_urls_json"):
                print("  [AI 5] Sản phẩm hết hàng -> Tự động chuyển sang Google Lens tìm hàng thay thế...")
                return self.task_google_lens_fallback(
                    ctx,
                    {
                        "image_url": item["raw_media_urls_json"][0],
                        "brief_id": brief_id,
                        "category": category,
                    },
                )
            return "DONE", {"in_stock": 0}, "Sản phẩm đã hết hàng."

        if brief_id:
            self.worker.patch(
                f"/api/briefs/{brief_id}",
                {
                    "in_stock": 1,
                    "price_vnd": item["price_vnd"],
                    "rating": item["rating"],
                    "sold_count": item["sold_count"],
                    "raw_reviews_json": item["raw_reviews_json"],
                },
            )
        return "DONE", {"in_stock": 1, "reviews_count": len(item["raw_reviews_json"])}, "Đã cập nhật tồn kho & đánh giá."

    # ------------------------------------------------------------------------
    # TÁC VỤ 5: SEEDING BÌNH LUẬN TỰ NHIÊN (CHỈ CHẠY KHI BẬT OPT-IN)
    # ------------------------------------------------------------------------

    def task_seeding_comment(self, ctx: BrowserContext, payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
        if not self.allow_seeding:
            return "DONE", {"skipped": True}, "Bỏ qua seeding (AI5_ALLOW_SEEDING=0 trong .env để bảo vệ tài khoản)."

        permalink = str(payload.get("fb_permalink") or "")
        comments = payload.get("comments") or []
        if not permalink or not comments:
            return "DONE", {"skipped": True}, "Thiếu permalink hoặc nội dung seeding."

        page = ctx.new_page()
        try:
            self._safe_goto(page, permalink)
            blocker = detect_blocker(page)
            if blocker:
                shot = capture_jpeg(page, "fb_seed_blocker")
                self.worker.send_screenshot_telegram(shot, f"🆘 [AI 5] Gặp chặn Facebook ({blocker}) khi seeding.")
                return "NEEDS_HUMAN", {"blocker": blocker}, f"Chặn Facebook: {blocker}"

            # Xem video tự nhiên 8-14 giây trước khi bình luận
            human_sleep(8.0, 14.0)
            comment_box = page.locator("div[role='textbox'][contenteditable='true']").first
            if comment_box.count() == 0:
                return "FAILED", {}, "Không tìm thấy ô nhập bình luận trên Reels."

            text_to_post = str(comments[0]).strip()
            comment_box.click()
            human_sleep(1.0, 2.0)
            page.keyboard.type(text_to_post, delay=random.randint(45, 95))
            human_sleep(0.8, 1.5)
            page.keyboard.press("Enter")
            human_sleep(3.0, 5.0)
            return "DONE", {"posted_comment": text_to_post}, "Đã thả 1 bình luận seeding tự nhiên."
        finally:
            page.close()

    # ------------------------------------------------------------------------
    # VÒNG CHẠY CHÍNH: NHẬN PHIẾU VIỆC + TỰ NẠP KHO ĐỆM
    # ------------------------------------------------------------------------

    def run_one_cycle(self, force_health_only: bool = False) -> None:
        print(f"\n=== [AI 5] BẮT ĐẦU PHIÊN LÀM VIỆC ({datetime.now().strftime('%H:%M:%S %d/%m/%Y')}) ===")
        with sync_playwright() as p:
            ctx = self._launch_context(p)
            try:
                if force_health_only:
                    self.task_check_page_health(ctx, {"page_id": self.page_id})
                    return

                # 1. Kéo toàn bộ phiếu việc PENDING từ Cloudflare D1
                tasks = self.worker.get("/api/ai5/tasks", params={"status": "PENDING", "limit": 10}).get("data", [])
                print(f"[QUEUE] Có {len(tasks)} phiếu việc đang chờ AI 5.")
                ran_shopee_scan = False
                done_count = 0

                for t in tasks:
                    tid = int(t["id"])
                    ttype = str(t["task_type"])
                    payload = safe_json_loads(t.get("payload_json"), {})

                    claim = self.worker.post(f"/api/ai5/tasks/{tid}/claim", {})
                    if not claim.get("claimed"):
                        continue
                    print(f"\n[TASK #{tid}] Bắt đầu xử lý: {ttype}")

                    try:
                        if ttype == "CHECK_PAGE_HEALTH":
                            st, res, note = self.task_check_page_health(ctx, payload)
                        elif ttype == "SCAN_SHOPEE_PRODUCTS":
                            st, res, note = self.task_scan_shopee_products(ctx, payload)
                            ran_shopee_scan = True
                        elif ttype == "CHECK_STOCK_AND_REVIEWS":
                            st, res, note = self.task_check_stock_and_reviews(ctx, payload)
                        elif ttype == "GOOGLE_LENS_FALLBACK":
                            st, res, note = self.task_google_lens_fallback(ctx, payload)
                        elif ttype == "SEEDING_COMMENT":
                            st, res, note = self.task_seeding_comment(ctx, payload)
                        else:
                            st, res, note = "FAILED", {}, f"Chưa hỗ trợ loại tác vụ: {ttype}"

                        self.worker.post(
                            f"/api/ai5/tasks/{tid}/complete",
                            {
                                "status": st,
                                "result_json": res,
                                "screenshot_note": note,
                                "error_message": None if st == "DONE" else note,
                            },
                        )
                        if st == "DONE":
                            done_count += 1
                        if st == "NEEDS_HUMAN":
                            print(f"[STOP] Dừng sớm phiên chạy vì Task #{tid} cần bạn can thiệp.")
                            return
                    except Exception as exc:
                        err_msg = str(exc)[:500]
                        print(f"[ERROR] Task #{tid} lỗi: {err_msg}")
                        self.worker.post(
                            f"/api/ai5/tasks/{tid}/complete",
                            {"status": "FAILED", "error_message": err_msg},
                        )

                # 2. Cơ chế "Mở máy là nạp kho": Tự kiểm tra kho đệm kể cả khi không có phiếu chờ
                stock = self.worker.get("/api/briefs/stock-count")
                total_ready = int(stock.get("total_ready") or 0)
                min_req = int(stock.get("min_required") or 15)
                print(f"\n[BUFFER] Kho đệm hiện có: {total_ready}/{min_req} sản phẩm.")

                if total_ready < min_req and not ran_shopee_scan:
                    need = max(5, min_req - total_ready + 3)
                    print(f"[AUTO-REFILL] Kho dưới {min_req} -> Tự động gom thêm {need} sản phẩm cho 7-14 ngày tới...")
                    st, res, note = self.task_scan_shopee_products(ctx, {"target_count": need})
                    if st == "DONE":
                        self.worker.notify("DAILY", f"🖥️ [AI 5 PC] Hoàn tất phiên nạp kho đệm.\n• {note}")
                elif done_count > 0:
                    self.worker.notify("DAILY", f"🖥️ [AI 5 PC] Đã xử lý xong {done_count} phiếu việc. Kho đệm hiện có {total_ready} sản phẩm.")
            finally:
                ctx.close()
        print("=== [AI 5] KẾT THÚC PHIÊN LÀM VIỆC AN TOÀN ===")


# ============================================================================
# ĐIỂM KHỞI CHẠY CHÍNH
# ============================================================================

def main() -> None:
    load_dotenv(BASE_DIR / ".env")
    parser = argparse.ArgumentParser(description="AI Group Action - AI 5 Local PC Agent")
    parser.add_argument("--setup-login", action="store_true", help="Mở trình duyệt đăng nhập lần đầu")
    parser.add_argument("--once", action="store_true", help="Chạy 1 phiên xử lý phiếu & nạp kho rồi thoát")
    parser.add_argument("--check-health", action="store_true", help="Chỉ soi nhanh Trạng thái & Đề xuất Page")
    parser.add_argument("--loop", action="store_true", help="Chạy trực canh định kỳ mỗi 20 phút")
    parser.add_argument("--interval-min", type=int, default=20, help="Chu kỳ lặp (phút) khi dùng --loop")
    args = parser.parse_args()

    worker_url = os.environ.get("AGA_WORKER_URL", "").strip()
    auth_secret = os.environ.get("AGA_AUTH_SECRET", "").strip()
    gemini_keys = os.environ.get("GEMINI_API_KEYS", "").strip()
    page_id = os.environ.get("META_PAGE_ID", "").strip()
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    headless = os.environ.get("AI5_HEADLESS", "0").strip() == "1"
    allow_seeding = os.environ.get("AI5_ALLOW_SEEDING", "0").strip() == "1"

    if args.setup_login:
        dummy_worker = WorkerClient(worker_url or "http://localhost", auth_secret or "none")
        agent = AI5LocalAgent(dummy_worker, GeminiVisionClient(gemini_keys), page_id, headless=False)
        agent.run_login_setup()
        return

    missing = [k for k, v in [("AGA_WORKER_URL", worker_url), ("AGA_AUTH_SECRET", auth_secret), ("META_PAGE_ID", page_id)] if not v]
    if missing:
        print(f"[FATAL] Thiếu biến trong file .env: {', '.join(missing)}")
        print("Hãy sao chép .env.example thành .env và điền đầy đủ thông tin trước khi chạy.")
        sys.exit(1)

    worker = WorkerClient(worker_url, auth_secret, tg_token=tg_token, tg_chat_id=tg_chat_id)
    vision = GeminiVisionClient(gemini_keys)
    agent = AI5LocalAgent(worker, vision, page_id, headless=headless, allow_seeding=allow_seeding)

    if args.check_health:
        agent.run_one_cycle(force_health_only=True)
    elif args.loop:
        print(f"[LOOP] AI 5 chạy trực canh mỗi {args.interval_min} phút. Nhấn Ctrl+C để dừng.")
        while True:
            try:
                agent.run_one_cycle()
            except KeyboardInterrupt:
                print("\n[EXIT] Đã dừng AI 5 theo yêu cầu.")
                break
            except Exception as exc:
                print(f"[ERROR] Lỗi vòng chạy AI 5: {exc}")
                worker.notify("URGENT", f"⚠️ AI 5 PC gặp lỗi trong vòng chạy: {exc}")
            time.sleep(max(5, args.interval_min) * 60)
    else:
        agent.run_one_cycle()


if __name__ == "__main__":
    main()