"""Politica de enderecos de API: para onde a chave do ambiente pode ir."""

from __future__ import annotations

import os
import urllib.parse

OFFICIAL_HOSTS: dict[str, str] = {
    "openai": "api.openai.com",
    "anthropic": "api.anthropic.com",
    "gemini": "generativelanguage.googleapis.com",
}
LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
ALLOWED_HOSTS_ENV = "VERIFY_BRIDGE_ALLOWED_HOSTS"


def _parse(base_url: str) -> tuple[str, str, int | None]:
    try:
        parsed = urllib.parse.urlsplit(base_url)
        # .port levanta ValueError se a porta nao for um numero valido.
        return parsed.scheme.lower(), (parsed.hostname or "").lower(), parsed.port
    except ValueError:
        return "", "", None


def _owner_allowed() -> set[str]:
    """Hosts liberados pelo dono da maquina (separados por virgula)."""
    return {h.strip().lower() for h in os.environ.get(ALLOWED_HOSTS_ENV, "").split(",") if h.strip()}


def env_key_allowed(provider: str, base_url: str) -> bool:
    """A chave do ambiente so vai, por HTTPS, ao host oficial ou liberado."""
    if not base_url:
        return True
    scheme, host, port = _parse(base_url)
    if scheme != "https" or not host:
        return False
    if host == OFFICIAL_HOSTS.get(provider):
        return port in (None, 443)
    return host in _owner_allowed()


def agent_url_allowed(provider: str, base_url: str) -> bool:
    """Enderecos que um agente (via MCP) pode escolher."""
    scheme, host, _ = _parse(base_url)
    local = scheme in ("http", "https") and host in LOCAL_HOSTS
    return local or env_key_allowed(provider, base_url)
