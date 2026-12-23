/**
 * AI GROUP ACTION - CLOUDFLARE WORKER CENTRAL HUB (PHẦN 3)
 * Zero dependencies | ES Module | Cloudflare Workers + D1 (Binding: AGA_DB)
 */

const GRAPH_API_VERSION = "v21.0";
const GEMINI_MODELS = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-flash-lite"];
const MAX_ACTIVE_PLAYBOOK_RULES = 20;
const MAX_AUTO_REPLIES_PER_HOUR = 25;
const BUFFER_STOCK_MIN_BRIEFS = 15;

export default {
  async fetch(request, env, ctx) {
    try {
      const url = new URL(request.url);
      const path = url.pathname.replace(/\/+$/, "") || "/";
      const method = request.method.toUpperCase();

      if (method === "OPTIONS") {
        return jsonResponse({ ok: true }, 200);
      }

      // 1. PUBLIC HEALTH CHECK
      if (method === "GET" && (path === "/" || path === "/health")) {
        const dbCheck = await env.AGA_DB.prepare(
          "SELECT COUNT(*) AS rules_count FROM aga_playbook_rules WHERE is_active = 1"
        ).first();
        return jsonResponse({
          ok: true,
          service: "AI Group Action Hub",
          version: "1.0.0",
          d1_connected: true,
          active_playbook_rules: dbCheck?.rules_count ?? 0,
          timestamp_utc: new Date().toISOString(),
        });
      }

      // 2. META FACEBOOK WEBHOOK
      if (path === "/webhook/meta") {
        if (method === "GET") return handleMetaVerify(url, env);
        if (method === "POST") return handleMetaWebhook(request, env, ctx);
      }

      // 3. TELEGRAM BOT COMMAND WEBHOOK
      if (path === "/webhook/telegram" && method === "POST") {
        const secretHeader = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
        if (env.AGA_AUTH_SECRET && secretHeader && secretHeader !== env.AGA_AUTH_SECRET) {
          return jsonResponse({ error: "Invalid Telegram secret token" }, 401);
        }
        return handleTelegramWebhook(request, env, ctx);
      }

      // 4. PROTECTED INTERNAL APIs (/api/*)
      if (path.startsWith("/api/")) {
        if (!isAuthorized(request, env)) {
          return jsonResponse({ error: "Unauthorized" }, 401);
        }
        return await routeInternalApi(request, env, ctx, path, method, url);
      }

      return jsonResponse({ error: "Not Found", path }, 404);
    } catch (err) {
      console.error("Worker unhandled error:", err);
      return jsonResponse({ error: "Internal Server Error", detail: String(err?.message || err) }, 500);
    }
  },

  // CRON TRIGGER: 0 15 * * * (22:00 giờ Việt Nam mỗi ngày)
  async scheduled(event, env, ctx) {
    ctx.waitUntil(runDailyMaintenanceAndDigest(env));
  },
};

/* ============================================================================
 * INTERNAL API ROUTER (CHO GITHUB ACTIONS PHẦN 4-6 & AI 5 PC PHẦN 7)
 * ========================================================================== */

