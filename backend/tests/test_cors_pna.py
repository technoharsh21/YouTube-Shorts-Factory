"""CORS + Private Network Access regression tests (Stabilize phase).

The Phase-Core-era CORS wiring passed ``allow_private_network=True`` to
``CORSMiddleware``, which this Starlette pin does not accept — the app
crashed with a TypeError at startup whenever CORS origins were configured
(the setting was empty in tests, so nothing caught it). The fix is a small
PNA middleware wrapping CORSMiddleware.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings

_ORIGIN = "http://localhost:3000"


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    s = settings.model_copy(
        update={"api_cors_origins": f"{_ORIGIN},http://127.0.0.1:3000"})
    # Startup itself is the regression check: the old CORS kwargs raised a
    # TypeError while building the middleware stack during lifespan startup.
    with TestClient(create_app(s)) as c:
        yield c


def test_startup_with_cors_enabled(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200


def test_preflight_allows_configured_origin(client: TestClient) -> None:
    r = client.options("/projects/", headers={
        "Origin": _ORIGIN,
        "Access-Control-Request-Method": "GET",
    })
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == _ORIGIN


def test_preflight_echoes_private_network_header(client: TestClient) -> None:
    r = client.options("/projects/", headers={
        "Origin": _ORIGIN,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Private-Network": "true",
    })
    assert r.status_code == 200
    assert r.headers["access-control-allow-private-network"] == "true"


def test_no_pna_header_without_request_header(client: TestClient) -> None:
    r = client.options("/projects/", headers={
        "Origin": _ORIGIN,
        "Access-Control-Request-Method": "GET",
    })
    assert "access-control-allow-private-network" not in r.headers


def test_unconfigured_origin_rejected(client: TestClient) -> None:
    r = client.options("/projects/", headers={
        "Origin": "http://evil.example",
        "Access-Control-Request-Method": "GET",
    })
    assert "access-control-allow-origin" not in r.headers
