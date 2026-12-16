const ALLOWED_ORIGIN = "https://pranavv8273.github.io";

function response(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
      "Vary": "Origin",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type, Authorization"
    }
  });
}

function hasBearer(request, expected) {
  const supplied = request.headers.get("Authorization") || "";
  return Boolean(expected && supplied === `Bearer ${expected}`);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
          "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
          "Access-Control-Allow-Headers": "Content-Type, Authorization",
          "Access-Control-Max-Age": "86400"
        }
      });
    }

    if (url.pathname === "/") {
      return new Response(`<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>EagleEye API</title><style>body{font:16px system-ui;background:#0b1220;color:#e5e7eb;padding:28px;max-width:650px;margin:auto}a{color:#7dd3fc;display:block;padding:12px 0}p{color:#9ca3af}</style></head><body><h1>EagleEye AI</h1><p>Private advisory backend</p><a href="/health">Check API health</a><a href="/db-check">Check database connection</a><p>Authenticated data endpoints are not exposed on this page.</p></body></html>`, {
        headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" }
      });
    }

    if (url.pathname === "/health" && request.method === "GET") {
      return response({ service: "EagleEye AI", status: "online", mode: "advisory" });
    }

    if (url.pathname === "/db-check" && request.method === "GET") {
      try {
        const row = await env.DB.prepare("SELECT 1 AS ok").first();
        return response({ service: "EagleEye AI", database: row?.ok === 1 ? "connected" : "error" });
      } catch {
        return response({ service: "EagleEye AI", database: "connection failed" }, 500);
      }
    }


    if (url.pathname === "/api/prices" && request.method === "GET") {
      if (!hasBearer(request, env.EAGLEEYE_DASHBOARD_TOKEN)) {
        return response({ error: "Unauthorized" }, 401);
      }
      const symbols = [...new Set((url.searchParams.get("symbols") || "").split(",")
        .map(value => value.trim().toUpperCase())
        .filter(value => /^[A-Z0-9&.-]{1,30}$/.test(value)))].slice(0, 31);
      if (!symbols.length) return response({ error: "Provide at least one valid symbol" }, 400);
      try {
        const placeholders = symbols.map(() => "?").join(",");
        const sql = "SELECT symbol, trading_date, open, high, low, close, adjusted_close, volume, provider, retrieved_at FROM price_bars WHERE symbol IN (" + placeholders + ") ORDER BY symbol ASC, trading_date ASC LIMIT 6000";
        const result = await env.DB.prepare(sql).bind(...symbols).all();
        return response({ items: result.results || [], count: (result.results || []).length });
      } catch {
        return response({ error: "Price database query failed" }, 500);
      }
    }

    if (url.pathname === "/api/prices" && request.method === "POST") {
      if (!hasBearer(request, env.EAGLEEYE_TOKEN)) {
        return response({ error: "Unauthorized" }, 401);
      }
      let body;
      try { body = await request.json(); }
      catch { return response({ error: "Invalid JSON" }, 400); }
      const items = Array.isArray(body?.items) ? body.items : [];
      if (items.length < 1 || items.length > 100) {
        return response({ error: "Send between 1 and 100 price bars per request" }, 400);
      }
      const insert = env.DB.prepare("INSERT INTO price_bars (symbol, trading_date, open, high, low, close, adjusted_close, volume, provider, retrieved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(symbol, trading_date) DO UPDATE SET open = excluded.open, high = excluded.high, low = excluded.low, close = excluded.close, adjusted_close = excluded.adjusted_close, volume = excluded.volume, provider = excluded.provider, retrieved_at = excluded.retrieved_at");
      try {
        const statements = items.map(item => {
          const symbol = String(item?.symbol || "").trim().toUpperCase();
          const day = String(item?.trading_date || "");
          const close = Number(item?.close);
          const adjusted = item?.adjusted_close == null ? close : Number(item.adjusted_close);
          if (!/^[A-Z0-9&.-]{1,30}$/.test(symbol) ||
              !/^\d{4}-\d{2}-\d{2}$/.test(day) ||
              new Date(day + "T00:00:00Z").toISOString().slice(0, 10) !== day ||
              !Number.isFinite(close) || close <= 0 ||
              !Number.isFinite(adjusted) || adjusted <= 0) {
            throw new Error("Each price bar needs a valid symbol, date and positive close");
          }
          const optionalNumber = value => value == null ? null : Number.isFinite(Number(value)) ? Number(value) : null;
          const volume = item.volume == null ? null : Number(item.volume);
          if (volume != null && (!Number.isFinite(volume) || volume < 0)) {
            throw new Error("Price volume must be a non-negative number");
          }
          return insert.bind(symbol, day, optionalNumber(item.open), optionalNumber(item.high),
            optionalNumber(item.low), close, adjusted, volume == null ? null : Math.floor(volume),
            String(item.provider || "unknown").slice(0, 100),
            String(item.retrieved_at || new Date().toISOString()));
        });
        const results = await env.DB.batch(statements);
        const inserted = results.reduce((n, result) => n + (result.meta?.changes || 0), 0);
        return response({ received: items.length, inserted, duplicates: Math.max(0, items.length - inserted) });
      } catch (error) {
        return response({ error: error.message || "Unable to store price batch" }, 400);
      }
    }

    if (url.pathname === "/api/news" && request.method === "GET") {
      if (!hasBearer(request, env.EAGLEEYE_DASHBOARD_TOKEN) && !hasBearer(request, env.EAGLEEYE_TOKEN)) {
        return response({ error: "Unauthorized" }, 401);
      }
      const limit = Math.min(Math.max(Number(url.searchParams.get("limit") || 50), 1), 500);
      try {
        const result = await env.DB.prepare(
          "SELECT id, headline, source_name, source_url, published_at, collected_at, company_names_json, symbols_json, sectors_json, event_type, verification_status, market_impact FROM news_items ORDER BY COALESCE(published_at, collected_at) DESC LIMIT ?"
        ).bind(limit).all();
        return response({ items: result.results || [], count: (result.results || []).length });
      } catch {
        return response({ error: "Database query failed" }, 500);
      }
    }

    if (url.pathname === "/api/news" && request.method === "POST") {
      if (!hasBearer(request, env.EAGLEEYE_TOKEN)) {
        return response({ error: "Unauthorized" }, 401);
      }
      let body;
      try {
        body = await request.json();
      } catch {
        return response({ error: "Invalid JSON" }, 400);
      }
      const items = Array.isArray(body?.items) ? body.items : [];
      if (items.length < 1 || items.length > 100) {
        return response({ error: "Send between 1 and 100 news items per request" }, 400);
      }

      const insert = env.DB.prepare(`INSERT INTO news_items
        (id, headline, source_name, source_url, canonical_url, published_at, discovered_at, collected_at, company_names_json, symbols_json, sectors_json, event_type, verification_status, market_impact, provider)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(canonical_url) DO UPDATE SET
          company_names_json = excluded.company_names_json,
          symbols_json = excluded.symbols_json,
          sectors_json = excluded.sectors_json,
          event_type = excluded.event_type,
          verification_status = excluded.verification_status,
          market_impact = excluded.market_impact`);

      try {
        const statements = items.map(item => {
          if (!item || typeof item.headline !== "string" || !item.headline.trim() ||
              typeof item.source_url !== "string" || !item.source_url.startsWith("https://") ||
              typeof item.canonical_url !== "string" || !item.canonical_url.startsWith("https://")) {
            throw new Error("Each item needs a headline and HTTPS source/canonical URLs");
          }
          const json = value => JSON.stringify(Array.isArray(value) ? value : []);
          return insert.bind(
            String(item.id || crypto.randomUUID()),
            item.headline.slice(0, 1000),
            String(item.source_name || "Unknown").slice(0, 200),
            item.source_url,
            item.canonical_url,
            item.published_at || null,
            item.discovered_at || null,
            item.collected_at || new Date().toISOString(),
            json(item.company_names),
            json(item.symbols),
            json(item.sectors),
            String(item.event_type || "unclassified"),
            String(item.verification_status || "discovery_only"),
            String(item.market_impact || "not_assessed"),
            String(item.provider || "unknown")
          );
        });
        const results = await env.DB.batch(statements);
        const inserted = results.reduce((n, result) => n + (result.meta?.changes || 0), 0);
        return response({ received: items.length, inserted, duplicates: items.length - inserted });
      } catch (error) {
        return response({ error: error.message || "Unable to store news batch" }, 400);
      }
    }

    return response({ error: "Endpoint not found" }, 404);
  }
};
