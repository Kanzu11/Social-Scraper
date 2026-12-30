# Shopify Store Intelligence API

Production-ready REST API built with Python 3.11+ and FastAPI that accepts any Shopify store domain or product URL and returns clean, normalized JSON intelligence. Designed for deployment on VPS (Docker Compose), Railway, or Render, and ready to monetize on RapidAPI.

## Architecture

- **Hybrid Scraping Layer (`app/scraping/`)**:
  - **Fast path:** `curl_cffi` async session with Chrome TLS fingerprint impersonation, manual pre-hop SSRF-checked redirect following, retry backoff, and response size caps.
  - **Fallback path:** Lazy async Playwright Chromium browser pool with automatic crash recovery (`is_connected()` relaunch), bounded concurrency, resource blocking (`image`, `media`, `font`), per-request SSRF route checks, and challenge clearance.
  - **Proxy rotation:** `ProxyRotator` supports comma-separated `PROXY_URLS` with round-robin selection and automatic cooldown on `403`, `429`, `502-504`, or network timeouts.
- **Resilient Caching & Stampede Protection (`app/cache/`)**:
  - Async Redis backend (`redis.asyncio`) with runtime fail-open fallback to an async-safe in-memory `cachetools.TTLCache` if Redis is unconfigured or drops mid-traffic.
  - `SingleFlight` deduplicates concurrent cold-cache requests for the same key into one upstream scrape using `asyncio.shield`.
- **Normalization & Extraction (`app/services/`)**:
  - Store profile: `Shopify.shop`, `Shopify.theme`, headers, `/meta.json`, logo/favicon, filtered emails/phones, canonical social links, policy URLs (`/policies/*`), exact SKU count via `/sitemap.xml`, and 38+ app, pixel, payment, and headless framework signatures (Klaviyo, Judge.me, Loox, Yotpo, Meta/TikTok/GTM pixels, Recharge, Gorgias, Klarna, Hydrogen, Next.js Commerce, Nuxt).
  - Products: merges Shopify `.json` (decimal strings) and Ajax `.js` (integer cents converted accurately) with JSON-LD and OpenGraph/DOM fallbacks. When `/products.json` is disabled, `/api/v1/products` automatically falls back to `/sitemap.xml` and collection HTML hydration.
  - Best sellers: `GET /api/v1/bestsellers` extracts Shopify's `?sort_by=best-selling` ranking order and enriches products with full pricing and variant availability.
  - Collections: extracts `/collections.json` with HTML navigation fallback.
