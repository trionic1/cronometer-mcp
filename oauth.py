from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route


def _public_origin(request: Request, configured_url: str | None) -> str:
    if configured_url:
        return configured_url.rstrip("/")
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "https"
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "127.0.0.1"
    # Tailscale Funnel terminates TLS and forwards HTTP internally; trust x-forwarded-proto or force https for *.ts.net
    if host.endswith(".ts.net"):
        proto = "https"
    return f"{proto}://{host}".rstrip("/")


class OAuthStore:
    """Minimal self-contained OAuth 2.0 store (Auth Code + PKCE + Refresh + Client Credentials).

    Persists issued access/refresh tokens to %LOCALAPPDATA%/cronometer-mcp/oauth-tokens.json
    so server restarts don't force Gemini to re-authorize.
    """

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        static_bearer: str | None = None,
        public_url: str | None = None,
        access_ttl_s: int = 30 * 24 * 3600,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.static_bearer = static_bearer
        self.public_url = public_url
        self.access_ttl_s = access_ttl_s
        self._codes: dict[str, dict[str, Any]] = {}
        self._dynamic_clients: dict[str, dict[str, Any]] = {}
        self._failed_auth: dict[str, list[float]] = {}
        cache_dir = Path(os.getenv("LOCALAPPDATA") or tempfile.gettempdir()) / "cronometer-mcp"
        self._tokens_path = cache_dir / "oauth-tokens.json"
        self._tokens: dict[str, dict[str, Any]] = self._load_tokens()

    def _load_tokens(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self._tokens_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                now = time.time()
                return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("exp", 0) > now}
        except (OSError, ValueError):
            pass
        return {}

    def _save_tokens(self) -> None:
        try:
            self._tokens_path.parent.mkdir(parents=True, exist_ok=True)
            self._tokens_path.write_text(json.dumps(self._tokens), encoding="utf-8")
        except OSError:
            pass

    def _issue_tokens(self, client_id: str, scope: str = "mcp") -> dict[str, Any]:
        now = time.time()
        access_token = secrets.token_urlsafe(32)
        refresh_token = secrets.token_urlsafe(32)
        self._tokens[access_token] = {"kind": "access", "client_id": client_id, "scope": scope, "exp": now + self.access_ttl_s}
        self._tokens[refresh_token] = {"kind": "refresh", "client_id": client_id, "scope": scope, "exp": now + 90 * 24 * 3600}
        self._save_tokens()
        return {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": self.access_ttl_s,
            "refresh_token": refresh_token,
            "scope": scope,
        }

    def verify_bearer(self, token: str) -> bool:
        if not token:
            return False
        if self.static_bearer and hmac.compare_digest(token, self.static_bearer):
            return True
        rec = self._tokens.get(token)
        if not rec or rec.get("kind") != "access":
            return False
        if rec.get("exp", 0) <= time.time():
            self._tokens.pop(token, None)
            self._save_tokens()
            return False
        return True

    def verify_client(self, client_id: str, client_secret: str | None) -> bool:
        if hmac.compare_digest(client_id, self.client_id):
            if client_secret is None:
                return False
            return hmac.compare_digest(client_secret, self.client_secret)
        dyn = self._dynamic_clients.get(client_id)
        if dyn:
            expected = dyn.get("client_secret")
            if expected is None:
                return True
            return client_secret is not None and hmac.compare_digest(client_secret, str(expected))
        return False

    def is_known_client_id(self, client_id: str) -> bool:
        return hmac.compare_digest(client_id, self.client_id) or client_id in self._dynamic_clients

    @staticmethod
    def _is_valid_redirect_uri(uri: str) -> bool:
        try:
            parsed = urlparse(uri)
        except Exception:
            return False
        if parsed.scheme == "https" and bool(parsed.netloc):
            return True
        if parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1"):
            return True
        return False

    @staticmethod
    def _client_ip(request: Request) -> str:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            return xff.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _is_rate_limited(self, ip: str) -> bool:
        now = time.time()
        window = 300.0
        recent = [t for t in self._failed_auth.get(ip, []) if now - t < window]
        if recent:
            self._failed_auth[ip] = recent
        else:
            self._failed_auth.pop(ip, None)
        return len(recent) >= 5

    def _record_failed_auth(self, ip: str) -> None:
        now = time.time()
        bucket = [t for t in self._failed_auth.get(ip, []) if now - t < 300.0]
        bucket.append(now)
        self._failed_auth[ip] = bucket

    @staticmethod
    def _verify_pkce(verifier: str, challenge: str, method: str) -> bool:
        if not challenge:
            return True
        if not verifier:
            return False
        m = (method or "S256").upper()
        if m == "S256":
            digest = hashlib.sha256(verifier.encode("ascii")).digest()
            computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
            return hmac.compare_digest(computed, challenge)
        if m == "PLAIN":
            return hmac.compare_digest(verifier, challenge)
        return False

    def routes(self) -> list[Route]:
        async def protected_resource_metadata(request: Request) -> JSONResponse:
            origin = _public_origin(request, self.public_url)
            return JSONResponse(
                {
                    "resource": f"{origin}/mcp",
                    "authorization_servers": [origin],
                    "bearer_methods_supported": ["header"],
                    "scopes_supported": ["mcp"],
                }
            )

        async def authorization_server_metadata(request: Request) -> JSONResponse:
            origin = _public_origin(request, self.public_url)
            return JSONResponse(
                {
                    "issuer": origin,
                    "authorization_endpoint": f"{origin}/oauth/authorize",
                    "token_endpoint": f"{origin}/oauth/token",
                    "registration_endpoint": f"{origin}/oauth/register",
                    "response_types_supported": ["code"],
                    "grant_types_supported": ["authorization_code", "refresh_token", "client_credentials"],
                    "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"],
                    "code_challenge_methods_supported": ["S256", "plain"],
                    "scopes_supported": ["mcp"],
                }
            )

        async def register_client(request: Request) -> JSONResponse:
            try:
                body = await request.json()
            except ValueError:
                return JSONResponse({"error": "invalid_request"}, status_code=400)
            redirect_uris = body.get("redirect_uris") or []
            if not isinstance(redirect_uris, list) or any(not isinstance(u, str) or not self._is_valid_redirect_uri(u) for u in redirect_uris):
                return JSONResponse({"error": "invalid_redirect_uri"}, status_code=400)
            if len(self._dynamic_clients) >= 64:
                oldest = next(iter(self._dynamic_clients))
                self._dynamic_clients.pop(oldest, None)
            cid = f"crono-{secrets.token_urlsafe(12)}"
            csec = secrets.token_urlsafe(24)
            self._dynamic_clients[cid] = {
                "client_id": cid,
                "client_secret": csec,
                "redirect_uris": redirect_uris,
            }
            return JSONResponse(
                {
                    "client_id": cid,
                    "client_secret": csec,
                    "client_id_issued_at": int(time.time()),
                    "client_secret_expires_at": 0,
                    "redirect_uris": body.get("redirect_uris") or [],
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                    "token_endpoint_auth_method": body.get("token_endpoint_auth_method") or "client_secret_post",
                },
                status_code=201,
            )

        async def authorize_get(request: Request) -> HTMLResponse:
            q = request.query_params
            client_id = q.get("client_id", "")
            redirect_uri = q.get("redirect_uri", "")
            state = q.get("state", "")
            code_challenge = q.get("code_challenge", "")
            code_challenge_method = q.get("code_challenge_method", "S256")
            scope = q.get("scope", "mcp")
            err = q.get("err", "")

            if not redirect_uri or not self._is_valid_redirect_uri(redirect_uri):
                return HTMLResponse("<h3>Invalid or missing redirect_uri</h3>", status_code=400)
            if client_id and not self.is_known_client_id(client_id):
                # Allow authorization only if user knows the server secret on submit
                pass

            err_html = f'<p style="color:#ff6b6b;margin:0 0 12px 0;">{html.escape(err)}</p>' if err else ""
            page = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Authorize Cronometer MCP</title></head>