async function routeInternalApi(request, env, ctx, path, method, url) {
  // --- PAGE STATE ---
  if (path === "/api/page-state" && method === "GET") {
    const pageId = url.searchParams.get("page_id") || env.META_PAGE_ID;
    const row = pageId
      ? await env.AGA_DB.prepare("SELECT * FROM aga_page_state WHERE page_id = ?").bind(pageId).first()
      : await env.AGA_DB.prepare("SELECT * FROM aga_page_state ORDER BY updated_at DESC LIMIT 1").first();
    return jsonResponse({ ok: true, data: row || null });
  }

  if (path === "/api/page-state" && (method === "POST" || method === "PATCH")) {
    const body = await request.json();
    const pageId = String(body.page_id || env.META_PAGE_ID || "");
    if (!pageId) return jsonResponse({ error: "Missing page_id" }, 400);

    const existing = await env.AGA_DB.prepare("SELECT * FROM aga_page_state WHERE page_id = ?").bind(pageId).first();
    const followers = body.followers_count !== undefined ? Number(body.followers_count) : (existing?.followers_count ?? 0);
    const stage = body.growth_stage !== undefined ? Number(body.growth_stage) : computeGrowthStage(followers);
    const dailyLimit = body.daily_post_limit !== undefined ? Number(body.daily_post_limit) : (stage === 1 ? 1 : 2);
    const status = body.recommendable_status ?? existing?.recommendable_status ?? "UNKNOWN";
    const healthNotes = body.health_notes ?? existing?.health_notes ?? null;
    const lastCheck = body.last_health_check_at ?? existing?.last_health_check_at ?? null;
    const zeroReach = body.consecutive_zero_reach !== undefined ? Number(body.consecutive_zero_reach) : (existing?.consecutive_zero_reach ?? 0);
    const autopilot = body.autopilot_enabled !== undefined ? Number(body.autopilot_enabled) : (existing?.autopilot_enabled ?? 1);
    const pageName = body.page_name ?? existing?.page_name ?? "Trang Trí Nhà Đẹp";
    const brandKit = body.brand_kit_json !== undefined ? toJsonString(body.brand_kit_json) : (existing?.brand_kit_json ?? null);

    await env.AGA_DB.prepare(`
      INSERT INTO aga_page_state (
        page_id, page_name, followers_count, growth_stage, recommendable_status,
        health_notes, last_health_check_at, consecutive_zero_reach, autopilot_enabled,
        daily_post_limit, brand_kit_json, updated_at
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
      ON CONFLICT(page_id) DO UPDATE SET
        page_name = excluded.page_name,
        followers_count = excluded.followers_count,
        growth_stage = excluded.growth_stage,
        recommendable_status = excluded.recommendable_status,
        health_notes = excluded.health_notes,
        last_health_check_at = excluded.last_health_check_at,
        consecutive_zero_reach = excluded.consecutive_zero_reach,
        autopilot_enabled = excluded.autopilot_enabled,
        daily_post_limit = excluded.daily_post_limit,
        brand_kit_json = excluded.brand_kit_json,
        updated_at = datetime('now')
    `).bind(pageId, pageName, followers, stage, status, healthNotes, lastCheck, zeroReach, autopilot, dailyLimit, brandKit).run();

    // Cảnh báo Tầng 1 nếu sức khỏe trang bất thường
    if (["YELLOW", "RED", "SHADOWBAN"].includes(status)) {
      ctx.waitUntil(sendTelegramAlert(env, "URGENT",
        `🚨 CẢNH BÁO SỨC KHỎE PAGE (${pageName})\n• Trạng thái: ${status}\n• Ghi chú: ${healthNotes || "Không có"}\n• Hệ thống khuyến nghị kiểm tra ngay hoặc gõ /pause để tạm dừng.`
      ));
    }

    return jsonResponse({ ok: true, page_id: pageId, growth_stage: stage, followers_count: followers });
  }

  // --- PLAYBOOK RULES ---
  if (path === "/api/playbook" && method === "GET") {
    const targetAi = url.searchParams.get("target_ai");
    const activeOnly = url.searchParams.get("all") !== "1";
    let sql = "SELECT * FROM aga_playbook_rules WHERE 1=1";
    const binds = [];
    if (activeOnly) sql += " AND is_active = 1";
    if (targetAi && targetAi !== "ALL") {
      sql += " AND (target_ai = 'ALL' OR target_ai = ?)";
      binds.push(targetAi);
    }
    sql += " ORDER BY is_locked_core DESC, confidence_score DESC, id ASC";
    const res = await env.AGA_DB.prepare(sql).bind(...binds).all();
    return jsonResponse({ ok: true, count: res.results.length, data: res.results });
  }

  if (path === "/api/playbook/apply" && method === "POST") {
    const body = await request.json();
    const updates = Array.isArray(body.updates) ? body.updates : [];
    const applied = [];
    const skipped = [];

    for (const u of updates) {
      const action = String(u.action || "").toUpperCase();
      const code = String(u.rule_code || "").trim();
      if (!code) continue;

      const existing = await env.AGA_DB.prepare("SELECT * FROM aga_playbook_rules WHERE rule_code = ?").bind(code).first();

      if (existing && Number(existing.is_locked_core) === 1 && (action === "DEACTIVATE" || action === "UPDATE")) {
        skipped.push({ rule_code: code, reason: "Locked core safety rule cannot be modified" });
        continue;
      }

      if (action === "DEACTIVATE" && existing) {
        await env.AGA_DB.prepare("UPDATE aga_playbook_rules SET is_active = 0, updated_at = datetime('now') WHERE rule_code = ?").bind(code).run();
        applied.push({ rule_code: code, action: "DEACTIVATE" });
      } else if (action === "UPDATE" && existing) {
        await env.AGA_DB.prepare(`
          UPDATE aga_playbook_rules
          SET rule_text = ?, evidence_summary = ?, confidence_score = ?, version = version + 1, is_active = 1, updated_at = datetime('now')
          WHERE rule_code = ?
        `).bind(
          u.rule_text || existing.rule_text,
          u.evidence_summary || existing.evidence_summary,
          Number(u.confidence_score ?? existing.confidence_score),
          code
        ).run();
        applied.push({ rule_code: code, action: "UPDATE" });
      } else if (action === "ADD") {
        const activeCountRow = await env.AGA_DB.prepare("SELECT COUNT(*) AS cnt FROM aga_playbook_rules WHERE is_active = 1").first();
        if ((activeCountRow?.cnt || 0) >= MAX_ACTIVE_PLAYBOOK_RULES && !existing) {
          // Tự động tắt 1 luật không khóa có confidence thấp nhất để nhường chỗ
          await env.AGA_DB.prepare(`
            UPDATE aga_playbook_rules SET is_active = 0, updated_at = datetime('now')
            WHERE id = (
              SELECT id FROM aga_playbook_rules
              WHERE is_active = 1 AND is_locked_core = 0
              ORDER BY confidence_score ASC, updated_at ASC LIMIT 1
            )
          `).run();
        }
        await env.AGA_DB.prepare(`
          INSERT INTO aga_playbook_rules (rule_code, target_ai, category, rule_text, evidence_summary, confidence_score, is_locked_core, is_active)
          VALUES (?, ?, ?, ?, ?, ?, 0, 1)
          ON CONFLICT(rule_code) DO UPDATE SET
            rule_text = excluded.rule_text,
            evidence_summary = excluded.evidence_summary,
            confidence_score = excluded.confidence_score,
            is_active = 1,
            version = aga_playbook_rules.version + 1,
            updated_at = datetime('now')
        `).bind(
          code,
          u.target_ai || "ALL",
          u.category || "HOOK",
          u.rule_text || "",
          u.evidence_summary || "",
          Number(u.confidence_score ?? 0.8)
        ).run();
        applied.push({ rule_code: code, action: "ADD" });
      }
    }
    return jsonResponse({ ok: true, applied, skipped });
  }

  // --- MARKET BRIEFS ---
  if (path === "/api/briefs/stock-count" && method === "GET") {
    const row = await env.AGA_DB.prepare(`
      SELECT
        SUM(CASE WHEN status = 'RAW' AND in_stock = 1 THEN 1 ELSE 0 END) AS raw_count,
        SUM(CASE WHEN status = 'BRIEFED' AND in_stock = 1 THEN 1 ELSE 0 END) AS briefed_count,
        SUM(CASE WHEN status IN ('RAW','BRIEFED') AND in_stock = 1 THEN 1 ELSE 0 END) AS total_ready
      FROM aga_market_briefs
    `).first();
    return jsonResponse({
      ok: true,
      raw_count: row?.raw_count || 0,
      briefed_count: row?.briefed_count || 0,
      total_ready: row?.total_ready || 0,
      min_required: BUFFER_STOCK_MIN_BRIEFS,
      needs_refill: (row?.total_ready || 0) < BUFFER_STOCK_MIN_BRIEFS,
    });
  }

  if (path === "/api/briefs" && method === "GET") {
    const status = url.searchParams.get("status");
    const contentType = url.searchParams.get("content_type");
    const limit = Math.min(Number(url.searchParams.get("limit") || 10), 50);
    let sql = "SELECT * FROM aga_market_briefs WHERE 1=1";
    const binds = [];
    if (status) { sql += " AND status = ?"; binds.push(status); }
    if (contentType) { sql += " AND content_type = ?"; binds.push(contentType); }
    sql += " ORDER BY ai4_score DESC, id ASC LIMIT ?";
    binds.push(limit);
    const res = await env.AGA_DB.prepare(sql).bind(...binds).all();
    return jsonResponse({ ok: true, count: res.results.length, data: res.results });
  }

  if (path === "/api/briefs" && method === "POST") {
    const body = await request.json();
    const items = Array.isArray(body.items) ? body.items : [body];
    const insertedIds = [];
    const skippedDuplicates = [];

    for (const item of items) {
      if (!item.product_name) continue;
      if (item.shopee_item_id) {
        const dup = await env.AGA_DB.prepare(
          "SELECT id FROM aga_market_briefs WHERE shopee_item_id = ? AND status NOT IN ('REJECTED', 'OUT_OF_STOCK') LIMIT 1"
        ).bind(String(item.shopee_item_id)).first();
        if (dup) {
          skippedDuplicates.push({ shopee_item_id: item.shopee_item_id, existing_id: dup.id });
          continue;
        }
      }
      const res = await env.AGA_DB.prepare(`
        INSERT INTO aga_market_briefs (
          source_platform, content_type, product_name, category, shopee_item_id,
          shopee_url, affiliate_url, price_vnd, commission_rate, rating, sold_count,
          in_stock, raw_reviews_json, raw_media_urls_json, competitor_ref_json, status
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      `).bind(
        item.source_platform || "SHOPEE",
        item.content_type || "AFFILIATE",
        item.product_name,
        item.category || "DECOR",
        item.shopee_item_id ? String(item.shopee_item_id) : null,
        item.shopee_url || null,
        item.affiliate_url || null,
        Number(item.price_vnd || 0),
        Number(item.commission_rate || 0),
        Number(item.rating || 0),
        Number(item.sold_count || 0),
        item.in_stock === 0 ? 0 : 1,
        toJsonString(item.raw_reviews_json),
        toJsonString(item.raw_media_urls_json),
        toJsonString(item.competitor_ref_json),
        item.status || "RAW"
      ).run();
      insertedIds.push(res.meta?.last_row_id);
    }
    return jsonResponse({ ok: true, inserted_ids: insertedIds, skipped_duplicates: skippedDuplicates }, 201);
  }

  const briefPatchMatch = path.match(/^\/api\/briefs\/(\d+)$/);
  if (briefPatchMatch && method === "PATCH") {
    const id = Number(briefPatchMatch[1]);
    const body = await request.json();
    const allowed = [
      "content_type", "category", "affiliate_url", "price_vnd", "commission_rate",
      "rating", "sold_count", "in_stock", "raw_reviews_json", "raw_media_urls_json",
      "ai4_pain_points_json", "ai4_angle_brief", "ai4_score", "status", "reject_reason"
    ];
    await dynamicPatch(env.AGA_DB, "aga_market_briefs", "id", id, body, allowed);
    return jsonResponse({ ok: true, id });
  }

  // --- SCRIPTS ---
  if (path === "/api/scripts" && method === "GET") {
    const status = url.searchParams.get("status");
    const pageId = url.searchParams.get("page_id");
    const limit = Math.min(Number(url.searchParams.get("limit") || 10), 50);
    let sql = "SELECT * FROM aga_scripts WHERE 1=1";
    const binds = [];
    if (status) { sql += " AND status = ?"; binds.push(status); }
    if (pageId) { sql += " AND page_id = ?"; binds.push(pageId); }
    sql += " ORDER BY id ASC LIMIT ?";
    binds.push(limit);
    const res = await env.AGA_DB.prepare(sql).bind(...binds).all();
    return jsonResponse({ ok: true, count: res.results.length, data: res.results });
  }

  if (path === "/api/scripts" && method === "POST") {
    const b = await request.json();
    const res = await env.AGA_DB.prepare(`
      INSERT INTO aga_scripts (
        brief_id, page_id, content_type, series_name, title_internal, hook_type,
        is_experiment, experiment_hypothesis, script_json, caption_text, hashtags_text,
        seeding_comments_json, ai1_self_score_json, ai3_critic_json, revision_count, status, veto_reason
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).bind(
      b.brief_id ?? null,
      String(b.page_id || env.META_PAGE_ID || ""),
      b.content_type || "KEO_FOLLOW",
      b.series_name || null,
      b.title_internal || "Untitled Script",
      b.hook_type || null,
      b.is_experiment ? 1 : 0,
      b.experiment_hypothesis || null,
      toJsonString(b.script_json) || "{}",
      b.caption_text || "",
      b.hashtags_text || "",
      toJsonString(b.seeding_comments_json),
      toJsonString(b.ai1_self_score_json),
      toJsonString(b.ai3_critic_json),
      Number(b.revision_count || 0),
      b.status || "DRAFT",
      b.veto_reason || null
    ).run();
    return jsonResponse({ ok: true, id: res.meta?.last_row_id }, 201);
  }

  const scriptPatchMatch = path.match(/^\/api\/scripts\/(\d+)$/);
  if (scriptPatchMatch && method === "PATCH") {
    const id = Number(scriptPatchMatch[1]);
    const body = await request.json();
    const allowed = [
      "title_internal", "hook_type", "script_json", "caption_text", "hashtags_text",
      "seeding_comments_json", "ai1_self_score_json", "ai3_critic_json",
      "revision_count", "status", "veto_reason"
    ];
    await dynamicPatch(env.AGA_DB, "aga_scripts", "id", id, body, allowed);
    return jsonResponse({ ok: true, id });
  }

  // --- VIDEO JOBS ---
  if (path === "/api/video-jobs" && method === "GET") {
    const status = url.searchParams.get("status");
    const pageId = url.searchParams.get("page_id");
    const limit = Math.min(Number(url.searchParams.get("limit") || 10), 50);
    let sql = `
      SELECT vj.*, s.title_internal, s.content_type, s.script_json, s.caption_text, s.hashtags_text,
             s.seeding_comments_json, mb.product_name, mb.raw_media_urls_json, mb.affiliate_url AS brief_affiliate_url
      FROM aga_video_jobs vj
      LEFT JOIN aga_scripts s ON vj.script_id = s.id
      LEFT JOIN aga_market_briefs mb ON vj.brief_id = mb.id
      WHERE 1=1
    `;
    const binds = [];
    if (status) { sql += " AND vj.status = ?"; binds.push(status); }
    if (pageId) { sql += " AND vj.page_id = ?"; binds.push(pageId); }
    sql += " ORDER BY vj.id ASC LIMIT ?";
    binds.push(limit);
    const res = await env.AGA_DB.prepare(sql).bind(...binds).all();
    return jsonResponse({ ok: true, count: res.results.length, data: res.results });
  }

  if (path === "/api/video-jobs" && method === "POST") {
    const b = await request.json();
    const res = await env.AGA_DB.prepare(`
      INSERT INTO aga_video_jobs (
        script_id, brief_id, page_id, tts_engine, affiliate_url, scheduled_at, status
      ) VALUES (?, ?, ?, ?, ?, ?, ?)
    `).bind(
      Number(b.script_id),
      b.brief_id ?? null,
      String(b.page_id || env.META_PAGE_ID || ""),
      b.tts_engine || "edge-tts",
      b.affiliate_url || null,
      b.scheduled_at || null,
      b.status || "QUEUED"
    ).run();
    return jsonResponse({ ok: true, id: res.meta?.last_row_id }, 201);
  }

  const jobPatchMatch = path.match(/^\/api\/video-jobs\/(\d+)$/);
  if (jobPatchMatch && method === "PATCH") {
    const id = Number(jobPatchMatch[1]);
    const body = await request.json();
    const allowed = [
      "scene_tags_json", "tts_timestamps_json", "edit_spec_json", "tts_engine",
      "duration_sec", "visual_qa_status", "visual_qa_notes", "fb_video_id",
      "fb_permalink", "scheduled_at", "published_at", "affiliate_url",
      "affiliate_link_unlocked", "affiliate_comment_id", "status", "error_message", "retry_count"
    ];
    await dynamicPatch(env.AGA_DB, "aga_video_jobs", "id", id, body, allowed);
    return jsonResponse({ ok: true, id });
  }

  // --- PERFORMANCE LOGS ---
  if (path === "/api/performance" && method === "GET") {
    const pageId = url.searchParams.get("page_id") || env.META_PAGE_ID;
    const days = Math.min(Number(url.searchParams.get("days") || 7), 60);
    const res = await env.AGA_DB.prepare(`
      SELECT p.*, s.title_internal, s.hook_type, s.content_type, s.series_name, s.is_experiment, s.experiment_hypothesis
      FROM aga_performance_logs p
      LEFT JOIN aga_scripts s ON p.script_id = s.id
      WHERE p.page_id = ? AND p.recorded_at >= datetime('now', ?)
      ORDER BY p.recorded_at DESC
    `).bind(pageId, `-${days} days`).all();
    return jsonResponse({ ok: true, count: res.results.length, data: res.results });
  }

  if (path === "/api/performance" && method === "POST") {
    const b = await request.json();
    await env.AGA_DB.prepare(`
      INSERT INTO aga_performance_logs (
        video_job_id, script_id, page_id, fb_video_id, checkpoint_window,
        views_total, views_3s, retention_3s_pct, avg_watch_time_sec, completion_rate_pct,
        non_follower_reach_pct, likes_count, comments_count, shares_count,
        new_follows, affiliate_replies_sent, performance_tier, recorded_at
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
      ON CONFLICT(fb_video_id, checkpoint_window) DO UPDATE SET
        views_total = excluded.views_total,
        views_3s = excluded.views_3s,
        retention_3s_pct = excluded.retention_3s_pct,
        avg_watch_time_sec = excluded.avg_watch_time_sec,
        completion_rate_pct = excluded.completion_rate_pct,
        non_follower_reach_pct = excluded.non_follower_reach_pct,
        likes_count = excluded.likes_count,
        comments_count = excluded.comments_count,
        shares_count = excluded.shares_count,
        new_follows = excluded.new_follows,
        affiliate_replies_sent = excluded.affiliate_replies_sent,
        performance_tier = excluded.performance_tier,
        recorded_at = datetime('now')
    `).bind(
      Number(b.video_job_id),
      b.script_id ?? null,
      String(b.page_id || env.META_PAGE_ID || ""),
      String(b.fb_video_id),
      b.checkpoint_window || "48H",
      Number(b.views_total || 0),
      Number(b.views_3s || 0),
      Number(b.retention_3s_pct || 0),
      Number(b.avg_watch_time_sec || 0),
      Number(b.completion_rate_pct || 0),
      Number(b.non_follower_reach_pct || 0),
      Number(b.likes_count || 0),
      Number(b.comments_count || 0),
      Number(b.shares_count || 0),
      Number(b.new_follows || 0),
      Number(b.affiliate_replies_sent || 0),
      b.performance_tier || "PENDING"
    ).run();

    if (b.performance_tier === "VIRAL_SPIKE") {
      ctx.waitUntil(sendTelegramAlert(env, "URGENT",
        `🔥 VIDEO ĐANG CẮN ĐỀ XUẤT MẠNH!\n• Video ID: ${b.fb_video_id}\n• Views (${b.checkpoint_window}): ${b.views_total}\n• Follow mới: +${b.new_follows}\n• Gợi ý: Cân nhắc ra Phần 2 hoặc bơm nhẹ Ads mồi.`
      ));
    } else if (b.performance_tier === "SHADOWBAN_ALERT") {
      ctx.waitUntil(sendTelegramAlert(env, "URGENT",
        `⚠️ NGHI NGỜ BÓP ĐỀ XUẤT NGẦM!\n• Video ID: ${b.fb_video_id}\n• Tỷ lệ người lạ: ${b.non_follower_reach_pct}%\n• Đã tự đặt phiếu việc yêu cầu AI 5 soi Trạng thái trang.`
      ));
      ctx.waitUntil(enqueueAi5TaskIfNotExists(env, "CHECK_PAGE_HEALTH", "AI3", 1, {
        page_id: String(b.page_id || env.META_PAGE_ID || ""),
        reason: "SHADOWBAN_ALERT from performance log",
      }));
    }

    return jsonResponse({ ok: true });
  }

  // --- AI 5 EYE & HAND TASK QUEUE ---
  if (path === "/api/ai5/tasks" && method === "GET") {
    const status = url.searchParams.get("status") || "PENDING";
    const limit = Math.min(Number(url.searchParams.get("limit") || 10), 30);
    const res = await env.AGA_DB.prepare(`
      SELECT * FROM aga_eye_hand_tasks
      WHERE status = ?
      ORDER BY priority ASC, id ASC
      LIMIT ?
    `).bind(status, limit).all();
    return jsonResponse({ ok: true, count: res.results.length, data: res.results });
  }

  if (path === "/api/ai5/tasks" && method === "POST") {
    const b = await request.json();
    if (!b.task_type) return jsonResponse({ error: "Missing task_type" }, 400);
    if (b.dedupe_pending) {
      const id = await enqueueAi5TaskIfNotExists(
        env, b.task_type, b.requested_by || "SYSTEM", Number(b.priority || 5), b.payload_json || {}
      );
      return jsonResponse({ ok: true, id }, 201);
    }
    const res = await env.AGA_DB.prepare(`
      INSERT INTO aga_eye_hand_tasks (task_type, requested_by, priority, payload_json, status)
      VALUES (?, ?, ?, ?, 'PENDING')
    `).bind(b.task_type, b.requested_by || "SYSTEM", Number(b.priority || 5), toJsonString(b.payload_json) || "{}").run();
    return jsonResponse({ ok: true, id: res.meta?.last_row_id }, 201);
  }

  const claimMatch = path.match(/^\/api\/ai5\/tasks\/(\d+)\/claim$/);
  if (claimMatch && method === "POST") {
    const id = Number(claimMatch[1]);
    const res = await env.AGA_DB.prepare(`
      UPDATE aga_eye_hand_tasks
      SET status = 'IN_PROGRESS', started_at = datetime('now')
      WHERE id = ? AND status = 'PENDING'
    `).bind(id).run();
    return jsonResponse({ ok: true, claimed: (res.meta?.changes || 0) > 0, id });
  }

  const completeMatch = path.match(/^\/api\/ai5\/tasks\/(\d+)\/complete$/);
  if (completeMatch && method === "POST") {
    const id = Number(completeMatch[1]);
    const b = await request.json();
    const newStatus = b.status || "DONE";
    await env.AGA_DB.prepare(`
      UPDATE aga_eye_hand_tasks
      SET status = ?, result_json = ?, screenshot_note = ?, error_message = ?,
          retry_count = COALESCE(?, retry_count), completed_at = datetime('now')
      WHERE id = ?
    `).bind(
      newStatus,
      toJsonString(b.result_json),
      b.screenshot_note || null,
      b.error_message || null,
      b.retry_count ?? null,
      id
    ).run();

    if (newStatus === "NEEDS_HUMAN" || newStatus === "FAILED") {
      ctx.waitUntil(sendTelegramAlert(env, "URGENT",
        `🆘 AI 5 CẦN HỖ TRỢ (Task #${id})\n• Trạng thái: ${newStatus}\n• Ghi chú: ${b.screenshot_note || b.error_message || "Gặp Captcha/Checkpoint hoặc lỗi thao tác."}`
      ));
    }
    return jsonResponse({ ok: true, id, status: newStatus });
  }

  // --- TELEGRAM NOTIFY API ---
  if (path === "/api/telegram/notify" && method === "POST") {
    const b = await request.json();
    const ok = await sendTelegramAlert(env, b.tier || "DAILY", b.message || "");
    return jsonResponse({ ok });
  }

  return jsonResponse({ error: "API route not found", path, method }, 404);
}

