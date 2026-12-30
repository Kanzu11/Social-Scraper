import json
import logging
import socket
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.cache import MemoryCache
from app.core.config import Settings
from app.core.logging import JsonLogFormatter, request_id_var
from app.main import create_app


@pytest.fixture(autouse=True)
def mock_public_dns():
    fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
    with patch("app.utils.url.socket.getaddrinfo", return_value=fake_dns):
        yield


def test_json_log_formatter_emits_valid_json():
    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="processed %s",
        args=("store",),
        exc_info=None,
    )
    token = request_id_var.set("req-123")
    try:
        record.request_id = request_id_var.get()
        line = formatter.format(record)
    finally:
        request_id_var.reset(token)

    parsed = json.loads(line)
    assert parsed["level"] == "INFO"
    assert parsed["request_id"] == "req-123"
    assert parsed["message"] == "processed store"
    assert "timestamp" in parsed


async def test_root_openapi_security_schemes_and_prometheus_metrics(fake_scraper):
    settings = Settings(redis_url=None, auth_required=False, metrics_enabled=True, log_format="json")
    app = create_app(settings=settings, scraper=fake_scraper, cache=MemoryCache())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            root = await client.get("/")
            assert root.status_code == 200
            root_data = root.json()
            assert root_data["docs_url"] == "/docs"
            assert "/api/v1/bestsellers" in root_data["endpoints"]

            openapi = await client.get("/openapi.json")
            assert openapi.status_code == 200
            spec = openapi.json()
            schemes = spec["components"]["securitySchemes"]
            assert "RapidAPIProxySecret" in schemes
            assert "DirectAPIKey" in schemes
            assert spec["paths"]["/api/v1/store"]["get"]["security"] == [
                {"RapidAPIProxySecret": []},
                {"DirectAPIKey": []},
            ]
            assert "security" not in spec["paths"]["/health"]["get"]

            await client.get("/api/v1/store", params={"url": "demo-outfitters.com"})
            await client.get("/api/v1/store", params={"url": "demo-outfitters.com"})

            metrics_resp = await client.get("/metrics")
            assert metrics_resp.status_code == 200
            text = metrics_resp.text
            assert 'shopify_intel_cache_events_total{result="miss"} 1' in text
            assert 'shopify_intel_cache_events_total{result="hit"} 1' in text
            assert 'shopify_intel_http_requests_total{method="GET",route="/api/v1/store",status="200"} 2' in text


async def test_metrics_returns_404_when_disabled(fake_scraper):
    settings = Settings(redis_url=None, auth_required=False, metrics_enabled=False)
    app = create_app(settings=settings, scraper=fake_scraper, cache=MemoryCache())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/metrics")
            assert resp.status_code == 404
