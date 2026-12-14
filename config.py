from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Config:
    """Single source of truth for Cronometer API and MCP server configuration.

    API base and User-Agent verified against Cronometer Android 4.60.8
    (package com.cronometer.android.gold, versionCode 4216) pulled from SM-S931U1.
    """

    api_base: str = "https://mobile.cronometer.com/api/v2"
    user_agent: str = "Cronometer/4.60.8 (Android)"
    email: str | None = None
    password: str | None = None
    auth_token: str | None = None
    timezone: str = "UTC"
    default_group: str = "Uncategorized"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8787
    mcp_bearer_token: str | None = None
    mcp_oauth_client_id: str = "cronometer-mcp"
    mcp_oauth_client_secret: str | None = None
    mcp_public_url: str | None = None
    debug: bool = False
    http_timeout_s: float = 20.0

    @classmethod
    def from_env(cls) -> "Config":
        def _opt(name: str) -> str | None:
            v = os.getenv(name)
            return v.strip() if v and v.strip() else None

        port_raw = _opt("MCP_PORT")
        port = int(port_raw) if port_raw else 8787
        if not (1 <= port <= 65535):
            raise ValueError(f"Invalid MCP_PORT: {port}")

        api_base = (_opt("CRONOMETER_API_BASE") or "https://mobile.cronometer.com/api/v2").rstrip("/")
        return cls(
            api_base=api_base,
            user_agent=_opt("CRONOMETER_USER_AGENT") or "Cronometer/4.60.8 (Android)",
            email=_opt("CRONOMETER_EMAIL"),
            password=_opt("CRONOMETER_PASSWORD"),
            auth_token=_opt("CRONOMETER_AUTH_TOKEN"),
            timezone=_opt("CRONOMETER_TZ") or "UTC",
            default_group=_opt("CRONOMETER_DEFAULT_GROUP") or "Uncategorized",
            mcp_host=_opt("MCP_HOST") or "127.0.0.1",
            mcp_port=port,
            mcp_bearer_token=_opt("MCP_BEARER_TOKEN"),
            mcp_oauth_client_id=_opt("MCP_OAUTH_CLIENT_ID") or "cronometer-mcp",
            mcp_oauth_client_secret=_opt("MCP_OAUTH_CLIENT_SECRET") or _opt("MCP_BEARER_TOKEN"),
            mcp_public_url=_opt("MCP_PUBLIC_URL"),
            debug=_opt("CRONOMETER_DEBUG") == "1",
        )
