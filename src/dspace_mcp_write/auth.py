"""Authentication engine for the DSpace write client (CSRF + JWT handshake).

This module holds the *pure* pieces of the auth layer:

* :func:`same_origin` — the origin check that decides whether the JWT and the
  CSRF token may be attached to a request (spec D8). Getting this wrong leaks
  the bearer token to redirect targets (S3/CDN) or over plaintext, so the check
  compares the **full** origin (scheme + host + port), not just the host.
* :func:`csrf_token_from_response` — reads the rotating CSRF token from the
  response header ``DSPACE-XSRF-TOKEN`` (the source of truth — not the cookie).
* :func:`login_handshake` — the CSRF ``GET`` + login ``POST`` sequence that
  yields the ``Authorization: Bearer …`` JWT (spec D8).
* :func:`bearer_header` / :data:`AUTH_SCHEME` — the ``Authorization`` header
  format shared by both auth modes.
* :func:`verify_token` — the DSpace-CRIS Personal Access Token self-check.

Token mode: the profile-page Personal Access Token (DSpace-CRIS "machine
token", a long-lived JWT) is used *as* the ``Authorization: Bearer …``
credential — there is no login exchange. :func:`verify_token` validates it
against ``GET /api/authn/status`` once at startup and reports the acting
EPerson, so a revoked token fails loudly instead of quietly acting as
anonymous.

The event hooks themselves are bound methods on ``WriteClient`` because they
need instance state (the current JWT and CSRF token); they live in
``client.py``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import httpx
from dspace_mcp.client import DSpaceError

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable

#: Authorization scheme DSpace expects (RFC 6750 bearer) — used by both modes.
#: The login JWT arrives as ``Authorization: Bearer …`` and is stored verbatim;
#: a Personal Access Token is wrapped with this scheme by :func:`bearer_header`.
AUTH_SCHEME = "Bearer"

#: Response header carrying the (rotating) CSRF token — the source of truth.
CSRF_HEADER = "DSPACE-XSRF-TOKEN"
#: Cookie name DSpace also sets the token in (HttpOnly). We do NOT read this;
#: it is documented here so nobody wires the client to the cookie jar by
#: mistake (spec D8 — the header is authoritative, the cookie is fragile).
CSRF_COOKIE = "DSPACE-XSRF-COOKIE"
#: Request header we echo the token back on for mutating/login requests.
CSRF_REQUEST_HEADER = "X-XSRF-TOKEN"

#: Login-path suffixes whose requests MUST bypass the 401-retry override, so a
#: failed login cannot recurse into ``login()`` forever (spec D9).
LOGIN_PATHS = ("/security/csrf", "/authn/status", "/authn/login")

#: Default port per scheme, used to normalise ``httpx.URL.port`` (which is
#: ``None`` for the scheme's default port).
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _port_or_default(url: httpx.URL) -> int | None:
    """Return the URL's port, substituting the scheme default when implicit."""
    if url.port is not None:
        return url.port
    return _DEFAULT_PORTS.get(url.scheme)


def same_origin(url: httpx.URL, base: httpx.URL) -> bool:
    """Is ``url`` the same security origin as ``base`` (scheme + host + port)?

    Mirrors httpx's own redirect credential rules (spec D8):

    * identical scheme, host and port → same origin;
    * the one allowed exception is a same-host ``http`` → ``https`` *upgrade*
      on default ports (base is plain ``http``, request upgraded to ``https``).

    Every other case — a different host, an ``https`` → ``http`` *downgrade*
    on the same host, or a different port (a sidecar) — is a different origin.
    Host-only comparison would wrongly attach the JWT in exactly those leaky
    cases, which is the whole point of this function.
    """
    if url.host != base.host:
        return False
    url_port = _port_or_default(url)
    base_port = _port_or_default(base)
    if url.scheme == base.scheme:
        return url_port == base_port
    # Allow ONLY an http->https upgrade on the same host / default ports.
    if base.scheme == "http" and url.scheme == "https":
        return base_port == 80 and url_port == 443
    return False


def csrf_token_from_response(resp: httpx.Response) -> str | None:
    """Read the CSRF token from the ``DSPACE-XSRF-TOKEN`` response header."""
    token = resp.headers.get(CSRF_HEADER)
    return token or None