/* ============================================================================
 * META FACEBOOK WEBHOOK + AI 3 AUTO REPLY & SAFE AFFILIATE LINKING
 * ========================================================================== */

function handleMetaVerify(url, env) {
  const mode = url.searchParams.get("hub.mode");
  const token = url.searchParams.get("hub.verify_token");
  const challenge = url.searchParams.get("hub.challenge");
  if (mode === "subscribe" && token && token === env.META_VERIFY_TOKEN) {
    return new Response(challenge || "OK", { status: 200 });
  }
  return new Response("Forbidden", { status: 403 });
}

async function handleMetaWebhook(request, env, ctx) {
  const rawBody = await request.text();

  // Xác thực chữ ký bảo mật X-Hub-Signature-256 nếu đã cài META_APP_SECRET
  if (env.META_APP_SECRET) {
    const sig = request.headers.get("X-Hub-Signature-256") || "";
    const valid = await verifyMetaSignature(rawBody, sig, env.META_APP_SECRET);
    if (!valid) {
      return new Response("Invalid Signature", { status: 401 });
    }
  }

  let payload;
  try {
    payload = JSON.parse(rawBody);
  } catch {
    return new Response("Bad Request", { status: 400 });
  }

  if (payload.object === "page" && Array.isArray(payload.entry)) {
    ctx.waitUntil(processMetaEntries(payload.entry, env));
  }
  // Trả 200 ngay cho Meta để tránh timeout retry
  return new Response("EVENT_RECEIVED", { status: 200 });
}

