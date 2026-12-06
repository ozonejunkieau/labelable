"""Shared access checks for the REST API, the web UI action routes and MCP.

Two things live here so every entry point applies the same rules:

- Home Assistant Ingress trust. HA's ingress proxy adds an ``X-Ingress-Path``
  header, and requests that carry it have already been authenticated by HA.
  But any client can send that header, so it is only honoured when the TCP
  peer is a trusted ingress proxy *and* the request arrived on the ingress
  HTTP port. Anything else is treated as a plain request.
- API key checking: ``Authorization: Bearer``, ``X-API-Key`` and (REST only)
  the ``api_key`` query parameter.
"""

import ipaddress
import logging
import secrets
from collections.abc import Iterable, Mapping
from typing import Any

from fastapi import HTTPException, Request, status
from starlette.requests import HTTPConnection

from labelable.config import settings

logger = logging.getLogger(__name__)

# The HA supervisor's ingress proxy (hassio_ingress) address on the add-on network
DEFAULT_INGRESS_PROXIES = ["172.30.32.2"]

type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

# Module-level state, set from the config at startup (like the other API modules)
_state: dict[str, Any] = {"api_key": None, "proxies": None, "ingress_port": None}


def parse_proxies(entries: Iterable[str]) -> list[IPNetwork]:
    """Parse trusted proxy addresses (single IPs or CIDR ranges)."""
    return [ipaddress.ip_network(entry.strip(), strict=False) for entry in entries]


def configure(
    api_key: str | None,
    trusted_proxies: Iterable[str] | None = None,
    ingress_port: int | None = None,
) -> None:
    """Set the API key and ingress trust rules (called once at startup)."""
    _state["api_key"] = api_key
    _state["proxies"] = parse_proxies(DEFAULT_INGRESS_PROXIES if trusted_proxies is None else trusted_proxies)
    _state["ingress_port"] = ingress_port


def configured_api_key() -> str | None:
    return _state["api_key"]


def _proxies() -> list[IPNetwork]:
    proxies = _state["proxies"]
    return proxies if proxies is not None else parse_proxies(DEFAULT_INGRESS_PROXIES)


def _ingress_port() -> int:
    port = _state["ingress_port"]
    return port if port is not None else settings.port


def _client_ip(scope: Mapping[str, Any]) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    client = scope.get("client")
    if not client:
        return None
    try:
        ip = ipaddress.ip_address(client[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return ip.ipv4_mapped
    return ip


def _header(scope: Mapping[str, Any], name: bytes) -> str:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return value.decode("latin-1")
    return ""


def ingress_path(scope: Mapping[str, Any]) -> str | None:
    """The ``X-Ingress-Path`` value if the request really came through HA Ingress.

    Returns None when the header is absent, or present but not trustworthy: the
    peer is not a trusted proxy, or the request did not arrive on the ingress
    HTTP port.
    """
    value = _header(scope, b"x-ingress-path")
    if not value:
        return None
    ip = _client_ip(scope)
    server = scope.get("server")
    on_ingress_port = bool(server) and server[1] == _ingress_port()
    if ip is None or not on_ingress_port or not any(ip in net for net in _proxies()):
        logger.warning(
            "Ignoring X-Ingress-Path from %s: not a trusted ingress proxy on the ingress port",
            ip if ip else "unknown client",
        )
        return None
    return value


def extract_key(conn: HTTPConnection, allow_query: bool = True) -> str | None:
    """The API key a request supplied, or None."""
    headers = conn.headers
    if "X-API-Key" in headers:
        return headers["X-API-Key"]
    if "Authorization" in headers:
        auth = headers["Authorization"]
        if auth.startswith("Bearer "):
            return auth[7:]
        return None
    if allow_query and "api_key" in conn.query_params:
        return conn.query_params["api_key"]
    return None


def is_authorized(conn: HTTPConnection, configured_key: str | None, allow_query: bool = True) -> bool:
    """Whether the request may proceed.

    No configured key means open access. Otherwise the request needs a matching
    key, or must have arrived through a genuine HA Ingress proxy.
    """
    if not configured_key:
        return True
    if ingress_path(conn.scope):
        return True
    provided = extract_key(conn, allow_query)
    return bool(provided) and secrets.compare_digest(provided.encode(), configured_key.encode())


async def require_api_key(request: Request) -> None:
    """FastAPI dependency: 401 unless the request is authorized."""
    if not is_authorized(request, configured_api_key()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
            headers={"WWW-Authenticate": "Bearer"},
        )


class McpAuthMiddleware:
    """ASGI wrapper that requires the API key before an MCP request is handled."""

    def __init__(self, app: Any, api_key: str):
        self.app = app
        self.api_key = api_key

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not is_authorized(HTTPConnection(scope), self.api_key, allow_query=False):
            from starlette.responses import JSONResponse

            response = JSONResponse(
                {"error": "unauthorized", "detail": "Invalid or missing API key"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