async def login_handshake(
    http: httpx.AsyncClient,
    base_api_url: str,
    username: str,
    password: str,
    get_csrf_token: Callable[[httpx.Response], str | None],
) -> tuple[str, str | None]:
    """Run the CSRF + login handshake and return ``(jwt, latest_csrf)``.

    1. ``GET {api}/security/csrf`` (DSpace 7.5+). On ``404`` (7.0–7.4) fall back
       to ``GET {api}/authn/status``, which also emits the token header.
    2. ``POST {api}/authn/login`` with form body ``user=…&password=…`` and the
       ``X-XSRF-TOKEN`` header. On success the JWT arrives in the response
       header ``Authorization: Bearer …`` — returned **verbatim**, prefix and
       all, so the caller stores exactly what the server expects back.

    The caller MUST have cleared any stale JWT before calling this, so these
    requests do not carry an expired bearer token (spec D9).
    """
    api = base_api_url.rstrip("/")
    try:
        csrf_resp = await http.get(f"{api}/security/csrf")
        if csrf_resp.status_code == 404:
            # /security/csrf exists only on 7.5+; on 7.0–7.4 this cheap GET
            # returns the same DSPACE-XSRF-TOKEN header.
            csrf_resp = await http.get(f"{api}/authn/status")
        csrf = get_csrf_token(csrf_resp)
        headers: dict[str, str] = {}
        if csrf:
            headers[CSRF_REQUEST_HEADER] = csrf
        login_resp = await http.post(
            f"{api}/authn/login",
            data={"user": username, "password": password},
            headers=headers,
        )
    except httpx.HTTPError as exc:
        # Convert a transport-level failure into a clean, model-facing error
        # rather than leaking an httpx traceback up through the retry path.
        raise DSpaceError(
            "Could not reach the DSpace authentication endpoint."
        ) from exc

    if login_resp.status_code >= 400:
        error = DSpaceError(
            "Login failed: the configured account was rejected by the "
            f"repository (HTTP {login_resp.status_code}). Check "
            "DSPACE_USERNAME and DSPACE_PASSWORD."
        )
        error.status = login_resp.status_code
        raise error

    jwt = login_resp.headers.get("Authorization")
    if not jwt:
        raise DSpaceError(
            "Login succeeded but returned no authentication token; the "
            "account may be disabled or the server may not accept password "
            "login."
        )

    # The login response often carries a freshly rotated CSRF token; prefer it.
    rotated = get_csrf_token(login_resp)
    return jwt, (rotated or csrf)


def bearer_header(token: str) -> str:
    """Assemble the ``Authorization`` header value from a *bare* token.

    DSpace strips the scheme leniently (``authHeader.replace("Bearer", "")``),
    but we build a formally correct ``Bearer <token>`` header and never rely on
    server leniency. Whatever feeds this (env var, token file) must already be
    bare — ``config._normalize_token`` strips a pasted prefix at the boundary.
    """
    return f"{AUTH_SCHEME} {token}"


def _token_rejected_message(where: str, status: int | None) -> str:
    """One source of the actionable "your token was refused" wording."""
    detail = f" (HTTP {status})" if status is not None else ""
    return (
        "Authentication failed: the repository rejected the configured "
        f"Personal Access Token for {where}{detail}. The token is invalid, "
        "expired or revoked — generate a new one on your DSpace profile page "
        "(DSpace-CRIS: 'Access Token' card), or configure DSPACE_USERNAME and "
        "DSPACE_PASSWORD instead."
    )


async def verify_token(http: httpx.AsyncClient, base_api_url: str) -> str | None:
    """Validate a Personal Access Token and return the acting EPerson UUID.

    Token-mode counterpart of :func:`login_handshake`: the credential is
    static, so instead of a login exchange we ask ``GET {api}/authn/status``
    with the ``Authorization: Bearer …`` header (already configured on
    ``http`` or injected by the request hook). Requires ``authenticated: true``
    and records the embedded EPerson so the operator can see *whose* rights
    the server acts with. Success responses also carry a CSRF header, which
    the client's response hook captures — the read path is thus primed for
    later writes.

    Raises :class:`DSpaceError` with actionable text on any refusal.
    """
    api = base_api_url.rstrip("/")
    try:
        response = await http.get(f"{api}/authn/status")
    except httpx.HTTPError as exc:
        # Transport-level failures read exactly like login_handshake's.
        raise DSpaceError(
            "Could not reach the DSpace authentication endpoint."
        ) from exc

    if response.status_code >= 400:
        error = DSpaceError(
            _token_rejected_message("/authn/status", response.status_code)
        )
        error.status = response.status_code
        raise error

    try:
        payload = response.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise DSpaceError(
            "The repository accepted the Personal Access Token but returned "
            "an unparsable /authn/status body."
        ) from exc

    if not isinstance(payload, dict) or payload.get("authenticated") is not True:
        # A 200 with authenticated:false is DSpace's polite "not really "
        # "logged in" — e.g. an IP-authenticated anonymous context. Treat it
        # like a refusal: we cannot act as the intended EPerson.
        error = DSpaceError(_token_rejected_message("/authn/status", None))
        error.status = response.status_code
        raise error

    embedded = payload.get("_embedded")
    eperson = embedded.get("eperson") if isinstance(embedded, dict) else None
    uuid = eperson.get("uuid") if isinstance(eperson, dict) else None
    return str(uuid) if uuid else None