async function processMetaEntries(entries, env) {
  for (const entry of entries) {
    const pageId = String(entry.id || env.META_PAGE_ID || "");
    const changes = Array.isArray(entry.changes) ? entry.changes : [];
    for (const ch of changes) {
      if (ch.field !== "feed") continue;
      const val = ch.value || {};
      if (val.item !== "comment" || val.verb !== "add") continue;
      await handleIncomingComment(pageId, val, env);
    }
  }
}

async function handleIncomingComment(pageId, val, env) {
  const commentId = String(val.comment_id || "");
  const senderId = String(val.from?.id || "");
  const senderName = String(val.from?.name || "Bạn");
  const message = String(val.message || "").trim();
  const postId = String(val.post_id || "");
  const videoId = String(val.video_id || (postId.includes("_") ? postId.split("_")[1] : postId));

  // Bỏ qua bình luận trống hoặc của chính Page
  if (!commentId || !message || senderId === pageId) return;

  // 1. Chống xử lý trùng
  const exists = await env.AGA_DB.prepare("SELECT comment_id FROM aga_comment_logs WHERE comment_id = ?").bind(commentId).first();
  if (exists) return;

  // 2. Kiểm tra trạng thái Page & Autopilot
  const pageState = await env.AGA_DB.prepare("SELECT * FROM aga_page_state WHERE page_id = ?").bind(pageId).first();
  if (pageState && Number(pageState.autopilot_enabled) === 0) return;
  const growthStage = Number(pageState?.growth_stage || 1);

  // 3. Giới hạn tần suất trả lời tối đa 25/giờ để giữ Page sạch
  const hourCount = await env.AGA_DB.prepare(
    "SELECT COUNT(*) AS cnt FROM aga_comment_logs WHERE page_id = ? AND status = 'REPLIED' AND created_at >= datetime('now', '-1 hour')"
  ).bind(pageId).first();
  if ((hourCount?.cnt || 0) >= MAX_AUTO_REPLIES_PER_HOUR) return;

  // 4. Tìm video tương ứng để biết KEO_FOLLOW hay AFFILIATE & lấy affiliate_url
  const videoJob = await env.AGA_DB.prepare(`
    SELECT vj.id, vj.fb_video_id, vj.affiliate_url, vj.affiliate_link_unlocked,
           s.content_type, s.title_internal, mb.product_name
    FROM aga_video_jobs vj
    LEFT JOIN aga_scripts s ON vj.script_id = s.id
    LEFT JOIN aga_market_briefs mb ON vj.brief_id = mb.id
    WHERE vj.fb_video_id = ? OR vj.fb_video_id = ?
    ORDER BY vj.id DESC LIMIT 1
  `).bind(videoId, postId).first();

  const contentType = videoJob?.content_type || "KEO_FOLLOW";
  const affiliateUrl = (contentType === "AFFILIATE" && videoJob?.affiliate_url) ? videoJob.affiliate_url : "";
  const linkUnlocked = Number(videoJob?.affiliate_link_unlocked || 0) === 1;

  // 5. Gọi AI 3 (Gemini xoay vòng key) phân loại & viết câu trả lời tự nhiên
  const aiResult = await runAi3ReplyComment(env, {
    pageName: pageState?.page_name || "Trang Trí Nhà Đẹp",
    growthStage,
    contentType,
    productName: videoJob?.product_name || videoJob?.title_internal || "nội dung decor & cây cảnh",
    affiliateUrl,
    linkUnlocked,
    senderName,
    commentText: message,
  });

  if (!aiResult || aiResult.should_reply === false || aiResult.intent_detected === "SPAM") {
    await env.AGA_DB.prepare(`
      INSERT OR IGNORE INTO aga_comment_logs (comment_id, page_id, fb_video_id, sender_name, comment_text, intent_detected, reply_text, included_affiliate_link, status)
      VALUES (?, ?, ?, ?, ?, ?, NULL, 0, 'SKIPPED')
    `).bind(commentId, pageId, videoId, senderName, message, aiResult?.intent_detected || "SPAM").run();
    return;
  }

  // 6. Hàng rào an toàn cứng phía Code (chống AI lỡ tay thả link sai luật)
  const canAttachLink = Boolean(
    affiliateUrl &&
    contentType === "AFFILIATE" &&
    (aiResult.intent_detected === "ASK_LINK" || (growthStage >= 2 && linkUnlocked))
  );

  let finalReply = String(aiResult.reply_text || "").trim();
  let includedLink = false;

  if (!canAttachLink) {
    // Gỡ sạch mọi URL nếu chưa đủ điều kiện an toàn
    finalReply = finalReply.replace(/https?:\/\/\S+/gi, "").trim();
  } else if (aiResult.include_affiliate_link && affiliateUrl) {
    if (!finalReply.includes(affiliateUrl)) {
      finalReply = `${finalReply}\n${affiliateUrl}`.trim();
    }
    includedLink = true;
  }

  if (!finalReply) return;

  // 7. Gửi trả lời lên Facebook Graph API
  const postRes = await postFacebookCommentReply(commentId, finalReply, env.META_PAGE_ACCESS_TOKEN);
  const status = postRes.ok ? "REPLIED" : "FAILED";

  await env.AGA_DB.prepare(`
    INSERT OR IGNORE INTO aga_comment_logs (comment_id, page_id, fb_video_id, sender_name, comment_text, intent_detected, reply_text, included_affiliate_link, status)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
  `).bind(commentId, pageId, videoId, senderName, message, aiResult.intent_detected || "GENERAL", finalReply, includedLink ? 1 : 0, status).run();

  if (!postRes.ok) {
    await sendTelegramAlert(env, "URGENT", `⚠️ Lỗi trả lời bình luận Facebook (${commentId}): ${postRes.error}`);
  }
}

