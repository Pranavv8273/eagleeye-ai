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


function istParts(value) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23"
  }).formatToParts(new Date(value));
  const get = type => parts.find(part => part.type === type)?.value || "";
  return { date: get("year") + "-" + get("month") + "-" + get("day"),
    minutes: Number(get("hour")) * 60 + Number(get("minute")) };
}

function assessEvidence(item, barsBySymbol, niftyBars) {
  const symbols = (() => { try { const x = JSON.parse(item.symbols_json || "[]"); return Array.isArray(x) ? x : []; } catch { return []; } })();
  const event = String(item.event_type || "unclassified");
  const source = String(item.verification_status || "unverified");
  const materialEvents = new Set(["quarterly_results","order_or_contract","regulatory_action","fundraising_or_debt","merger_or_acquisition","promoter_or_insider_activity","dividend_or_corporate_action","management_change","operational_disruption","guidance_or_outlook"]);
  let score = 0;
  const reasons = [];
  if (source === "primary_source") { score += 25; reasons.push("Source URL is on an exchange/regulator domain (+25)"); }
  else if (source === "secondary_only") { score += 10; reasons.push("Secondary source only (+10)"); }
  if (symbols.length) { score += 20; reasons.push("Listed-company symbol mapped (+20)"); }
  if (materialEvents.has(event)) { score += 25; reasons.push("Potentially material corporate/regulatory event category (+25)"); }
  else if (event !== "unclassified") { score += 10; reasons.push("Classified event category (+10)"); }
  const published = Date.parse(item.published_at || "");
  const ageHours = Number.isFinite(published) ? (Date.now() - published) / 3600000 : Infinity;
  if (ageHours >= 0 && ageHours <= 24) { score += 15; reasons.push("Published within 24 hours (+15)"); }
  else if (ageHours > 24 && ageHours <= 72) { score += 8; reasons.push("Published within 72 hours (+8)"); }
  if (!item.published_at) reasons.push("Publication timestamp missing; event-time alignment unavailable");
  score = Math.min(score, 100);
  const priority = score >= 70 ? "P1 · review promptly" : score >= 45 ? "P2 · investigate" : score >= 25 ? "P3 · monitor" : "P4 · low evidence";
  let reaction = null;
  const symbol = symbols.find(s => barsBySymbol.has(s));
  if (symbol && item.published_at && niftyBars.length) {
    try {
      const when = istParts(item.published_at);
      const afterClose = when.minutes > 930;
      const bars = barsBySymbol.get(symbol);
      const index = bars.findIndex(bar => afterClose ? bar.trading_date > when.date : bar.trading_date >= when.date);
      const benchmark = new Map(niftyBars.map(bar => [bar.trading_date, Number(bar.adjusted_close || bar.close)]));
      if (index > 0) {
        const base = bars[index - 1], eventBar = bars[index];
        const baseStock = Number(base.adjusted_close || base.close), baseNifty = benchmark.get(base.trading_date);
        const returns = {};
        if (baseStock > 0 && baseNifty > 0 && benchmark.has(eventBar.trading_date)) {
          for (const horizon of [0,1,3,5]) {
            const bar = bars[index + horizon];
            if (!bar) continue;
            const b = benchmark.get(bar.trading_date), s = Number(bar.adjusted_close || bar.close);
            if (b > 0 && s > 0) returns[String(horizon)] = Number((((s/baseStock-1)-(b/baseNifty-1))*100).toFixed(4));
          }
          if (Object.prototype.hasOwnProperty.call(returns,"0")) reaction = {
            symbol, event_date: eventBar.trading_date, baseline_date: base.trading_date,
            excess_returns_pct: returns,
            method: afterClose ? "Next available stock session (published after 15:30 IST)" : "First stock session on/after publication date",
            caveat: "Historical adjusted-close excess return versus NIFTY 50; descriptive association, not causal attribution or a forecast."
          };
        }
      }
    } catch {}
  }
  return { score, priority, reasons, mapped_symbols: symbols, historical_reaction: reaction,
    interpretation: "Evidence-triage score only. It is not sentiment, expected return, probability of a price move, or a trade signal." };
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
        const upserted = results.reduce((n, result) => n + (result.meta?.changes || 0), 0);
        return response({ received: items.length, upserted });
      } catch (error) {
        return response({ error: error.message || "Unable to store price batch" }, 400);
      }
    }


    if (url.pathname === "/api/analysis" && request.method === "GET") {
      if (!hasBearer(request, env.EAGLEEYE_DASHBOARD_TOKEN)) return response({ error: "Unauthorized" }, 401);
      const limit = Math.min(Math.max(Number(url.searchParams.get("limit") || 100), 1), 200);
      try {
        const newsResult = await env.DB.prepare(
          "SELECT id, headline, source_name, source_url, published_at, collected_at, symbols_json, event_type, verification_status FROM news_items ORDER BY COALESCE(published_at, collected_at) DESC LIMIT ?"
        ).bind(limit).all();
        const news = newsResult.results || [];
        const symbols = [...new Set(news.flatMap(item => { try { const x=JSON.parse(item.symbols_json||"[]"); return Array.isArray(x)?x:[]; } catch { return []; } }).filter(s => /^[A-Z0-9&.-]{1,30}$/.test(s)))].slice(0,30);
        const requested = ["NIFTY50", ...symbols];
        const marks = requested.map(() => "?").join(",");
        const priceResult = await env.DB.prepare(
          "SELECT symbol, trading_date, close, adjusted_close FROM price_bars WHERE symbol IN (" + marks + ") ORDER BY symbol, trading_date LIMIT 6000"
        ).bind(...requested).all();
        const barsBySymbol = new Map();
        for (const bar of (priceResult.results || [])) {
          if (!barsBySymbol.has(bar.symbol)) barsBySymbol.set(bar.symbol, []);
          barsBySymbol.get(bar.symbol).push(bar);
        }
        const niftyBars = barsBySymbol.get("NIFTY50") || [];
        const items = news.map(item => ({ ...item, ...assessEvidence(item, barsBySymbol, niftyBars) }));
        return response({ count: items.length, price_bar_count: (priceResult.results || []).length,
          benchmark_available: niftyBars.length > 0, items,
          engine: "EagleEye evidence triage + historical event alignment",
          limitations: ["Rule-based evidence triage, not a trained predictive model","Historical daily data is unofficial and not live","No causal attribution or forward return probability is produced"] });
      } catch (error) {
        return response({ error: "Intelligence analysis failed", detail: String(error?.message || error).slice(0,200) }, 500);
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
