"""Integration tests for /mcp over real HTTP, through the app's lifespan.

The unit tests in test_mcp_server.py call tool functions directly; these go
through the mounted route, so they cover the mount itself, authentication and
the wire format.
"""

import json
import logging
import signal

import pytest
import yaml
from fastapi.testclient import TestClient

pytest.importorskip("mcp")

from labelable import config as config_module  # noqa: E402
from labelable.app import create_app  # noqa: E402

KEY = "test-secret-key"
JSON_RPC_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}
TEMPLATE = {
    "name": "plain",
    "description": "Plain ZPL",
    "dimensions": {"width_mm": 40, "height_mm": 28},
    "supported_printers": ["offline-zpl"],
    "fields": [{"name": "title", "type": "string", "required": True}],
    "template": "^XA^FD{{ title }}^FS^XZ",
}


def _write_config(tmp_path, **overrides):
    templates = tmp_path / "templates"
    templates.mkdir()
    (templates / "plain.yaml").write_text(yaml.safe_dump(TEMPLATE))
    cfg = {
        "templates_dir": str(templates),
        "fonts_dir": str(tmp_path / "fonts"),
        "mcp_enabled": True,
        "api_key": KEY,
        # Nothing listens here, so the printer reads offline and jobs queue
        "printers": [
            {
                "name": "offline-zpl",
                "type": "zpl",
                "connection": {"type": "tcp", "host": "127.0.0.1", "port": 1},
                "healthcheck": {"interval": 3600},
            }
        ],
        **overrides,
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg))
    return path


@pytest.fixture
def make_client(tmp_path, monkeypatch):
    """Build a client on a running app (lifespan started) for a given config."""
    # test_dual_server runs real uvicorn servers in-process and can leave their signal handlers
    # installed. sse-starlette finds a stopped server through them and would end every SSE
    # response here at once, so put the default handlers back for the duration.
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    clients: list[TestClient] = []

    def _make(*, client_addr=("203.0.113.9", 50000), base_url="http://testserver", **overrides) -> TestClient:
        monkeypatch.setattr(config_module.settings, "config_file", _write_config(tmp_path, **overrides))
        client = TestClient(create_app(), base_url=base_url, client=client_addr)
        client.__enter__()
        clients.append(client)
        return client

    yield _make
    for client in reversed(clients):
        client.__exit__(None, None, None)
    # The lifespan leaves its state in module globals; don't leak it into other tests
    from labelable import app as app_module
    from labelable.api import routes as api_routes
    from labelable.api import ui as ui_routes

    api_routes._app_state.clear()
    ui_routes._app_state.clear()
    app_module._printers.clear()
    for sig, handler in saved.items():
        signal.signal(sig, handler)


def _rpc(client: TestClient, method: str, params: dict | None = None, *, headers: dict | None = None, id: int = 1):
    """POST one JSON-RPC request and return (response, parsed result message)."""
    body = {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}
    response = client.post("/mcp", json=body, headers={**JSON_RPC_HEADERS, **(headers or {})})
    message = None
    if response.status_code == 200:
        if response.headers["content-type"].startswith("text/event-stream"):
            data_lines = [line[5:].strip() for line in response.text.splitlines() if line.startswith("data:")]
            message = json.loads(data_lines[-1])
        else:
            message = response.json()
    return response, message


AUTH = {"Authorization": f"Bearer {KEY}"}
INIT_PARAMS = {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {"name": "pytest", "version": "0"},
}


class TestMcpAuth:
    def test_no_key_is_401_json(self, make_client):
        client = make_client()
        response, _ = _rpc(client, "initialize", INIT_PARAMS)
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/json")
        assert response.json()["error"] == "unauthorized"
        assert response.headers["www-authenticate"] == "Bearer"

    def test_wrong_key_is_401(self, make_client):
        client = make_client()
        response, _ = _rpc(client, "tools/list", headers={"Authorization": "Bearer nope"})
        assert response.status_code == 401

    def test_query_param_key_not_accepted_for_mcp(self, make_client):
        client = make_client()
        response = client.post(
            f"/mcp?api_key={KEY}",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers=JSON_RPC_HEADERS,
        )
        assert response.status_code == 401

    def test_get_without_key_is_401(self, make_client):
        assert make_client().get("/mcp").status_code == 401

    def test_spoofed_ingress_header_is_401(self, make_client):
        client = make_client()
        response, _ = _rpc(client, "tools/list", headers={"X-Ingress-Path": "/api/hassio_ingress/x"})
        assert response.status_code == 401

    def test_ingress_header_from_trusted_proxy_on_wrong_port_is_401(self, make_client):
        # Right peer, but not the ingress port (e.g. the HTTPS listener)
        client = make_client(client_addr=("172.30.32.2", 50000), base_url="http://testserver:7980")
        response, _ = _rpc(client, "tools/list", headers={"X-Ingress-Path": "/api/hassio_ingress/x"})
        assert response.status_code == 401

    def test_genuine_ingress_needs_no_key(self, make_client):
        client = make_client(client_addr=("172.30.32.2", 50000), base_url="http://testserver:7979")
        response, message = _rpc(client, "tools/list", headers={"X-Ingress-Path": "/api/hassio_ingress/x"})
        assert response.status_code == 200
        assert "tools" in message["result"]

    def test_custom_trusted_proxy(self, make_client):
        client = make_client(
            client_addr=("10.1.2.3", 1), base_url="http://testserver:7979", ingress_trusted_proxies=["10.1.2.0/24"]
        )
        response, _ = _rpc(client, "tools/list", headers={"X-Ingress-Path": "/p"})
        assert response.status_code == 200