- **Security, Monetization & Observability (`app/core/`)**:
  - Pre-hop async DNS SSRF guard blocking `localhost`, `.local`, `.internal`, loopback, private, link-local, multicast, and reserved IP ranges across initial targets, HTTP redirects, and Playwright requests.
  - Constant-time `X-RapidAPI-Proxy-Secret` and `X-API-Key` authentication (hashed with SHA-256 for rate-limit keys) registered as OpenAPI `securitySchemes` for automatic RapidAPI import.
  - Per-tier RapidAPI rate limits (`X-RateLimit-Tier`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`), per-tier batch URL caps, and paid-tier gating on `refresh=true`.
  - Configurable `LOG_FORMAT=json` structured logging with `request_id` and dependency-free Prometheus metrics at `GET /metrics`.

## Quick Start (Local, Zero Setup)

Runs out of the box with no Redis required (automatic in-memory TTL cache fallback).

```bash
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
playwright install chromium      # Optional: enables local Chromium fallback
uvicorn app.main:app --reload --port 8000
```

- Discovery root: `http://127.0.0.1:8000/`
- Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`
- OpenAPI schema (RapidAPI import): `http://127.0.0.1:8000/openapi.json`
- Prometheus metrics: `http://127.0.0.1:8000/metrics`

Run checks locally:

```bash
ruff check app tests
pytest -v
```

## Quick Start (Docker Compose with Redis)

```bash
cp .env.example .env
docker compose up --build
```

The Compose stack runs:
- `api` on port `8000` with `shm_size: 1gb` for headless Chromium stability, JSON logging, and Prometheus metrics enabled
- `redis:7-alpine` with `256mb` LRU eviction and health checks

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `APP_ENV` | `development` | Runtime environment label |
| `LOG_LEVEL` | `INFO` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `LOG_FORMAT` | `text` | Log output format (`text` or `json`) |
| `METRICS_ENABLED` | `true` | Enable Prometheus `GET /metrics` endpoint |
| `CORS_ORIGINS` | `*` | Comma-separated allowed CORS origins |
| `REDIS_URL` | *(empty)* | Redis connection string; falls back to memory cache when empty/unreachable |
| `CACHE_TTL_STORE` | `3600` | TTL (seconds) for `/api/v1/store` responses |
| `CACHE_TTL_PRODUCTS` | `900` | TTL (seconds) for `/api/v1/products` and `/api/v1/bestsellers` |
| `CACHE_TTL_PRODUCT` | `600` | TTL (seconds) for `/api/v1/product` responses |
| `CACHE_TTL_COLLECTIONS` | `1800` | TTL (seconds) for `/api/v1/collections` responses |
| `CACHE_MAX_MEMORY_ITEMS` | `1024` | Max entries held in the in-memory fallback cache |
| `RAPIDAPI_PROXY_SECRET` | *(empty)* | Secret verified against `X-RapidAPI-Proxy-Secret` header |
| `API_KEYS` | *(empty)* | Comma-separated keys verified against `X-API-Key` header |
| `AUTH_REQUIRED` | `false` | Force auth even if neither secret nor API keys are set |
| `RATE_LIMIT_REQUESTS` | `60` | Default requests per window (direct API / anonymous) |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Fixed rate-limit window duration in seconds |
| `RESTRICT_CACHE_REFRESH_TO_PAID` | `true` | Block `refresh=true` on RapidAPI `BASIC` tier |
| `TIER_RATE_LIMIT_BASIC` | `10` | Requests per window for RapidAPI `BASIC` |
| `TIER_RATE_LIMIT_PRO` | `60` | Requests per window for RapidAPI `PRO` |
| `TIER_RATE_LIMIT_ULTRA` | `180` | Requests per window for RapidAPI `ULTRA` |
| `TIER_RATE_LIMIT_MEGA` | `500` | Requests per window for RapidAPI `MEGA` |
| `TIER_BATCH_MAX_BASIC` | `3` | Max URLs per batch request for RapidAPI `BASIC` |
| `TIER_BATCH_MAX_PRO` | `10` | Max URLs per batch request for RapidAPI `PRO` |
| `TIER_BATCH_MAX_ULTRA` | `25` | Max URLs per batch request for RapidAPI `ULTRA` |
| `TIER_BATCH_MAX_MEGA` | `25` | Max URLs per batch request for RapidAPI `MEGA` |
| `SCRAPER_TIMEOUT_SECONDS` | `15` | Timeout for `curl_cffi` requests |
| `SCRAPER_MAX_RETRIES` | `2` | Retries on transient network errors / 502-504 |
| `SCRAPER_IMPERSONATE` | `chrome` | `curl_cffi` TLS impersonation profile |
| `SCRAPER_MAX_RESPONSE_BYTES` | `10485760` | Max upstream response size in bytes |
| `PROXY_URL` | *(empty)* | Single HTTP/SOCKS proxy URL |
| `PROXY_URLS` | *(empty)* | Comma-separated rotating proxy pool |
| `PROXY_COOLDOWN_SECONDS` | `60` | Cooldown duration for unhealthy proxies |
| `PLAYWRIGHT_ENABLED` | `true` | Enable Chromium fallback when fast path is challenged |
| `PLAYWRIGHT_MAX_CONCURRENCY` | `2` | Max concurrent Playwright contexts per worker |
| `PLAYWRIGHT_TIMEOUT_MS` | `25000` | Navigation timeout for Playwright fallback |
| `BATCH_MAX_URLS` | `10` | Default max batch URLs for direct/anonymous clients |

## API Endpoints

All `/api/v1/*` endpoints return `ApiResponse[T]` with `success`, `meta`, and `data`, plus `X-Cache: HIT|MISS`, `X-Request-ID`, `X-Response-Time-Ms`, and `X-RateLimit-*` headers. Errors return a normalized `ErrorResponse` (`{"success": false, "error": {"code", "message", "details"}}`).

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/` | Discovery endpoint returning service metadata and available routes |
| `GET` | `/health` | Readiness probe reporting uptime, cache backend, and Playwright status |
| `GET` | `/metrics` | Prometheus text exposition metrics (disabled when `METRICS_ENABLED=false`) |
| `GET` | `/api/v1/store?url=...&refresh=false` | Store profile, theme, currency/locale, contacts, socials, policies, detected apps, exact sitemap SKU count |
| `GET` | `/api/v1/products?url=...&page=1&limit=50&collection=&refresh=false` | Paginated normalized products with sitemap/HTML fallback if `products.json` is disabled |
| `GET` | `/api/v1/bestsellers?url=...&limit=20&collection=all&refresh=false` | Products ordered by Shopify `?sort_by=best-selling` ranking |
| `GET` | `/api/v1/product?url=...&refresh=false` | Full single-product intelligence (merges `.json` + `.js`, falls back to JSON-LD/DOM) |
| `POST` | `/api/v1/batch/products` | Concurrent extraction (tier-limited up to 25 URLs) with per-item error isolation |
| `GET` | `/api/v1/collections?url=...&page=1&limit=50&refresh=false` | Paginated collections with HTML navigation fallback |

### Example Requests

```bash
curl "http://127.0.0.1:8000/api/v1/store?url=allbirds.com"
curl "http://127.0.0.1:8000/api/v1/bestsellers?url=allbirds.com&limit=10"
```

## RapidAPI Setup

1. Deploy the API publicly (Railway, Render, or VPS behind HTTPS).
2. In RapidAPI Provider Dashboard, import `https://<your-domain>/openapi.json`. The schema already defines `RapidAPIProxySecret` and `DirectAPIKey` security schemes for all `/api/v1/*` routes.
3. Under **Gateway -> Proxy Secret**, copy `X-RapidAPI-Proxy-Secret` and set it as `RAPIDAPI_PROXY_SECRET`. Authentication activates automatically.
4. Configure plans matching the built-in tier defaults:
   - **Basic (Free):** 10 req/min, max 3 URLs/batch, `refresh=true` blocked
   - **Pro:** 60 req/min, max 10 URLs/batch, `refresh=true` enabled
   - **Ultra:** 180 req/min, max 25 URLs/batch, `refresh=true` enabled
   - **Mega:** 500 req/min, max 25 URLs/batch, `refresh=true` enabled

## CI & Deployment

- **GitHub Actions (`.github/workflows/ci.yml`):** runs `ruff check app tests`, `pytest -v`, and `docker build` on every push and pull request to `main`.
- **VPS (Docker Compose):** configure `.env` and run `docker compose up -d --build` behind Nginx/Caddy.
- **Railway:** `railway.json` configures the Dockerfile build and `/health` probe automatically.
- **Render:** `render.yaml` provisions the Docker web service, managed Redis wired to `REDIS_URL`, JSON logging, and Prometheus metrics.
