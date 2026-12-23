#!/usr/bin/env python3
"""
AI GROUP ACTION - END-TO-END SMOKE TEST & GO-LIVE DIAGNOSTIC (PHẦN 8)
Kiểm tra thông luồng toàn bộ hệ thống trước khi bật Autopilot 24/7.
Chế độ:
  python scripts/aga_smoke_test.py
  python scripts/aga_smoke_test.py --test-ai-loop --render-preview --send-telegram
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parent
CONFIG_DIR = ROOT_DIR / "config"
GRAPH_API_VERSION = "v21.0"
GEMINI_TEST_MODELS = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-flash-lite"]

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))


class SmokeReport:
    def __init__(self) -> None:
        self.rows: List[Tuple[str, str, str]] = []

    def add(self, name: str, status: str, detail: str) -> None:
        icon = {"PASS": "[PASS]", "WARN": "[WARN]", "FAIL": "[FAIL]"}.get(status, "[INFO]")
        print(f"{icon} {name}: {detail}")
        self.rows.append((name, status, detail))

    def has_failure(self) -> bool:
        return any(s == "FAIL" for _, s, _ in self.rows)

    def summary_text(self) -> str:
        passed = sum(1 for _, s, _ in self.rows if s == "PASS")
        warned = sum(1 for _, s, _ in self.rows if s == "WARN")
        failed = sum(1 for _, s, _ in self.rows if s == "FAIL")
        lines = [
            f"🧪 KẾT QUẢ SMOKE TEST AI GROUP ACTION",
            f"• Tổng quan: ✅ {passed} PASS | ⚠️ {warned} WARN | ❌ {failed} FAIL",
        ]
        for name, st, detail in self.rows:
            mark = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌"}.get(st, "•")
            lines.append(f"{mark} {name}: {detail[:110]}")
        return "\n".join(lines)


def safe_json_loads(text: str) -> Any:
    cleaned = re.sub(r"^```json\s*", "", str(text or "").strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"^```\s*", "", cleaned)
    cleaned = re.sub(r"```$", "", cleaned).strip()
    return json.loads(cleaned)


# ============================================================================
# 1. KIỂM TRA FILE CẤU HÌNH PHẦN 1 & PHẦN 2
# ============================================================================

def check_configs(report: SmokeReport) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    seed, prompts = {}, {}
    try:
        seed = json.loads((CONFIG_DIR / "aga_playbook_seed.json").read_text(encoding="utf-8"))
        stages = list((seed.get("growth_stages") or {}).keys())
        assert set(["stage_1", "stage_2", "stage_3"]).issubset(stages), "Thiếu cấu hình stage_1..3"
        assert "brand_kit" in seed and "operations_guardrails" in seed, "Thiếu brand_kit hoặc operations_guardrails"
        report.add("Config Phần 1 (Playbook Seed)", "PASS", f"Hợp lệ ({len(stages)} giai đoạn + Brand Kit).")
    except Exception as exc:
        report.add("Config Phần 1 (Playbook Seed)", "FAIL", f"Lỗi file config/aga_playbook_seed.json: {exc}")

    try:
        prompts = json.loads((CONFIG_DIR / "aga_prompts_4ai.json").read_text(encoding="utf-8"))
        agents = list((prompts.get("agents") or {}).keys())
        required = {"ai4_market_hunter", "ai1_content_director", "ai2_visual_director", "ai3_ops_growth"}
        assert required.issubset(agents), f"Thiếu agent: {required - set(agents)}"
        report.add("Config Phần 2 (Prompts 4 AI)", "PASS", f"Hợp lệ (đủ {len(agents)} chuyên gia AI).")
    except Exception as exc:
        report.add("Config Phần 2 (Prompts 4 AI)", "FAIL", f"Lỗi file config/aga_prompts_4ai.json: {exc}")

    return seed, prompts


# ============================================================================
# 2. KIỂM TRA CLOUDFLARE WORKER, D1 & BẢO MẬT AGA_AUTH_SECRET
# ============================================================================

def check_worker_and_d1(report: SmokeReport, worker_url: str, auth_secret: str, page_id: str) -> None:
    if not worker_url or not auth_secret:
        report.add("Cloudflare Worker", "FAIL", "Thiếu AGA_WORKER_URL hoặc AGA_AUTH_SECRET.")
        return

    if not re.fullmatch(r"[A-Za-z0-9_-]+", auth_secret):
        report.add(
            "Bảo mật AGA_AUTH_SECRET",
            "WARN",
            "AGA_AUTH_SECRET chứa ký tự đặc biệt (ví dụ @) — Telegram Webhook sẽ từ chối secret_token này.",
        )
    else:
        report.add("Bảo mật AGA_AUTH_SECRET", "PASS", "Định dạng hợp lệ cho cả Worker và Telegram Webhook.")

    base = worker_url.rstrip("/")
    headers = {"Authorization": f"Bearer {auth_secret}", "Content-Type": "application/json"}

    try:
        r = requests.get(f"{base}/health", timeout=20)
        r.raise_for_status()
        h = r.json()
        assert h.get("ok") and h.get("d1_connected"), f"Phản hồi bất thường: {h}"
        report.add(
            "Worker /health & D1",
            "PASS",
            f"Kết nối D1 xanh | Playbook đang kích hoạt: {h.get('active_playbook_rules', 0)} luật.",
        )
    except Exception as exc:
        report.add("Worker /health & D1", "FAIL", f"Không kết nối được {base}/health: {exc}")
        return

    try:
        r_ps = requests.get(f"{base}/api/page-state", params={"page_id": page_id}, headers=headers, timeout=20)
        if r_ps.status_code == 401:
            report.add("Worker Auth (/api/*)", "FAIL", "Lỗi 401 Unauthorized — AGA_AUTH_SECRET GitHub chưa khớp Cloudflare.")
            return
        r_ps.raise_for_status()
        ps = r_ps.json().get("data")
        if not ps:
            report.add("D1 aga_page_state", "FAIL", f"Không tìm thấy page_id={page_id} trong bảng aga_page_state.")
        else:
            report.add(
                "D1 aga_page_state",
                "PASS",
                f"{ps.get('page_name')} | Follow: {ps.get('followers_count')} | Giai đoạn {ps.get('growth_stage')} | Autopilot={ps.get('autopilot_enabled')}.",
            )
    except Exception as exc:
        report.add("D1 aga_page_state", "FAIL", f"Lỗi truy vấn page-state: {exc}")

    try:
        r_st = requests.get(f"{base}/api/briefs/stock-count", headers=headers, timeout=20)
        r_st.raise_for_status()
        st = r_st.json()
        ready = int(st.get("total_ready") or 0)
        min_req = int(st.get("min_required") or 15)
        if ready == 0:
            report.add("Kho đệm Nguyên liệu D1", "WARN", f"Hiện có 0/{min_req} sản phẩm — cần chạy AI 5 trên PC để nạp kho.")
        elif ready < min_req:
            report.add("Kho đệm Nguyên liệu D1", "WARN", f"Hiện có {ready}/{min_req} sản phẩm — nên chạy AI 5 nạp bổ sung.")
        else:
            report.add("Kho đệm Nguyên liệu D1", "PASS", f"Sẵn sàng {ready}/{min_req} sản phẩm cho Cloud tự chạy.")
    except Exception as exc:
        report.add("Kho đệm Nguyên liệu D1", "FAIL", f"Lỗi kiểm tra kho đệm: {exc}")


# ============================================================================
# 3. KIỂM TOÁN TỪNG GEMINI API KEY (PHÁT HIỆN SỚM KHÓA GCP AQ. / KEY HẾT QUOTA)
# ============================================================================

def check_gemini_keys(report: SmokeReport, keys_csv: str) -> Tuple[str, str]:
    import urllib.parse
    keys = [k.strip() for k in keys_csv.split(",") if k.strip()]
    if not keys:
        report.add("Gemini API Keys", "FAIL", "Thiếu biến môi trường GEMINI_API_KEYS.")
        return "", ""

    base = "https" "://generativelanguage.googleapis.com/v1beta/models"
    fallback_models = [
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-3-flash-preview",
    ]
    working_key = ""
    working_model = ""
    ok_count = 0

    for idx, key in enumerate(keys, start=1):
        qkey = urllib.parse.quote(key, safe="")
        models_to_try = list(fallback_models)
        disc_note = ""
        try:
            rd = requests.get(f"{base}?key={qkey}&pageSize=100", timeout=15)
            if rd.ok:
                skip = ("embedding", "aqa", "imagen", "veo", "tts", "audio", "live", "robotics", "computer-use", "image", "deep-research", "learnlm", "gemma")
                ranked = []
                for m in (rd.json() or {}).get("models") or []:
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
                    models_to_try = picked
                    disc_note = f"dò được {picked[:3]}"
            else:
                disc_note = f"list-models HTTP {rd.status_code}: {rd.text[:140]}"
        except Exception as exc:
            disc_note = f"list-models lỗi: {exc}"

        key_ok = False
        used_m = ""
        last_err = disc_note
        for model in models_to_try:
            try:
                resp = requests.post(
                    f"{base}/{model}:generateContent?key={qkey}",
                    json={
                        "contents": [{"role": "user", "parts": [{"text": 'Trả về JSON duy nhất: {"ok":true}'}]}],
                        "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
                    },
                    timeout=25,
                )
                if resp.ok:
                    txt = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                    if isinstance(safe_json_loads(txt), dict):
                        key_ok = True
                        used_m = model
                        if not working_key:
                            working_key = key
                            working_model = model
                        break
                last_err = f"HTTP {resp.status_code} ({model}): {resp.text[:160]}"
                if resp.status_code in (400, 401, 403):
                    break
            except Exception as exc:
                last_err = str(exc)

        if key_ok:
            ok_count += 1
            print(f"    -> Gemini Key #{idx} ({key[:8]}...): OK ({used_m} | {disc_note})")
        else:
            print(f"    -> Gemini Key #{idx} ({key[:8]}...): LỖI ({last_err})")

    if ok_count == 0:
        report.add("Gemini API Keys", "FAIL", f"0/{len(keys)} key hoạt động trên generativelanguage.googleapis.com (xem chi tiết từng key ở log trên).")
    elif ok_count < len(keys):
        report.add("Gemini API Keys", "WARN", f"{ok_count}/{len(keys)} key hoạt động tốt (model: {working_model}).")
    else:
        report.add("Gemini API Keys", "PASS", f"Cả {ok_count}/{len(keys)} key đều hoạt động tốt (model: {working_model}).")

    return working_key, working_model

# ============================================================================
# 4. KIỂM TRA META PAGE ACCESS TOKEN & QUYỀN REELS
# ============================================================================

def check_meta_token(report: SmokeReport, page_id: str, token: str) -> None:
    if not page_id or not token:
        report.add("Meta Graph API", "FAIL", "Thiếu META_PAGE_ID hoặc META_PAGE_ACCESS_TOKEN.")
        return

    try:
        r = requests.get(
            f"https://graph.facebook.com/{GRAPH_API_VERSION}/{page_id}",
            params={"fields": "id,name,followers_count", "access_token": token},
            timeout=20,
        )
        data = r.json()
        if not r.ok or "error" in data:
            err = data.get("error", {}).get("message") or r.text[:160]
            report.add("Meta Page Token", "FAIL", f"Token hoặc Page ID lỗi: {err}")
            return
        report.add(
            "Meta Page Token",
            "PASS",
            f"Khớp Page '{data.get('name')}' (ID={data.get('id')}, followers={data.get('followers_count', 0)}).",
        )
    except Exception as exc:
        report.add("Meta Page Token", "FAIL", f"Không gọi được Graph API: {exc}")
        return

    # Kiểm tra quyền đọc danh sách Reels (không đăng gì)
    try:
        r2 = requests.get(
            f"https://graph.facebook.com/{GRAPH_API_VERSION}/{page_id}/video_reels",
            params={"limit": 1, "access_token": token},
            timeout=20,
        )
        d2 = r2.json()
        if not r2.ok or "error" in d2:
            err = d2.get("error", {}).get("message") or r2.text[:160]
            report.add("Meta Reels Endpoint", "WARN", f"Cảnh báo quyền video_reels: {err}")
        else:
            report.add("Meta Reels Endpoint", "PASS", "Truy cập endpoint /video_reels hợp lệ.")
    except Exception as exc:
        report.add("Meta Reels Endpoint", "WARN", f"Không kiểm tra được /video_reels: {exc}")


# ============================================================================
# 5. KIỂM TRA TELEGRAM BOT & WEBHOOK
# ============================================================================

def check_telegram(report: SmokeReport, tg_token: str, worker_url: str) -> None:
    if not tg_token:
        report.add("Telegram Bot", "WARN", "Thiếu TELEGRAM_BOT_TOKEN (bỏ qua kiểm tra Webhook trực tiếp).")
        return

    try:
        me = requests.get(f"https://api.telegram.org/bot{tg_token}/getMe", timeout=15).json()
        if not me.get("ok"):
            report.add("Telegram Bot", "FAIL", f"Token Bot không hợp lệ: {me}")
            return
        bot_user = me["result"].get("username")

        wh = requests.get(f"https://api.telegram.org/bot{tg_token}/getWebhookInfo", timeout=15).json()
        info = wh.get("result") or {}
        wh_url = str(info.get("url") or "")
        expected = f"{worker_url.rstrip('/')}/webhook/telegram"
        last_err = info.get("last_error_message")

        if not wh_url:
            report.add("Telegram Webhook", "FAIL", f"@{bot_user} CHƯA gắn Webhook! Hãy chạy lệnh setWebhook trên trình duyệt.")
        elif wh_url != expected:
            report.add("Telegram Webhook", "WARN", f"@{bot_user} đang trỏ tới {wh_url} (khác {expected}).")
        elif last_err:
            report.add("Telegram Webhook", "WARN", f"@{bot_user} đã gắn đúng URL nhưng có lỗi gần nhất: {last_err}")
        else:
            report.add("Telegram Webhook", "PASS", f"@{bot_user} nối chuẩn tới {wh_url} (không có lỗi).")
    except Exception as exc:
        report.add("Telegram Webhook", "FAIL", f"Lỗi kết nối Telegram API: {exc}")


# ============================================================================
# 6. KIỂM TRA FFMPEG, EDGE-TTS & DL_SERVER
# ============================================================================

def check_media_tools(report: SmokeReport, dl_server_url: str) -> None:
    ff = shutil.which("ffmpeg")
    fp = shutil.which("ffprobe")
    if ff and fp:
        ver = subprocess.run([ff, "-version"], stdout=subprocess.PIPE, text=True).stdout.splitlines()[0]
        report.add("FFmpeg & FFprobe", "PASS", ver[:80])
    else:
        report.add("FFmpeg & FFprobe", "FAIL", "Không tìm thấy ffmpeg hoặc ffprobe trên hệ thống.")

    try:
        import edge_tts  # noqa: F401
        import aga_tts_v2
        aga_tts_v2.install_hook()
        from PIL import Image  # noqa: F401
        report.add("Thư viện Python Media", "PASS", "Đã cài đủ edge-tts và Pillow.")
    except Exception as exc:
        report.add("Thư viện Python Media", "FAIL", f"Thiếu thư viện: {exc}")

    if dl_server_url:
        try:
            r = requests.get(dl_server_url.rstrip("/"), timeout=25)
            report.add("DL_SERVER_URL (Render)", "PASS", f"Phản hồi HTTP {r.status_code} ({dl_server_url}).")
        except Exception as exc:
            report.add("DL_SERVER_URL (Render)", "WARN", f"Server đang ngủ hoặc chưa phản hồi ({exc}) — không chặn chạy nếu AI 5 đẩy ảnh/clip trực tiếp.")
    else:
        report.add("DL_SERVER_URL (Render)", "WARN", "Chưa cấu hình DL_SERVER_URL (AI 2 sẽ chỉ dùng link trực tiếp/yt-dlp).")


# ============================================================================
# 7. CHẠY THỬ VÒNG AI 4 -> AI 1 <-> AI 3 TRONG BỘ NHỚ (KHÔNG LÀM BẨN D1)
# ============================================================================

def run_in_memory_ai_loop(
    report: SmokeReport,
    prompts: Dict[str, Any],
    api_key: str,
    model: str,
) -> Dict[str, Any]:
    import time
    import aga_brain

    all_keys = os.environ.get("GEMINI_API_KEYS", "").strip() or api_key
    if not all_keys or not prompts:
        report.add("Vòng thử AI 4 -> AI 1 -> AI 3", "FAIL", "Bỏ qua vì chưa có Gemini API key hợp lệ.")
        return {}

    rotator = aga_brain.GeminiRotator(all_keys)

    def call_gemini(agent_key: str, payload: dict, mode_key: str = "") -> Dict[str, Any]:
        g_rules = prompts.get("global_rules", [])
        ag = prompts["agents"][agent_key]
        cfg = ag["modes"][mode_key] if mode_key else ag
        sys_txt = "\n".join(
            g_rules
            + [""]
            + cfg["system_prompt"]
            + ["\nOUTPUT JSON SCHEMA:", json.dumps(cfg["output_schema"], ensure_ascii=False)]
        )
        return rotator.call_json(
            sys_txt,
            payload,
            temperature=float(cfg.get("temperature", 0.4)),
            preferred_model=model or "gemini-3.5-flash-lite",
        )

    sample_product = {
        "product_name": "Bàn làm việc gỗ sồi tự nhiên chân sắt sơn tĩnh điện 120x60cm",
        "category": "BAN_GHE",
        "price_vnd": 890000,
        "rating": 4.9,
        "sold_count": 680,
        "in_stock": 1,
        "raw_reviews": [
            "Bàn cũ mình mua gỗ ép dùng 6 tháng bị võng giữa và rung lắc khi gõ phím.",
            "Shop đóng gói kỹ, nhưng mọi người nhớ đo kỹ chiều ngang phòng trọ trước khi chọn bản 1m2 nhé.",
            "Lắp mất khoảng 15 phút, mặt gỗ mịn không có mùi sơn hắc như mấy loại rẻ tiền.",
        ],
        "raw_media_urls": ["sample_clip_01.mp4", "sample_clip_02.mp4"],
    }

    try:
        ai4_res = call_gemini("ai4_market_hunter", {"active_playbook_rules": [], "raw_product_data": sample_product})
        assert ai4_res.get("decision") == "APPROVED", f"AI 4 trả về {ai4_res.get('decision')}"
        print(f"    -> AI 4 OK: Điểm {ai4_res.get('ai4_score')}/10 | Nỗi đau: {len(ai4_res.get('target_pain_points') or [])}")
        time.sleep(1.5)

        ai1_res = call_gemini(
            "ai1_content_director",
            {
                "page_state": {"page_name": "Trang Trí Nhà Đẹp", "followers_count": 0, "growth_stage": 1},
                "assignment": {"required_content_type": "KEO_FOLLOW", "is_experiment": False, "revision_round": 1},
                "active_playbook_rules": [],
                "market_brief": {
                    "product_name": sample_product["product_name"],
                    "category": "BAN_GHE",
                    "pain_points": ai4_res.get("target_pain_points"),
                    "ai4_angle_brief": ai4_res.get("angle_brief_for_ai1"),
                },
            },
        )
        assert isinstance(ai1_res.get("scenes"), list) and len(ai1_res["scenes"]) >= 2, "AI 1 thiếu scenes"
        print(f"    -> AI 1 OK: '{ai1_res.get('title_internal')}' ({len(ai1_res['scenes'])} cảnh)")
        time.sleep(1.5)

        ai3_res = call_gemini(
            "ai3_ops_growth",
            {
                "growth_stage": 1,
                "required_content_type": "KEO_FOLLOW",
                "active_playbook_rules": [],
                "candidate_script": ai1_res,
            },
            mode_key="critic_script",
        )
        print(f"    -> AI 3 Critic OK: {ai3_res.get('decision')} | Điểm {ai3_res.get('overall_score')}/10")
        report.add(
            "Vòng thử AI 4 -> AI 1 -> AI 3",
            "PASS",
            f"Thông luồng JSON chuẩn (AI4={ai4_res.get('ai4_score')}, AI1={len(ai1_res['scenes'])} cảnh, AI3={ai3_res.get('decision')}).",
        )
        return ai1_res
    except Exception as exc:
        safe_err = re.sub(r"key=[^&\s']+", "key=***", str(exc))
        report.add("Vòng thử AI 4 -> AI 1 -> AI 3", "FAIL", f"Lỗi chạy thử vòng AI: {safe_err}")
        return {}


# ============================================================================
# 8. XUẤT VIDEO MẪU 9:16 KIỂM TRA SAFE ZONE & GIỌNG ĐỌC EDGE-TTS
# ============================================================================

def render_preview_sample(report: SmokeReport, seed: Dict[str, Any], script_data: Dict[str, Any], out_dir: Path) -> None:
    try:
        import aga_editor
    except Exception as exc:
        report.add("Xuất video mẫu AI 2", "FAIL", f"Không import được scripts/aga_editor.py: {exc}")
        return

    out_dir.mkdir(parents=True, exist_ok=True)
    final_mp4 = out_dir / "smoke_preview.mp4"
    bk = seed["brand_kit"]
    width, height, fps = 1080, 1920, 30
    scenes = (script_data.get("scenes") or [])[:4] or [
        {"scene_index": 1, "voiceover": "Đừng mua bàn làm việc khi chưa xem 2 lỗi này.", "on_screen_text": "2 lỗi dễ mất tiền khi mua bàn"},
        {"scene_index": 2, "voiceover": "Mặt gỗ quá mỏng rất dễ rung lắc khi gõ phím.", "on_screen_text": "Tránh mặt gỗ mỏng dễ rung lắc"},
        {"scene_index": 3, "voiceover": "Chọn khung thép sơn tĩnh điện giúp góc phòng gọn đẹp.", "on_screen_text": "Khung thép chắc chắn, gọn phòng"},
    ]

    try:
        with tempfile.TemporaryDirectory(prefix="aga_smoke_") as tmp:
            work_dir = Path(tmp)
            voice_wav, tts_ts, total_dur = aga_editor.synthesize_scene_voiceover(scenes, bk["audio"], work_dir)
            font_path = aga_editor.resolve_bold_font()

            # Tạo 2 nền màu Japandi ấm cúng mô phỏng clip thật (không phụ thuộc link mạng)
            bg_mp4 = work_dir / "bg.mp4"
            aga_editor.run_cmd(
                [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", f"color=c=#D6CCC2:s={width}x{height}:d={total_dur:.2f}:r={fps}",
                    "-vf", "drawbox=x=120:y=420:w=840:h=840:color=#EDE0D4@0.85:t=fill,drawbox=x=160:y=460:w=760:h=760:color=#2F4F4F@0.12:t=6",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(bg_mp4),
                ]
            )

            overlays = []
            hook_png = work_dir / "hook.png"
            aga_editor.create_text_card_png(
                hook_png, width, height,
                text=scenes[0].get("on_screen_text") or "Kiểm thử Safe Zone Reels",
                y_pct=17, bg_hex=bk["colors"]["bg_box_accent"], text_hex=bk["colors"]["text_on_accent"],
                font_path=font_path, font_size=64, safe_zone=bk["reels_safe_zone_pct"], bg_alpha=242,
            )
            overlays.append((hook_png, 0.0, min(3.0, total_dur)))

            for i, ts in enumerate(tts_ts, start=1):
                spng = work_dir / f"sub_{i}.png"
                aga_editor.create_text_card_png(
                    spng, width, height,
                    text=ts.get("on_screen_text") or ts["text"],
                    y_pct=64, bg_hex=bk["colors"]["bg_box_primary"], text_hex=bk["colors"]["text_primary"],
                    font_path=font_path, font_size=48, safe_zone=bk["reels_safe_zone_pct"], bg_alpha=225,
                )
                overlays.append((spng, ts["start_sec"], ts["end_sec"]))

            cmd = ["ffmpeg", "-y", "-i", str(bg_mp4), "-i", str(voice_wav)]
            for p_png, _, _ in overlays:
                cmd += ["-i", str(p_png)]
            fc = []
            v_cur = "[0:v]"
            for idx_o, (_, st, en) in enumerate(overlays):
                out_lbl = f"[v{idx_o + 1}]"
                fc.append(f"{v_cur}[{2 + idx_o}:v]overlay=0:0:enable='between(t,{st:.2f},{en:.2f})'{out_lbl}")
                v_cur = out_lbl
            fc_file = work_dir / "fc.txt"
            fc_file.write_text(";\n".join(fc), encoding="utf-8")
            cmd += [
                "-filter_complex_script", str(fc_file),
                "-map", v_cur, "-map", "1:a",
                "-t", f"{total_dur:.2f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-map_metadata", "-1",
                str(final_mp4),
            ]
            aga_editor.run_cmd(cmd, timeout=120)
            info = aga_editor.ffprobe_media(final_mp4)
            assert info["ok"] and info["has_video"] and info["has_audio"], "File preview hỏng"
            report.add(
                "Xuất video mẫu AI 2",
                "PASS",
                f"Tạo thành công {final_mp4.name} ({info['width']}x{info['height']}, {info['duration']:.1f}s, font={'OK' if font_path else 'default'}).",
            )
    except Exception as exc:
        report.add("Xuất video mẫu AI 2", "FAIL", f"Lỗi dựng video mẫu: {exc}")


# ============================================================================
# ĐIỂM KHỞI CHẠY CHÍNH
# ============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(description="AI Group Action - Smoke Test Phần 8")
    parser.add_argument("--test-ai-loop", action="store_true", help="Chạy thử vòng AI 4 -> AI 1 -> AI 3 trong bộ nhớ")
    parser.add_argument("--render-preview", action="store_true", help="Xuất file out/smoke_preview.mp4 kiểm tra giọng đọc & Safe Zone")
    parser.add_argument("--send-telegram", action="store_true", help="Gửi bảng kết quả test về Telegram Bot")
    parser.add_argument("--output-dir", default="out", help="Thư mục lưu file preview")
    args = parser.parse_args()

    worker_url = os.environ.get("AGA_WORKER_URL", "").strip()
    auth_secret = os.environ.get("AGA_AUTH_SECRET", "").strip()
    gemini_keys = os.environ.get("GEMINI_API_KEYS", "").strip()
    page_id = os.environ.get("META_PAGE_ID", "").strip()
    meta_token = os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip()
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    dl_server_url = os.environ.get("DL_SERVER_URL", "").strip()

    print("============================================================")
    print("  AI GROUP ACTION - END-TO-END SMOKE TEST (PHẦN 8)")
    print("============================================================")
    report = SmokeReport()

    seed, prompts = check_configs(report)
    check_worker_and_d1(report, worker_url, auth_secret, page_id)
    ok_key, ok_model = check_gemini_keys(report, gemini_keys)
    check_meta_token(report, page_id, meta_token)
    check_telegram(report, tg_token, worker_url)
    check_media_tools(report, dl_server_url)

    sample_script: Dict[str, Any] = {}
    if args.test_ai_loop:
        sample_script = run_in_memory_ai_loop(report, prompts, ok_key, ok_model)
    if args.render_preview and seed:
        render_preview_sample(report, seed, sample_script, Path(args.output_dir))

    print("\n" + report.summary_text())

    if args.send_telegram and worker_url and auth_secret:
        try:
            requests.post(
                f"{worker_url.rstrip('/')}/api/telegram/notify",
                headers={"Authorization": f"Bearer {auth_secret}", "Content-Type": "application/json"},
                json={"tier": "DAILY", "message": report.summary_text()},
                timeout=20,
            )
            print("[OK] Đã gửi báo cáo Smoke Test về Telegram.")
        except Exception as exc:
            print(f"[WARN] Không gửi được báo cáo Telegram: {exc}")

    tg_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    preview_mp4 = Path(args.output_dir) / "smoke_preview.mp4"
    if args.send_telegram and args.render_preview and tg_token and tg_chat_id and preview_mp4.exists():
        try:
            tg_api = "https" "://api.telegram.org"
            with preview_mp4.open("rb") as vf:
                rv = requests.post(
                    f"{tg_api}/bot{tg_token}/sendVideo",
                    data={
                        "chat_id": tg_chat_id,
                        "caption": "🎬 Video mẫu Smoke Test (1080x1920 Safe Zone + TTS) — AI Group Action",
                        "supports_streaming": "true",
                    },
                    files={"video": (preview_mp4.name, vf, "video/mp4")},
                    timeout=120,
                )
            if rv.ok and (rv.json() or {}).get("ok"):
                print("[OK] Đã gửi file smoke_preview.mp4 trực tiếp về Telegram.")
            else:
                print(f"[WARN] Telegram sendVideo lỗi: {rv.text[:180]}")
        except Exception as exc:
            print(f"[WARN] Không gửi được smoke_preview.mp4 về Telegram: {exc}")

    if report.has_failure():
        print("\n[RESULT] CÓ MỤC BỊ FAIL — Hãy xử lý các dòng [FAIL] ở trên trước khi bật chạy thật!")
        sys.exit(1)
    print("\n[RESULT] TẤT CẢ MẮT XÍCH CỐT LÕI ĐÃ THÔNG SUỐT — SẴN SÀNG KÍCH HOẠT AI GROUP ACTION!")


if __name__ == "__main__":
    main()