<body style="background:#0f1115;color:#eef1f6;font-family:system-ui,-apple-system,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;">
<form method="post" action="/oauth/authorize" style="background:#181b22;border:1px solid #2b303c;border-radius:14px;padding:28px;max-width:380px;width:90%;">
  <h2 style="margin:0 0 8px 0;font-size:20px;">Authorize Cronometer MCP</h2>
  <p style="color:#9aa3b2;font-size:14px;margin:0 0 18px 0;">Enter your <b>MCP_OAUTH_CLIENT_SECRET</b> from <code>.env</code> to allow this AI connector to access your Cronometer diary.</p>
  {err_html}
  <input type="hidden" name="client_id" value="{html.escape(client_id)}">
  <input type="hidden" name="redirect_uri" value="{html.escape(redirect_uri)}">
  <input type="hidden" name="state" value="{html.escape(state)}">
  <input type="hidden" name="code_challenge" value="{html.escape(code_challenge)}">
  <input type="hidden" name="code_challenge_method" value="{html.escape(code_challenge_method)}">
  <input type="hidden" name="scope" value="{html.escape(scope)}">
  <input type="password" name="passcode" placeholder="MCP_OAUTH_CLIENT_SECRET" required autofocus
    style="width:100%;box-sizing:border-box;padding:11px 12px;border-radius:8px;border:1px solid #353b4a;background:#0f1115;color:#fff;font-size:14px;margin-bottom:14px;">
  <button type="submit" style="width:100%;padding:11px;border-radius:8px;border:0;background:#ff7a18;color:#fff;font-weight:600;font-size:15px;cursor:pointer;">Approve &amp; Connect</button>
