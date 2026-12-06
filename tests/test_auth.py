"""Tests for ingress trust, API key checks on REST/UI routes, and config options."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from labelable.api import auth
from labelable.api import routes as api_routes
from labelable.api import ui as ui_routes
from labelable.app import create_app
from labelable.config import AppConfig

KEY = "secret123"
INGRESS = {"X-Ingress-Path": "/api/hassio_ingress/tok"}


def _scope(ip="172.30.32.2", port=7979, header=True):
    return {
        "type": "http",
        "client": (ip, 5000),
        "server": ("localhost", port),
        "headers": [(b"x-ingress-path", b"/p")] if header else [],
    }


class TestIngressTrust:
    def test_trusted_proxy_on_ingress_port(self):
        assert auth.ingress_path(_scope()) == "/p"

    def test_no_header(self):
        assert auth.ingress_path(_scope(header=False)) is None

    @pytest.mark.parametrize("ip", ["203.0.113.5", "127.0.0.1", "172.30.32.3", "not-an-ip"])
    def test_untrusted_peer_ignored(self, ip):
        assert auth.ingress_path(_scope(ip=ip)) is None

    def test_wrong_port_ignored(self):
        assert auth.ingress_path(_scope(port=7980)) is None

    def test_no_server_or_client_ignored(self):
        scope = _scope()
        del scope["server"]
        assert auth.ingress_path(scope) is None
        scope = _scope()
        del scope["client"]
        assert auth.ingress_path(scope) is None

    def test_ipv4_mapped_ipv6_peer(self):
        assert auth.ingress_path(_scope(ip="::ffff:172.30.32.2")) == "/p"

    def test_cidr_and_custom_ingress_port(self):
        auth.configure(None, ["10.0.0.0/8"], 8123)
        assert auth.ingress_path(_scope(ip="10.9.8.7", port=8123)) == "/p"
        assert auth.ingress_path(_scope(ip="172.30.32.2", port=8123)) is None
        assert auth.ingress_path(_scope(ip="10.9.8.7", port=7979)) is None

    def test_empty_proxy_list_trusts_nobody(self):
        auth.configure(None, [], None)
        assert auth.ingress_path(_scope()) is None


class TestConfigOptions:
    def test_defaults(self):
        cfg = AppConfig()
        assert cfg.ingress_trusted_proxies == ["172.30.32.2"]
        assert cfg.mcp_allow_template_writes is False
        assert cfg.mcp_enabled is False

    def test_invalid_proxy_rejected(self):
        with pytest.raises(ValidationError, match="not an IP address"):
            AppConfig(ingress_trusted_proxies=["hassio_ingress"])

    def test_cidr_accepted(self):
        assert AppConfig(ingress_trusted_proxies=["172.30.32.0/23"]).ingress_trusted_proxies == ["172.30.32.0/23"]


@pytest.fixture
def app():
    api_routes._app_state.clear()
    api_routes.set_app_state({}, {}, None, None, api_key=KEY)
    auth.configure(KEY)
    yield create_app()
    api_routes._app_state.clear()


def _ingress_client(app):
    return TestClient(app, base_url="http://testserver:7979", client=("172.30.32.2", 50000))


class TestRestAuth:
    def test_spoofed_header_rejected(self, app):
        assert TestClient(app).get("/api/v1/printers", headers=INGRESS).status_code == 401

    def test_genuine_ingress_accepted(self, app):
        assert _ingress_client(app).get("/api/v1/printers", headers=INGRESS).status_code == 200

    def test_genuine_peer_without_header_needs_key(self, app):
        assert _ingress_client(app).get("/api/v1/printers").status_code == 401

    def test_ingress_header_via_https_port_rejected(self, app):
        client = TestClient(app, base_url="http://testserver:7980", client=("172.30.32.2", 5))
        assert client.get("/api/v1/printers", headers=INGRESS).status_code == 401

    def test_x_api_key_and_bearer(self, app):
        client = TestClient(app)
        assert client.get("/api/v1/printers", headers={"X-API-Key": KEY}).status_code == 200
        assert client.get("/api/v1/printers", headers={"Authorization": f"Bearer {KEY}"}).status_code == 200
        assert client.get("/api/v1/printers", headers={"Authorization": "Basic abc"}).status_code == 401

    def test_non_ascii_key_does_not_crash(self):
        from starlette.requests import HTTPConnection

        scope = {"type": "http", "headers": [(b"x-api-key", "caf\u00e9".encode("latin-1"))], "query_string": b""}
        assert auth.is_authorized(HTTPConnection(scope), KEY) is False


class TestRootPath:
    """root_path (the URL prefix FastUI builds links from) comes only from genuine ingress."""

    def test_spoofed_header_does_not_set_root_path(self, app):
        html = TestClient(app).get("/", headers=INGRESS).text
        assert 'name="fastui:APIRootUrl" content="/api"' in html
        assert "hassio_ingress" not in html

    def test_genuine_ingress_sets_root_path(self, app):
        html = _ingress_client(app).get("/", headers=INGRESS).text
        assert 'content="/api/hassio_ingress/tok/api"' in html


class TestDualModeDirectAccess:
    def test_spoofed_header_on_http_port_is_403(self, app, monkeypatch):
        monkeypatch.setenv("LABELABLE_DUAL_HTTP", "1")
        client = TestClient(create_app(), base_url="http://testserver:7979")
        assert client.get("/api/v1/printers", headers={**INGRESS, "X-API-Key": KEY}).status_code == 403

    def test_genuine_ingress_allowed(self, app, monkeypatch):
        monkeypatch.setenv("LABELABLE_DUAL_HTTP", "1")
        client = _ingress_client(create_app())
        assert client.get("/api/v1/printers", headers=INGRESS).status_code == 200


class TestUiActionRoutes:
    @pytest.fixture(autouse=True)
    def _ui_state(self):
        ui_routes.set_app_state({}, {}, None, None, templates_path=None)

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("post", "/api/print/x/submit"),
            ("post", "/api/print/x/preview"),
            ("post", "/api/reload-templates"),
            ("get", "/api/reload-templates"),
        ],
    )
    def test_key_required_when_configured(self, app, method, path):
        client = TestClient(app)
        assert getattr(client, method)(path).status_code == 401
        assert getattr(client, method)(path, headers=INGRESS).status_code == 401

    def test_reload_with_key_and_via_ingress(self, app):
        assert TestClient(app).get("/api/reload-templates", headers={"X-API-Key": KEY}).status_code == 200
        assert _ingress_client(app).get("/api/reload-templates", headers=INGRESS).status_code == 200

    def test_read_only_pages_stay_open(self, app):
        assert TestClient(app).get("/api/printers").status_code == 200

    def test_open_when_no_key_configured(self):
        auth.configure(None)
        assert TestClient(create_app()).get("/api/reload-templates").status_code == 200
