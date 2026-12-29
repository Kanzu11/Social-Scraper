# Shopify Store Intelligence API

Production-ready REST API built with Python 3.11+ and FastAPI that accepts any Shopify store domain or product URL and returns clean, normalized JSON intelligence. Designed for deployment on VPS (Docker Compose), Railway, or Render, and ready to monetize on RapidAPI.

## Architecture

- **Hybrid Scraping Layer (`app/scraping/`)**:
  - **Fast path:** `curl_cffi` async session with Chrome TLS fingerprint impersonation, retry backoff, and response size caps.
  - **Fallback path:** Lazy async Playwright Chromium browser pool with bounded concurrency, resource blocking (`image`, `media`, `font`), and challenge clearance when the fast path encounters WAF/Cloudflare challenges, HTML blocks on JSON endpoints, or empty JS shell DOMs.
- **Dual-Layer Caching (`app/cache/`)**:
  - Async Redis backend (`redis.asyncio`) when `REDIS_URL` is set and reachable.
  - Automatic fallback to an async-safe in-memory `cachetools.TTLCache` with per-key monotonic expiration when `REDIS_URL` is omitted or unreachable.
- **Normalization & Extraction (`app/services/`)**:
  - Store detection (`Shopify.shop`, `Shopify.theme`, headers, `/meta.json`), metadata, logo/favicon, filtered emails/phones, canonical social links, and 35+ app/pixel signatures (Klaviyo, Judge.me, Loox, Yotpo, Meta/TikTok/GTM pixels, Recharge, Gorgias, Klarna, etc.).
  - Product normalization merges Shopify `.json` (decimal string prices) and Ajax `.js` (integer cent prices converted accurately) for complete variant availability, SKU/barcode, discount percentages, options, and media, with JSON-LD and OpenGraph/DOM fallbacks.
  - Collection extraction from `/collections.json` with HTML navigation fallback.
- **Security & Monetization (`app/core/`)**:
  - Async DNS SSRF guard blocking `localhost`, `.local`, `.internal`, loopback, private, link-local, multicast, and reserved IP ranges (including DNS rebinding checks and post-redirect verification).
  - Constant-time `X-RapidAPI-Proxy-Secret` and `X-API-Key` authentication with automatic activation once configured.
  - Fixed-window rate limiter emitting `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and `Retry-After` headers.

## Quick Start (Local, Zero Setup)

Runs out of the box with no Redis required (automatic in-memory TTL cache fallback).

```bash
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
playwright install chromium      # Optional: enables local Chromium fallback
uvicorn app.main:app --reload --port 8000
```

Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`  
OpenAPI schema (for RapidAPI import): `http://127.0.0.1:8000/openapi.json`

Run the test suite:

```bash
pytest -v
```

## Quick Start (Docker Compose with Redis)

```bash
cp .env.example .env
docker compose up --build
```

The Compose stack runs:
- `api` on port `8000` with `shm_size: 1gb` for headless Chromium stability
- `redis:7-alpine` with `256mb` LRU eviction and health checks

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `APP_ENV` | `development` | Runtime environment label |
| `LOG_LEVEL` | `INFO` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `CORS_ORIGINS` | `*` | Comma-separated allowed CORS origins |
| `REDIS_URL` | *(empty)* | Redis connection string; falls back to memory cache when empty/unreachable |
| `CACHE_TTL_STORE` | `3600` | TTL (seconds) for `/api/v1/store` responses |
| `CACHE_TTL_PRODUCTS` | `900` | TTL (seconds) for `/api/v1/products` responses |
| `CACHE_TTL_PRODUCT` | `600` | TTL (seconds) for `/api/v1/product` responses |
| `CACHE_TTL_COLLECTIONS` | `1800` | TTL (seconds) for `/api/v1/collections` responses |
| `CACHE_MAX_MEMORY_ITEMS` | `1024` | Max entries held in the in-memory fallback cache |
| `RAPIDAPI_PROXY_SECRET` | *(empty)* | Secret verified against `X-RapidAPI-Proxy-Secret` header |
| `API_KEYS` | *(empty)* | Comma-separated keys verified against `X-API-Key` header |
| `AUTH_REQUIRED` | `false` | Force auth even if neither secret nor API keys are set |
| `RATE_LIMIT_REQUESTS` | `60` | Max requests per window per client |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Fixed rate-limit window duration in seconds |
| `SCRAPER_TIMEOUT_SECONDS` | `15` | Timeout for `curl_cffi` requests |
| `SCRAPER_MAX_RETRIES` | `2` | Retries on transient network errors / 502-504 |
| `SCRAPER_IMPERSONATE` | `chrome` | `curl_cffi` TLS impersonation profile |
| `PROXY_URL` | *(empty)* | Optional HTTP/SOCKS proxy URL used by both scraper layers |
| `PLAYWRIGHT_ENABLED` | `true` | Enable Chromium fallback when fast path is challenged |
| `PLAYWRIGHT_MAX_CONCURRENCY` | `2` | Max concurrent Playwright contexts per worker |
| `PLAYWRIGHT_TIMEOUT_MS` | `25000` | Navigation timeout for Playwright fallback |
| `BATCH_MAX_URLS` | `10` | Max URLs accepted by `POST /api/v1/batch/products` |

