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

    if (url.pathname === "/api/news" && request.method === "GET") {
      if (!hasBearer(request, env.EAGLEEYE_DASHBOARD_TOKEN)) {
        return response({ error: "Unauthorized" }, 401);
      }
      const limit = Math.min(Math.max(Number(url.searchParams.get("limit") || 50), 1), 100);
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
        ON CONFLICT(canonical_url) DO UPDATE SET\n          company_names_json = excluded.company_names_json,\n          symbols_json = excluded.symbols_json,\n          sectors_json = excluded.sectors_json,\n          event_type = excluded.event_type,\n          verification_status = excluded.verification_status,\n          market_impact = excluded.market_impact`);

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