class TestMcpMount:
    def test_not_mounted_without_api_key(self, make_client, caplog):
        with caplog.at_level(logging.ERROR, logger="labelable.app"):
            client = make_client(api_key=None)
        assert any("no api_key" in r.message and "NOT mounting" in r.message for r in caplog.records)
        # Not mounted at all: the request never reaches an MCP handler
        response, _ = _rpc(client, "tools/list")
        assert response.status_code in (404, 405)

    def test_not_mounted_when_disabled(self, make_client):
        client = make_client(mcp_enabled=False)
        response, _ = _rpc(client, "tools/list", headers=AUTH)
        assert response.status_code in (404, 405)


class TestMcpProtocol:
    def test_initialize_list_and_call(self, make_client):
        client = make_client()

        response, message = _rpc(client, "initialize", INIT_PARAMS, headers=AUTH)
        assert response.status_code == 200
        assert message["result"]["serverInfo"]["name"] == "Labelable"
        from labelable import __version__

        assert message["result"]["serverInfo"]["version"] == __version__

        response, message = _rpc(client, "tools/list", headers=AUTH, id=2)
        assert response.status_code == 200
        names = {t["name"] for t in message["result"]["tools"]}
        assert {"list_printers", "list_templates", "get_template", "print_label", "preview_label"} <= names
        assert "get_job_status" in names

        response, message = _rpc(client, "tools/call", {"name": "list_templates", "arguments": {}}, headers=AUTH, id=3)
        assert response.status_code == 200
        assert message["result"]["isError"] is False
        templates = json.loads(message["result"]["content"][0]["text"])
        assert [t["name"] for t in templates] == ["plain"]

    def test_template_writes_not_registered_by_default(self, make_client):
        _, message = _rpc(make_client(), "tools/list", headers=AUTH)
        names = {t["name"] for t in message["result"]["tools"]}
        assert "create_template" not in names
        assert "update_template" not in names

    def test_template_writes_registered_when_enabled(self, make_client):
        _, message = _rpc(make_client(mcp_allow_template_writes=True), "tools/list", headers=AUTH)
        names = {t["name"] for t in message["result"]["tools"]}
        assert {"create_template", "update_template"} <= names

    def test_tool_failure_is_is_error(self, make_client):
        _, message = _rpc(
            make_client(), "tools/call", {"name": "get_template", "arguments": {"name": "nope"}}, headers=AUTH
        )
        assert message["result"]["isError"] is True
        assert "not found" in message["result"]["content"][0]["text"]

    def test_preview_returns_text_for_jinja(self, make_client):
        _, message = _rpc(
            make_client(),
            "tools/call",
            {"name": "preview_label", "arguments": {"template_name": "plain", "data": {"title": "Hi"}}},
            headers=AUTH,
        )
        assert message["result"]["isError"] is False
        assert message["result"]["content"][0]["text"] == "^XA^FDHi^FS^XZ"

    def test_print_to_offline_printer_reports_queued_and_job_status(self, make_client):
        client = make_client()
        _, message = _rpc(
            client,
            "tools/call",
            {"name": "print_label", "arguments": {"template_name": "plain", "data": {"title": "Hi"}}},
            headers=AUTH,
        )
        assert message["result"]["isError"] is False
        printed = json.loads(message["result"]["content"][0]["text"])
        assert printed["queued"] is True
        assert printed["printer_online"] is False
        assert "offline" in printed["message"]

        _, message = _rpc(
            client,
            "tools/call",
            {"name": "get_job_status", "arguments": {"job_id": printed["job_id"]}},
            headers=AUTH,
            id=2,
        )
        assert message["result"]["isError"] is False
        status = json.loads(message["result"]["content"][0]["text"])
        assert status["job_id"] == printed["job_id"]
        assert status["status"] in {"pending", "printing", "failed", "expired"}