async function runAi3ReplyComment(env, ctxData) {
  const systemPrompt = [
    `VAI TRÒ: Bạn là quản trị viên thân thiện, am hiểu bàn ghế, decor và cây cảnh của Fanpage '${ctxData.pageName}'.`,
    "CHỈ TRẢ VỀ 1 ĐỐI TƯỢNG JSON THUẦN, không bọc markdown.",
    "PHÂN LOẠI intent_detected: ASK_LINK | ASK_INFO | GENERAL | SPAM.",
    "QUY TẮC AN TOÀN LINK:",
    "- Nếu content_type = KEO_FOLLOW hoặc affiliate_url rỗng: BẮT BUỘC include_affiliate_link = false và KHÔNG chứa link.",
    "- Chỉ đặt include_affiliate_link = true khi content_type = AFFILIATE, có affiliate_url và (intent_detected = ASK_LINK hoặc growth_stage >= 2 và link_unlocked = true).",
    "- Nếu intent_detected = SPAM -> should_reply = false.",
    "Trả lời tự nhiên 1-2 câu tiếng Việt gần gũi, đúng trọng tâm câu hỏi khách.",
    'JSON SCHEMA: {"intent_detected":"ASK_LINK|ASK_INFO|GENERAL|SPAM","should_reply":true,"include_affiliate_link":false,"reply_text":"..."}'
  ].join("\n");

  const userPrompt = JSON.stringify({
    growth_stage: ctxData.growthStage,
    content_type: ctxData.contentType,
    product_or_topic: ctxData.productName,
    affiliate_url: ctxData.affiliateUrl,
    link_unlocked: ctxData.linkUnlocked,
    sender_name: ctxData.senderName,
    comment_text: ctxData.commentText,
  });

  const rawText = await callGeminiWithRotation(env, systemPrompt, userPrompt, 0.55);
  return safeParseJson(rawText);
}