</form></body></html>"""
            return HTMLResponse(page)

        async def authorize_post(request: Request) -> RedirectResponse | HTMLResponse:
            form = await request.form()
            passcode = str(form.get("passcode") or "")
            client_id = str(form.get("client_id") or self.client_id)
            redirect_uri = str(form.get("redirect_uri") or "")
            state = str(form.get("state") or "")
            code_challenge = str(form.get("code_challenge") or "")
            code_challenge_method = str(form.get("code_challenge_method") or "S256")
            scope = str(form.get("scope") or "mcp")

            if not redirect_uri or not self._is_valid_redirect_uri(redirect_uri):
                return HTMLResponse("<h3>Invalid or missing redirect_uri</h3>", status_code=400)

            ip = self._client_ip(request)
            if self._is_rate_limited(ip):
                return HTMLResponse("<h3>Too many failed attempts. Try again in 5 minutes.</h3>", status_code=429)

            if not hmac.compare_digest(passcode, self.client_secret):
                self._record_failed_auth(ip)
                params = urlencode(
                    {
                        "client_id": client_id,
                        "redirect_uri": redirect_uri,
                        "state": state,
                        "code_challenge": code_challenge,
                        "code_challenge_method": code_challenge_method,
                        "scope": scope,
                        "err": "Invalid MCP_OAUTH_CLIENT_SECRET",
                    }
                )
                return RedirectResponse(f"/oauth/authorize?{params}", status_code=303)

            now = time.time()
            self._codes = {k: v for k, v in self._codes.items() if v.get("exp", 0) > now}
            code = secrets.token_urlsafe(32)
            self._codes[code] = {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": code_challenge,
                "code_challenge_method": code_challenge_method,
                "scope": scope,
                "exp": time.time() + 300,
            }
            sep = "&" if "?" in redirect_uri else "?"
            qp: dict[str, str] = {"code": code}
            if state:
                qp["state"] = state
            return RedirectResponse(f"{redirect_uri}{sep}{urlencode(qp)}", status_code=303)

        async def token_endpoint(request: Request) -> JSONResponse:
            ct = (request.headers.get("content-type") or "").lower()
            if "application/json" in ct:
                try:
                    data = await request.json()
                except ValueError:
                    return JSONResponse({"error": "invalid_request"}, status_code=400)
            else:
                form = await request.form()
                data = {k: str(v) for k, v in form.items()}

            client_id = str(data.get("client_id") or "")
            client_secret: str | None = data.get("client_secret")
            if client_secret is not None:
                client_secret = str(client_secret)

            auth_hdr = request.headers.get("authorization") or ""
            if auth_hdr.lower().startswith("basic "):
                try:
                    decoded = base64.b64decode(auth_hdr[6:].strip()).decode("utf-8")
                    if ":" in decoded:
                        cid_b, csec_b = decoded.split(":", 1)
                        client_id = client_id or cid_b
                        client_secret = client_secret if client_secret is not None else csec_b
                except Exception:
                    return JSONResponse({"error": "invalid_client"}, status_code=401)

            grant_type = str(data.get("grant_type") or "")

            if grant_type == "authorization_code":
                code = str(data.get("code") or "")
                rec = self._codes.pop(code, None)
                if not rec or rec.get("exp", 0) <= time.time():
                    return JSONResponse({"error": "invalid_grant", "error_description": "Invalid or expired code"}, status_code=400)

                verifier = str(data.get("code_verifier") or "")
                if not self._verify_pkce(verifier, str(rec.get("code_challenge") or ""), str(rec.get("code_challenge_method") or "S256")):
                    return JSONResponse({"error": "invalid_grant", "error_description": "PKCE verification failed"}, status_code=400)

                # Verify client secret if provided, or for confidential static client
                if client_secret is not None and not self.verify_client(client_id or rec["client_id"], client_secret):
                    return JSONResponse({"error": "invalid_client"}, status_code=401)

                return JSONResponse(self._issue_tokens(rec["client_id"], str(rec.get("scope") or "mcp")))

            if grant_type == "refresh_token":
                rt = str(data.get("refresh_token") or "")
                rec = self._tokens.get(rt)
                if not rec or rec.get("kind") != "refresh" or rec.get("exp", 0) <= time.time():
                    return JSONResponse({"error": "invalid_grant"}, status_code=400)
                return JSONResponse(self._issue_tokens(str(rec.get("client_id") or self.client_id), str(rec.get("scope") or "mcp")))

            if grant_type == "client_credentials":
                if not self.verify_client(client_id, client_secret):
                    return JSONResponse({"error": "invalid_client"}, status_code=401)
                return JSONResponse(self._issue_tokens(client_id, str(data.get("scope") or "mcp")))

            return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)

        return [
            Route("/.well-known/oauth-protected-resource", protected_resource_metadata, methods=["GET"]),
            Route("/.well-known/oauth-protected-resource/mcp", protected_resource_metadata, methods=["GET"]),
            Route("/.well-known/oauth-authorization-server", authorization_server_metadata, methods=["GET"]),
            Route("/oauth/register", register_client, methods=["POST"]),
            Route("/oauth/authorize", authorize_get, methods=["GET"]),
            Route("/oauth/authorize", authorize_post, methods=["POST"]),
            Route("/oauth/token", token_endpoint, methods=["POST"]),
        ]