## API Endpoints

All `/api/v1/*` endpoints return `ApiResponse[T]` with `success`, `meta`, and `data`, plus `X-Cache: HIT|MISS`, `X-Request-ID`, `X-Response-Time-Ms`, and `X-RateLimit-*` headers. Errors return a normalized `ErrorResponse` (`{"success": false, "error": {"code", "message", "details"}}`).

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Readiness probe reporting uptime, cache backend, and Playwright status |
| `GET` | `/api/v1/store?url=...&refresh=false` | Store profile, theme, currency/locale, contacts, socials, detected apps, catalog KPIs |
| `GET` | `/api/v1/products?url=...&page=1&limit=50&collection=&refresh=false` | Paginated normalized products with variants, pricing, discounts, and images |
| `GET` | `/api/v1/product?url=...&refresh=false` | Full single-product intelligence (merges `.json` + `.js`, falls back to JSON-LD/DOM) |
| `POST` | `/api/v1/batch/products` | Concurrent extraction for up to 10 product URLs with per-item error isolation |
| `GET` | `/api/v1/collections?url=...&page=1&limit=50&refresh=false` | Paginated collections with HTML navigation fallback |

### Example Request

```bash
curl "http://127.0.0.1:8000/api/v1/store?url=allbirds.com"
```

### Example Batch Request

```bash
curl -X POST "http://127.0.0.1:8000/api/v1/batch/products" \
  -H "Content-Type: application/json" \
  -d '{"urls": ["https://example-shop.com/products/item-1", "https://example-shop.com/products/item-2"], "refresh": false}'
```

## RapidAPI Setup

1. Deploy the API publicly (Railway, Render, or VPS behind HTTPS).
2. In RapidAPI Provider Dashboard, create a new API and import your live OpenAPI specification from `https://<your-domain>/openapi.json`.
3. Under **Gateway -> Proxy Secret**, copy the generated `X-RapidAPI-Proxy-Secret` value and set it as `RAPIDAPI_PROXY_SECRET` on your server. Authentication activates automatically and blocks direct requests without the secret.
4. RapidAPI forwards `X-RapidAPI-User` and `X-RapidAPI-Subscription` headers, which the API uses to isolate per-subscriber rate limits.
5. Suggested plan structure:
   - **Basic (Free):** 100 requests/month, 10 req/min
   - **Pro:** 5,000 requests/month, 60 req/min
   - **Ultra:** 25,000 requests/month, 180 req/min
   - **Mega:** 100,000 requests/month, 500 req/min

## Deployment

### VPS (Docker Compose)
Clone the repository, configure `.env`, and run `docker compose up -d --build` behind Nginx/Caddy for TLS termination.

### Railway
Connect the GitHub repository in Railway. `railway.json` configures the Dockerfile build and `/health` check automatically. Add a Redis plugin (optional) and set `RAPIDAPI_PROXY_SECRET`.

### Render
Create a Blueprint from the repository. `render.yaml` provisions the Docker web service and a managed Redis instance wired to `REDIS_URL`. Supply `RAPIDAPI_PROXY_SECRET` when prompted.