async function postFacebookCommentReply(commentId, message, pageAccessToken) {
  if (!pageAccessToken) return { ok: false, error: "Missing META_PAGE_ACCESS_TOKEN" };
  try {
    const endpoint = `https://graph.facebook.com/${GRAPH_API_VERSION}/${encodeURIComponent(commentId)}/comments`;
    const form = new URLSearchParams();
    form.set("message", message);
    form.set("access_token", pageAccessToken);
    const resp = await fetch(endpoint, { method: "POST", body: form });
    const data = await resp.json();
    if (!resp.ok || data.error) {
      return { ok: false, error: data.error?.message || `HTTP ${resp.status}` };
    }
    return { ok: true, id: data.id };
  } catch (e) {
    return { ok: false, error: String(e?.message || e) };
  }
}

/* ============================================================================
 * TELEGRAM BOT COMMANDS & 3-TIER REPORTING + DAILY CRON
 * ========================================================================== */

async function handleTelegramWebhook(request, env, ctx) {
  let update;
  try {
    update = await request.json();
  } catch {
    return jsonResponse({ ok: true });
  }
  const msg = update?.message;
  if (!msg || !msg.text) return jsonResponse({ ok: true });

  const chatId = String(msg.chat?.id || "");
  if (env.TELEGRAM_CHAT_ID && chatId !== String(env.TELEGRAM_CHAT_ID)) {
    return jsonResponse({ ok: true });
  }

  const cmd = msg.text.trim().split(/\s+/)[0].toLowerCase().replace(/@\w+$/, "");
  const pageId = env.META_PAGE_ID || "";

  if (cmd === "/status") {
    ctx.waitUntil(sendStatusSnapshot(env, pageId));
  } else if (cmd === "/pause") {
    await env.AGA_DB.prepare("UPDATE aga_page_state SET autopilot_enabled = 0, updated_at = datetime('now') WHERE page_id = ?").bind(pageId).run();
    ctx.waitUntil(sendTelegramAlert(env, "URGENT", "⏸️ ĐÃ TẠM DỪNG AUTOPILOT theo lệnh /pause. Gõ /resume khi muốn chạy lại."));
  } else if (cmd === "/resume") {
    await env.AGA_DB.prepare("UPDATE aga_page_state SET autopilot_enabled = 1, updated_at = datetime('now') WHERE page_id = ?").bind(pageId).run();
    ctx.waitUntil(sendTelegramAlert(env, "DAILY", "▶️ ĐÃ BẬT LẠI AUTOPILOT. Hệ thống tiếp tục vận hành theo lịch."));
  } else if (cmd === "/checkhealth") {
    const id = await enqueueAi5TaskIfNotExists(env, "CHECK_PAGE_HEALTH", "SYSTEM", 1, { page_id: pageId, reason: "Owner requested via Telegram" });
    ctx.waitUntil(sendTelegramAlert(env, "DAILY", `🩺 Đã tạo phiếu việc kiểm tra Đề xuất trang (Task #${id}). AI 5 sẽ chạy ngay lần mở PC tới.`));
  } else if (cmd === "/refill") {
    const id = await enqueueAi5TaskIfNotExists(env, "SCAN_SHOPEE_PRODUCTS", "SYSTEM", 2, { target_count: 15, reason: "Owner requested via Telegram" });
    ctx.waitUntil(sendTelegramAlert(env, "DAILY", `📦 Đã tạo phiếu việc gom kho đệm 15 sản phẩm Shopee (Task #${id}) cho AI 5.`));
  } else if (cmd === "/help" || cmd === "/start") {
    ctx.waitUntil(sendTelegramAlert(env, "DAILY",
      "🤖 Lệnh điều khiển AI Group Action:\n• /status — Xem nhanh sức khỏe & kho đệm\n• /pause — Tạm dừng chạy tự động\n• /resume — Mở lại chạy tự động\n• /checkhealth — Gọi AI 5 soi Đề xuất trang\n• /refill — Gọi AI 5 nạp thêm kho Shopee"
    ));
  }
  return jsonResponse({ ok: true });
}

