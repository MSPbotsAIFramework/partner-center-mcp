import asyncio
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any

import httpx

from ._json import error_envelope

_TIMEOUT = httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=5.0)
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_MAX_RETRIES = 3
_MAX_BACKOFF_SECONDS = 20.0

# One shared connection pool for the process lifetime. No credentials are
# ever stored on it — the access token is passed per-request via headers and
# per-instance state, so this is safe to share across tenants/requests (see
# server.py's contextvar-based credential isolation, which is what actually
# keeps tenants apart).
class RejectCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False

    def return_ok(self, cookie, request):
        return False


_http_client: httpx.AsyncClient | None = None


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False, cookies=CookieJar(policy=RejectCookies()))
    return _http_client


# status_code -> (error code, retryable). status_code 0 means a network/
# connection-level failure (no response at all).
_STATUS_TO_CODE: dict[int, tuple[str, bool]] = {
    0: ("upstream_error", True),
    400: ("invalid_argument", False),
    401: ("unauthorized", False),
    403: ("unauthorized", False),
    404: ("not_found", False),
    422: ("invalid_argument", False),
    429: ("rate_limited", True),
}


def _classify(status_code: int) -> tuple[str, bool]:
    if status_code in _STATUS_TO_CODE:
        return _STATUS_TO_CODE[status_code]
    if status_code >= 500:
        return "upstream_error", True
    return "invalid_argument", False


class PartnerCenterError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(f"Partner Center API error {status_code}: {message}")

    def to_envelope(self) -> str:
        code, retryable = _classify(self.status_code)
        return error_envelope(code, self.message, retryable)


class PartnerCenterClient:
    """Async httpx client wrapping the Microsoft Partner Center REST API.

    This service never performs the App+User OAuth exchange itself — the
    caller (gateway/connector layer) is expected to have already obtained a
    valid access token for resource https://api.partnercenter.microsoft.com
    and forwards it per request via the X-PartnerCenter-Token header. This
    client only forwards that token as a Bearer credential; it never sees
    the Client ID, Client Secret, Tenant ID, or Refresh Token used to obtain
    it (see docs/tickets/PRD-21573.md Decisions).

    Reuses the module-level connection pool (see _get_http_client) across
    every call made through this instance, rather than opening a new
    connection per request.
    """

    def __init__(self, access_token: str, base_url: str):
        self._token = access_token
        self._base_url = base_url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }

    def _clean_params(self, params: dict | None) -> dict:
        if not params:
            return {}
        return {k: v for k, v in params.items() if v is not None}

    async def get(self, path: str, params: dict | None = None) -> Any:
        return await self._request("GET", path, params=params)

    async def patch(self, path: str, body: Any) -> Any:
        return await self._request("PATCH", path, json_body=body)

    async def _request(
        self, method: str, path: str, params: dict | None = None, json_body: Any = None
    ) -> Any:
        client = _get_http_client()
        url = f"{self._base_url}{path}"
        headers = self._headers()
        params = self._clean_params(params)

        last_exc: Exception | None = None
        for attempt in range(_MAX_RETRIES + 1):
            try:
                resp = await client.request(
                    method, url, headers=headers, params=params, json=json_body
                )
            except httpx.RequestError as e:
                last_exc = e
                if attempt < _MAX_RETRIES:
                    await asyncio.sleep(min(2**attempt, _MAX_BACKOFF_SECONDS))
                    continue
                raise PartnerCenterError(0, f"{e or type(e).__name__} (url={url})") from e

            if resp.status_code in _RETRYABLE_STATUS and attempt < _MAX_RETRIES:
                delay = self._retry_delay(resp, attempt)
                await asyncio.sleep(delay)
                continue

            self._raise_for_status(resp)
            return self._parse_body(resp)

        # Unreachable in practice (loop always returns or raises above), but
        # keeps type checkers happy and guards against future edits.
        if last_exc:
            raise PartnerCenterError(0, f"{last_exc}") from last_exc
        raise PartnerCenterError(0, "request failed with no response")

    def _retry_delay(self, resp: httpx.Response, attempt: int) -> float:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                return min(float(retry_after), _MAX_BACKOFF_SECONDS)
            except ValueError:
                pass
        return min(2**attempt, _MAX_BACKOFF_SECONDS)

    def _parse_body(self, resp: httpx.Response) -> Any:
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return {"raw_response": resp.text}

    def _raise_for_status(self, resp: httpx.Response) -> None:
        if resp.status_code >= 300:
            try:
                detail = resp.json()
                if isinstance(detail, dict):
                    msg = detail.get("message") or detail.get("description") or detail.get("error") or str(detail)
                else:
                    msg = str(detail)
            except ValueError:
                msg = resp.text
            raise PartnerCenterError(resp.status_code, msg)


def _redact_passwords(value: Any) -> Any:
    """Drop any `password` field (e.g. passwordProfile.password of a created/read user) from a response before it
    reaches the model."""
    if isinstance(value, dict):
        return {k: _redact_passwords(v) for k, v in value.items() if k.lower() != "password"}
    if isinstance(value, list):
        return [_redact_passwords(v) for v in value]
    return value


class GeneratedClient:
    """Adapter for the spec-generated tools (tools/generated.py): one generic request, sent exactly once (no retries),
    so a write can never run twice. Uses the same per-request token and base URL as the hand-written tools."""

    def __init__(self, client: "PartnerCenterClient | None") -> None:
        self._client = client

    async def request(self, method: str, path: str, *, params=None, json_body=None, headers=None, **_unused: Any) -> Any:
        c = self._client
        if c is None:
            raise PartnerCenterError(401, "No Partner Center access token bound to this request")
        if not path.startswith("/"):
            raise PartnerCenterError(400, "Invalid path")
        try:
            resp = await _get_http_client().request(
                method,
                f"{c._base_url}{path}",  # noqa: SLF001 - same module
                headers={**c._headers(), **(headers or {})},  # noqa: SLF001
                params=c._clean_params(params),  # noqa: SLF001
                json=json_body,
            )
        except httpx.RequestError as e:
            raise PartnerCenterError(0, f"{type(e).__name__} calling Partner Center") from e
        c._raise_for_status(resp)  # noqa: SLF001
        return _redact_passwords(c._parse_body(resp))  # noqa: SLF001