async function runDailyMaintenanceAndDigest(env) {
  const page = await env.AGA_DB.prepare("SELECT * FROM aga_page_state ORDER BY updated_at DESC LIMIT 1").first();
  const pageId = page?.page_id || env.META_PAGE_ID || "";

  const stock = await env.AGA_DB.prepare(
    "SELECT COUNT(*) AS cnt FROM aga_market_briefs WHERE status IN ('RAW','BRIEFED') AND in_stock = 1"
  ).first();
  const todayPublished = await env.AGA_DB.prepare(
    "SELECT COUNT(*) AS cnt FROM aga_video_jobs WHERE status = 'PUBLISHED' AND published_at >= datetime('now', '-24 hours')"
  ).first();
  const todayFailed = await env.AGA_DB.prepare(
    "SELECT COUNT(*) AS cnt FROM aga_video_jobs WHERE status = 'FAILED' AND updated_at >= datetime('now', '-24 hours')"
  ).first();
  const todayComments = await env.AGA_DB.prepare(`
    SELECT
      COUNT(*) AS total_replied,
      SUM(CASE WHEN included_affiliate_link = 1 THEN 1 ELSE 0 END) AS with_link
    FROM aga_comment_logs
    WHERE status = 'REPLIED' AND created_at >= datetime('now', '-24 hours')
  `).first();
  const pendingAi5 = await env.AGA_DB.prepare(
    "SELECT COUNT(*) AS cnt FROM aga_eye_hand_tasks WHERE status = 'PENDING'"
  ).first();

  const readyCount = stock?.cnt || 0;
  let refillNote = "";
  if (readyCount < BUFFER_STOCK_MIN_BRIEFS) {
    await enqueueAi5TaskIfNotExists(env, "SCAN_SHOPEE_PRODUCTS", "SYSTEM", 3, {
      target_count: BUFFER_STOCK_MIN_BRIEFS - readyCount + 5,
      reason: "Auto buffer refill (<15 briefs)",
    });
    refillNote = "\n• 📦 Kho đệm thấp: Đã đặt sẵn phiếu gom hàng cho AI 5 khi mở PC.";
  }

  // Nếu quá 3 ngày chưa kiểm tra Đề xuất trang -> đặt phiếu cho AI 5
  const needsHealthCheck = !page?.last_health_check_at ||
    (Date.now() - Date.parse(page.last_health_check_at + "Z")) > 3 * 24 * 3600 * 1000;
  if (needsHealthCheck && pageId) {
    await enqueueAi5TaskIfNotExists(env, "CHECK_PAGE_HEALTH", "AI3", 4, {
      page_id: pageId,
      reason: "Periodic 3-day health check",
    });
  }

  const msg = [
    `📊 BÁO CÁO NGÀY — ${page?.page_name || "AI Group Action"}`,
    `• Chế độ: ${page?.autopilot_enabled ? "🟢 Autopilot BẬT" : "⏸️ ĐANG TẠM DỪNG"} | Giai đoạn ${page?.growth_stage || 1} (${page?.followers_count || 0} follow)`,
    `• Sức khỏe Page: ${page?.recommendable_status || "UNKNOWN"}`,
    `• Reels 24h qua: ${todayPublished?.cnt || 0} đã đăng | ${todayFailed?.cnt || 0} lỗi`,
    `• Bình luận AI 3 trả lời: ${todayComments?.total_replied || 0} (kèm link Shopee: ${todayComments?.with_link || 0})`,
    `• Kho đệm nguyên liệu: ${readyCount} sản phẩm | Phiếu chờ AI 5: ${pendingAi5?.cnt || 0}${refillNote}`,
  ].join("\n");

  await sendTelegramAlert(env, "DAILY", msg);
}

async function sendStatusSnapshot(env, pageId) {
  const page = pageId
    ? await env.AGA_DB.prepare("SELECT * FROM aga_page_state WHERE page_id = ?").bind(pageId).first()
    : await env.AGA_DB.prepare("SELECT * FROM aga_page_state LIMIT 1").first();
  const stock = await env.AGA_DB.prepare("SELECT COUNT(*) AS cnt FROM aga_market_briefs WHERE status IN ('RAW','BRIEFED') AND in_stock = 1").first();
  const queued = await env.AGA_DB.prepare("SELECT COUNT(*) AS cnt FROM aga_video_jobs WHERE status IN ('QUEUED','RENDERED')").first();
  const ai5Pending = await env.AGA_DB.prepare("SELECT COUNT(*) AS cnt FROM aga_eye_hand_tasks WHERE status = 'PENDING'").first();
  const rules = await env.AGA_DB.prepare("SELECT COUNT(*) AS cnt FROM aga_playbook_rules WHERE is_active = 1").first();

  const text = [
    `🔎 TRẠNG THÁI HIỆN TẠI — ${page?.page_name || "Trang Trí Nhà Đẹp"}`,
    `• Autopilot: ${page?.autopilot_enabled ? "🟢 ĐANG BẬT" : "⏸️ TẠM DỪNG"}`,
    `• Follow: ${page?.followers_count || 0} (Giai đoạn ${page?.growth_stage || 1})`,
    `• Sức khỏe Page: ${page?.recommendable_status || "UNKNOWN"}`,
    `• Kho đệm nguyên liệu: ${stock?.cnt || 0} sản phẩm`,
    `• Video đang chờ dựng/đăng: ${queued?.cnt || 0}`,
    `• Phiếu việc chờ AI 5 (PC): ${ai5Pending?.cnt || 0}`,
    `• Playbook đang kích hoạt: ${rules?.cnt || 0}/20 luật`,
  ].join("\n");

  await sendTelegramAlert(env, "DAILY", text);
}

async function sendTelegramAlert(env, tier, message) {
  if (!env.TELEGRAM_BOT_TOKEN || !env.TELEGRAM_CHAT_ID || !message) return false;
  const prefixMap = {
    URGENT: "🔴 [TẦNG 1 - KHẨN]",
    DAILY: "🟢 [TẦNG 2 - NHỊP NGÀY]",
    WEEKLY: "🔵 [TẦNG 3 - CHIẾN LƯỢC TUẦN]",
  };
  const prefix = prefixMap[String(tier).toUpperCase()] || "ℹ️ [AGA]";
  const fullText = `${prefix}\n${message}`.slice(0, 4000);
  try {
    const resp = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: env.TELEGRAM_CHAT_ID,
        text: fullText,
        disable_web_page_preview: true,
      }),
    });
    return resp.ok;
  } catch (e) {
    console.error("Telegram send error:", e);
    return false;
  }
}

/* ============================================================================
 * GEMINI MULTI-KEY ROTATION & HELPERS
 * ========================================================================== */

async function callGeminiWithRotation(env, systemPrompt, userPrompt, temperature = 0.4) {
  const keys = String(env.GEMINI_API_KEYS || "").split(",").map((k) => k.trim()).filter(Boolean);
  if (!keys.length) return null;

  // Xoay điểm bắt đầu ngẫu nhiên để phân tải đều giữa các key miễn phí
  const startIdx = Math.floor(Math.random() * keys.length);

  for (const model of GEMINI_MODELS) {
    for (let i = 0; i < keys.length; i++) {
      const apiKey = keys[(startIdx + i) % keys.length];
      try {
        const endpoint = `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${encodeURIComponent(apiKey)}`;
        const resp = await fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            systemInstruction: { parts: [{ text: systemPrompt }] },
            contents: [{ role: "user", parts: [{ text: userPrompt }] }],
            generationConfig: {
              temperature,
              responseMimeType: "application/json",
            },
          }),
        });
        if (resp.status === 429 || resp.status === 403) continue; // Thử key kế tiếp
        if (resp.status === 404) break; // Chuyển model dự phòng
        if (!resp.ok) continue;
        const data = await resp.json();
        const text = data?.candidates?.[0]?.content?.parts?.[0]?.text;
        if (text) return text;
      } catch {
        continue;
      }
    }
  }
  return null;
}

async function enqueueAi5TaskIfNotExists(env, taskType, requestedBy, priority, payloadObj) {
  const existing = await env.AGA_DB.prepare(
    "SELECT id FROM aga_eye_hand_tasks WHERE task_type = ? AND status IN ('PENDING','IN_PROGRESS') LIMIT 1"
  ).bind(taskType).first();
  if (existing) return existing.id;

  const res = await env.AGA_DB.prepare(`
    INSERT INTO aga_eye_hand_tasks (task_type, requested_by, priority, payload_json, status)
    VALUES (?, ?, ?, ?, 'PENDING')
  `).bind(taskType, requestedBy, priority, toJsonString(payloadObj) || "{}").run();
  return res.meta?.last_row_id;
}

async function dynamicPatch(db, table, idCol, idVal, body, allowedCols) {
  const sets = [];
  const binds = [];
  for (const col of allowedCols) {
    if (body[col] !== undefined) {
      sets.push(`${col} = ?`);
      binds.push(col.endsWith("_json") ? toJsonString(body[col]) : body[col]);
    }
  }
  if (!sets.length) return;
  sets.push("updated_at = datetime('now')");
  binds.push(idVal);
  await db.prepare(`UPDATE ${table} SET ${sets.join(", ")} WHERE ${idCol} = ?`).bind(...binds).run();
}

async function verifyMetaSignature(rawBody, signatureHeader, appSecret) {
  if (!signatureHeader.startsWith("sha256=")) return false;
  const expectedHex = signatureHeader.slice(7).toLowerCase();
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(appSecret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sigBuf = await crypto.subtle.sign("HMAC", key, enc.encode(rawBody));
  const computedHex = [...new Uint8Array(sigBuf)].map((b) => b.toString(16).padStart(2, "0")).join("");
  return computedHex === expectedHex;
}

function isAuthorized(request, env) {
  if (!env.AGA_AUTH_SECRET) return false;
  const auth = request.headers.get("Authorization") || "";
  const headerKey = request.headers.get("X-AGA-Secret") || "";
  return auth === `Bearer ${env.AGA_AUTH_SECRET}` || headerKey === env.AGA_AUTH_SECRET;
}

function computeGrowthStage(followers) {
  if (followers >= 10000) return 3;
  if (followers >= 2000) return 2;
  return 1;
}

function toJsonString(val) {
  if (val === undefined || val === null) return null;
  return typeof val === "string" ? val : JSON.stringify(val);
}

function safeParseJson(text) {
  if (!text) return null;
  try {
    const cleaned = text.replace(/^```json\s*/i, "").replace(/^```\s*/i, "").replace(/```$/i, "").trim();
    return JSON.parse(cleaned);
  } catch {
    return null;
  }
}

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET,POST,PATCH,OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type,Authorization,X-AGA-Secret",
    },
  });
}
