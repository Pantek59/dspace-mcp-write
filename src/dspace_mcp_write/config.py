"""Configuration for the write server: ``WriteConfig`` plus env/CLI loaders.

This is an authenticated superset of ``dspace-mcp``'s read-only configuration.
We reuse the parent :class:`~dspace_mcp.config.Config` dataclass and
:func:`~dspace_mcp.config.normalize_base_url`, but reimplement the env/CLI layer
because ``dspace-mcp``'s own loaders hardcode the ``Config`` type, never read the
credentials, and expose a private parser named ``dspace-mcp``.

Two authentication modes are supported:

* **Token mode** — a DSpace-CRIS *Personal Access Token* (``DSPACE_API_TOKEN``
  or ``DSPACE_API_TOKEN_FILE``), a long-lived credential generated on the
  EPerson profile page. This is the preferred mode: no password is stored.
* **Password mode** — the technical account's ``username``/``password`` pair,
  required together unless a token is configured.

A configured token always wins over username/password; leftovers are accepted
(not an error) so MCP-client env blocks can carry both, and the server notes
the precedence on startup. Blank/whitespace variables are treated as unset:
MCPB installers may emit ``""`` for optional string fields. Serving is selected
by ``DSPACE_TRANSPORT`` (stdio | sse | streamable-http) with ``DSPACE_HOST`` /
``DSPACE_PORT`` for the HTTP transports - the stdio default preserves desktop
MCP-client behavior, while the HTTP transports serve container deployments
(e.g. a LibreChat sidecar).

All user-facing strings are in English - this is an international package.
"""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from dspace_mcp.config import Config, normalize_base_url

ENV_BASE_URL = "DSPACE_BASE_URL"
ENV_USERNAME = "DSPACE_USERNAME"
ENV_PASSWORD = "DSPACE_PASSWORD"
ENV_API_TOKEN = "DSPACE_API_TOKEN"
ENV_API_TOKEN_FILE = "DSPACE_API_TOKEN_FILE"
ENV_WRITE_COLLECTIONS = "DSPACE_WRITE_COLLECTIONS"
ENV_UPLOAD_MAX_MB = "DSPACE_UPLOAD_MAX_MB"
ENV_TIMEOUT = "DSPACE_TIMEOUT"
ENV_MAX_RESULTS = "DSPACE_MAX_RESULTS"
ENV_TRANSPORT = "DSPACE_TRANSPORT"
ENV_HOST = "DSPACE_HOST"
ENV_PORT = "DSPACE_PORT"

# Kept in step with dspace_mcp.config; duplicated because the contract permits
# reusing only ``Config`` and ``normalize_base_url`` from that module.
DEFAULT_TIMEOUT = 15.0
DEFAULT_MAX_RESULTS = 50
DEFAULT_UPLOAD_MAX_MB = 100

EXAMPLE_BASE_URL = "https://demo.dspace.org/server"

_N = TypeVar("_N", int, float)


@dataclass(frozen=True)
class WriteConfig(Config):
    """Complete settings for the write server.

    ``Config`` is a frozen dataclass, so this subclass MUST be frozen too - a
    non-frozen dataclass inheriting from a frozen one raises ``TypeError`` at
    class-creation time.

    ``username``/``password`` are inherited from ``Config`` (``str | None``);
    ``api_token`` is the fork's addition. The loaders below guarantee that at
    least one credential set is present: a Personal Access Token (preferred)
    or the username/password pair. When both are configured the token takes
    precedence (``auth_mode == "token"``) and the pair is ignored - accepted
    silently so MCP-client env blocks may carry it. The inherited
    ``enable_write`` flag is deliberately ignored - on this server the presence
    of credentials is the effective opt-in, not that flag.
    """

    write_collections: tuple[str, ...] = ()
    upload_max_mb: int = DEFAULT_UPLOAD_MAX_MB
    #: DSpace-CRIS Personal Access Token (a long-lived profile-page credential).
    api_token: str | None = None
    #: MCP transport: "stdio" (CLI/desktop default), "sse" or "streamable-http"
    #: (container deployments, e.g. a LibreChat sidecar).
    transport: str = "stdio"
    #: Bind address for the HTTP transports (ignored by stdio). Containers need
    #: 0.0.0.0; the default only serves localhost.
    host: str = "127.0.0.1"
    #: TCP port for the HTTP transports (SSE: /sse, HTTP: /mcp).
    port: int = 8000

    @property
    def auth_mode(self) -> str:
        """``"token"`` when a Personal Access Token is configured, else ``"password"``.

        The token always wins over the username/password pair; password login
        is the fallback for instances without the profile-page token feature.
        """
        return "token" if self.api_token else "password"

    @property
    def upload_max_bytes(self) -> int:
        """Upload size limit in bytes (we compare byte counts, not megabytes)."""
        return self.upload_max_mb * 1024 * 1024

    def collection_allowed(self, uuid: str) -> bool:
        """Is writing to ``uuid`` allowed?

        An empty whitelist means "all collections are allowed" (the default);
        otherwise only UUIDs explicitly listed may be written to.
        """
        return not self.write_collections or uuid in self.write_collections


def _missing_base_url_message() -> str:
    return (
        f"No DSpace base URL configured. Set ${ENV_BASE_URL} or pass --base-url, "
        f"e.g. {EXAMPLE_BASE_URL}."
    )


def _no_credentials_message() -> str:
    return (
        "No DSpace credentials configured. This write server requires "
        f"authentication: set ${ENV_API_TOKEN} (a Personal Access Token from "
        "your DSpace profile page) and optionally the "
        f"${ENV_API_TOKEN_FILE} path instead, or both ${ENV_USERNAME} and "
        f"${ENV_PASSWORD}."
    )


def _missing_credential_message(var: str, flag: str, what: str) -> str:
    return (
        f"No DSpace {what} configured. This write server requires "
        f"credentials: set ${var} or pass {flag} with the technical "
        f"account's {what}, or set ${ENV_API_TOKEN} instead."
    )


def _unset_if_blank(raw: str | None) -> str | None:
    """Treat an unset or whitespace-only variable as unset.

    MCPB/MCP-client installers emit empty strings for optional string fields,
    so ``DSPACE_PASSWORD=""`` must mean "not configured", not "a password of
    one space" (or a confusing rejection below).
    """
    if raw is None or not raw.strip():
        return None
    return raw


#: A user may paste the token *with* its ``Bearer `` scheme prefix (copied from
#: a working curl command); strip it so ``Authorization: Bearer …`` is built
#: exactly once, in the client. DSpace itself tolerates a doubled prefix, but a
#: correct client does not rely on that.
_BEARER_PREFIX = re.compile(r"\Abearer\s+", re.IGNORECASE)


def _normalize_token(raw: str) -> str:
    """Trim whitespace and one optional ``Bearer `` scheme prefix."""
    token = _BEARER_PREFIX.sub("", raw.strip(), count=1).strip()
    return token or raw.strip()


def _read_token_file(path: str) -> str:
    """Read the Personal Access Token from ``path`` (trimmed)."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(
            f"Could not read the DSpace API token file {path}: {exc}"
        ) from exc
    if not raw.strip():
        raise ValueError(f"The DSpace API token file {path} is empty.")
    return _normalize_token(raw)


def _resolve_token(value: str | None, file: str | None) -> str | None:
    """Personal Access Token from exactly one source: a value or a file.

    Raises ``ValueError`` when both are configured - that is almost always a
    stale env var next to a new CLI flag, and guessing which one won would be
    the worst outcome for a credential.
    """
    if value is not None and file is not None:
        raise ValueError(
            f"Configure the DSpace token one way only: ${ENV_API_TOKEN} or "
            f"${ENV_API_TOKEN_FILE}, not both."
        )
    token_value = _unset_if_blank(value)
    if token_value is not None:
        return _normalize_token(token_value)
    if file is not None:
        return _read_token_file(file)
    return None


#: MCP transports the server can serve - exactly the ones FastMCP implements.
TRANSPORTS = ("stdio", "sse", "streamable-http")
#: TCP port the HTTP transports listen on when ``DSPACE_PORT`` is not set.
DEFAULT_PORT = 8000


def _resolve_network(
    transport: str | None,
    host: str | None,
    port: str | int | None,
) -> tuple[str, str, int]:
    """Validate transport/host/port; return ``(transport, host, port)``.

    Shared by the env and CLI loaders so both reject the same things with the
    same words. ``stdio`` ignores host/port, but they are validated anyway -
    a bad value is almost always a config typo worth surfacing early.
    """
    resolved_transport = _unset_if_blank(transport) or "stdio"
    if resolved_transport not in TRANSPORTS:
        raise ValueError(
            f"Invalid {ENV_TRANSPORT}: {resolved_transport!r}. Supported "
            f"transports are: {', '.join(TRANSPORTS)}."
        )
    resolved_host = _unset_if_blank(host) or "127.0.0.1"
    if port is None or not str(port).strip():
        resolved_port = DEFAULT_PORT
    else:
        try:
            resolved_port = int(port)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid {ENV_PORT}: {port!r} is not an integer."
            ) from exc
        if not 1 <= resolved_port <= 65535:
            raise ValueError(
                f"Invalid {ENV_PORT}: {resolved_port} is outside 1-65535."
            )
    return resolved_transport, resolved_host, resolved_port


def _parse_collections(raw: str | None) -> tuple[str, ...]:
    """Parse a CSV of collection UUIDs; empty/unset means "all collections"."""
    if raw is None:
        return ()
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _coerce_positive(
    raw: str,
    *,
    label: str,
    converter: Callable[[str], _N],
    kind: str,
) -> _N:
    """Turn a string into a positive number, or say exactly what was wrong."""
    try:
        value = converter(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Invalid value for {label}: {raw!r} is not a valid {kind}."
        ) from exc
    if value <= 0:
        raise ValueError(f"Invalid value for {label}: {value} must be greater than 0.")
    return value


def _positive_from_env(
    env: Mapping[str, str],
    var: str,
    *,
    converter: Callable[[str], _N],
    kind: str,
    default: _N,
) -> _N:
    # A set-but-empty variable is almost always a typo in the MCP client's
    # config, so we surface it rather than silently using the default.
    raw = env.get(var)
    if raw is None:
        return default
    return _coerce_positive(raw, label=var, converter=converter, kind=kind)


def config_from_env(env: Mapping[str, str] | None = None) -> WriteConfig:
    """Build a :class:`WriteConfig` from environment variables.

    Raises ``ValueError`` (English message) when the base URL is missing, or
    when no usable credential set is configured (an API token, or both
    username and password).
    """
    if env is None:
        env = os.environ

    raw_base_url = env.get(ENV_BASE_URL)
    if raw_base_url is None or not raw_base_url.strip():
        raise ValueError(_missing_base_url_message())

    api_token = _resolve_token(env.get(ENV_API_TOKEN), env.get(ENV_API_TOKEN_FILE))

    transport, host, port = _resolve_network(
        env.get(ENV_TRANSPORT), env.get(ENV_HOST), env.get(ENV_PORT)
    )

    username = _unset_if_blank(env.get(ENV_USERNAME))
    username = username.strip() if username is not None else None
    # Password is passed through verbatim: stripping a secret could corrupt
    # a legitimately whitespace-padded password.
    password = _unset_if_blank(env.get(ENV_PASSWORD))

    if api_token is None:
        # Without a token the username/password pair is the only credential:
        # enforce it pairwise, in a stable order (username first), and point
        # at the token alternative when nothing at all is configured.
        if username is None and password is None:
            raise ValueError(_no_credentials_message())
        if username is None:
            raise ValueError(
                _missing_credential_message(ENV_USERNAME, "--username", "username")
            )
        if password is None:
            raise ValueError(
                _missing_credential_message(ENV_PASSWORD, "--password", "password")
            )

    return WriteConfig(
        base_url=normalize_base_url(raw_base_url),
        api_token=api_token,
        # Username/password may be None in token mode - they are ignored there.
        username=username,
        password=password,
        write_collections=_parse_collections(env.get(ENV_WRITE_COLLECTIONS)),
        transport=transport,
        host=host,
        port=port,
        upload_max_mb=_positive_from_env(
            env,
            ENV_UPLOAD_MAX_MB,
            converter=int,
            kind="integer",
            default=DEFAULT_UPLOAD_MAX_MB,
        ),
        timeout=_positive_from_env(
            env, ENV_TIMEOUT, converter=float, kind="number", default=DEFAULT_TIMEOUT
        ),
        max_results=_positive_from_env(
            env,
            ENV_MAX_RESULTS,
            converter=int,
            kind="integer",
            default=DEFAULT_MAX_RESULTS,
        ),
    )


def _build_parser() -> argparse.ArgumentParser:
    from dspace_mcp_write import __version__  # local import: avoid an import cycle

    parser = argparse.ArgumentParser(
        prog="dspace-mcp-write",
        description="Authenticated write MCP server for DSpace 7+ repositories.",
    )
    parser.add_argument(
        "--base-url",
        metavar="URL",
        default=None,
        help=(
            f"Base URL of the DSpace server, e.g. {EXAMPLE_BASE_URL}. "
            f"Defaults to ${ENV_BASE_URL}."
        ),
    )
    parser.add_argument(
        "--transport",
        metavar="TRANSPORT",
        choices=TRANSPORTS,
        default=None,
        help=(
            "MCP transport to serve: stdio (default, for CLI/desktop MCP "
            "clients), sse, or streamable-http (for container deployments, "
            f"e.g. a LibreChat sidecar). Defaults to ${ENV_TRANSPORT}."
        ),
    )
    parser.add_argument(
        "--host",
        metavar="ADDR",
        default=None,
        help=(
            "Bind address for the HTTP transports (stdio ignores it). "
            f"Containers need 0.0.0.0. Defaults to ${ENV_HOST}."
        ),
    )
    parser.add_argument(
        "--port",
        metavar="PORT",
        type=int,
        default=None,
        help=(
            "TCP port for the HTTP transports (SSE serves /sse, HTTP serves "
            f"/mcp). Defaults to {DEFAULT_PORT}, or ${ENV_PORT}."
        ),
    )
    parser.add_argument(
        "--api-token",
        metavar="TOKEN",
        default=None,
        help=(
            "Personal Access Token from your DSpace profile page (DSpace-CRIS "
            f"'Access Token' card). Defaults to ${ENV_API_TOKEN}. Takes "
            "precedence over --username/--password."
        ),
    )
    parser.add_argument(
        "--api-token-file",
        metavar="PATH",
        default=None,
        help=(
            "Read the Personal Access Token from this file instead of the "
            f"process environment (defaults to ${ENV_API_TOKEN_FILE}); keeps "
            "the secret out of the shell history and process list."
        ),
    )
    parser.add_argument(
        "--username",
        metavar="EMAIL",
        default=None,
        help=(
            "EPerson e-mail of the technical account used to authenticate. "
            f"Defaults to ${ENV_USERNAME}. Required together with a password "
            "when no API token is configured."
        ),
    )
    parser.add_argument(
        "--password",
        metavar="PASSWORD",
        default=None,
        help=(
            f"Password for the technical account. Defaults to ${ENV_PASSWORD}. "
            "Only used when --api-token is absent."
        ),
    )
    parser.add_argument(
        "--write-collections",
        metavar="UUIDS",
        default=None,
        help=(
            "Comma-separated collection UUIDs writes are restricted to. "
            f"Empty means all collections. Defaults to ${ENV_WRITE_COLLECTIONS}."
        ),
    )
    parser.add_argument(
        "--upload-max-mb",
        metavar="MB",
        type=int,
        default=None,
        help=(
            f"Reject uploads larger than this many megabytes "
            f"(default: {DEFAULT_UPLOAD_MAX_MB}, or ${ENV_UPLOAD_MAX_MB})."
        ),
    )
    parser.add_argument(
        "--timeout",
        metavar="SECONDS",
        type=float,
        default=None,
        help=(
            f"HTTP request timeout in seconds (default: {DEFAULT_TIMEOUT:g}, "
            f"or ${ENV_TIMEOUT}). Uploads use their own longer timeout."
        ),
    )
    parser.add_argument(
        "--max-results",
        metavar="N",
        type=int,
        default=None,
        help=(
            f"Hard cap on how many objects any read tool may return "
            f"(default: {DEFAULT_MAX_RESULTS}, or ${ENV_MAX_RESULTS})."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"dspace-mcp-write {__version__}"
    )
    return parser


def _resolve_number(
    cli_value: _N | None,
    *,
    label: str,
    env: Mapping[str, str],
    var: str,
    converter: Callable[[str], _N],
    kind: str,
    default: _N,
) -> _N:
    """A CLI flag wins over the environment, which wins over the default."""
    if cli_value is not None:
        if cli_value <= 0:
            raise ValueError(
                f"Invalid value for {label}: {cli_value} must be greater than 0."
            )
        return cli_value
    return _positive_from_env(env, var, converter=converter, kind=kind, default=default)


def parse_args(argv: list[str] | None = None) -> WriteConfig:
    """Build a :class:`WriteConfig` from CLI args, defaulting to the environment.

    Raises ``ValueError`` (English message) when the base URL is missing or no
    usable credential set is configured, or when a numeric option is
    non-positive. Malformed numeric CLI syntax is still rejected by argparse
    itself.
    """
    env: Mapping[str, str] = os.environ
    parser = _build_parser()
    args = parser.parse_args(argv)

    raw_base_url = args.base_url if args.base_url is not None else env.get(ENV_BASE_URL)
    if raw_base_url is None or not raw_base_url.strip():
        raise ValueError(_missing_base_url_message())
    base_url = normalize_base_url(raw_base_url)

    # A CLI flag wins over the matching environment variable; the value/file
    # pair itself is mutually exclusive wherever the pieces come from.
    api_token = _resolve_token(
        args.api_token if args.api_token is not None else env.get(ENV_API_TOKEN),
        (
            args.api_token_file
            if args.api_token_file is not None
            else env.get(ENV_API_TOKEN_FILE)
        ),
    )

    transport, host, port = _resolve_network(
        args.transport if args.transport is not None else env.get(ENV_TRANSPORT),
        args.host if args.host is not None else env.get(ENV_HOST),
        args.port if args.port is not None else env.get(ENV_PORT),
    )

    username_raw = args.username if args.username is not None else env.get(ENV_USERNAME)
    username = _unset_if_blank(username_raw)
    username = username.strip() if username is not None else None

    password_raw = args.password if args.password is not None else env.get(ENV_PASSWORD)
    password = _unset_if_blank(password_raw)

    if api_token is None:
        if username is None and password is None:
            raise ValueError(_no_credentials_message())
        if username is None:
            raise ValueError(
                _missing_credential_message(ENV_USERNAME, "--username", "username")
            )
        if password is None:
            raise ValueError(
                _missing_credential_message(ENV_PASSWORD, "--password", "password")
            )

    raw_collections = (
        args.write_collections
        if args.write_collections is not None
        else env.get(ENV_WRITE_COLLECTIONS)
    )

    return WriteConfig(
        base_url=base_url,
        api_token=api_token,
        # Username/password may be None in token mode - they are ignored there.
        username=username,
        password=password,
        write_collections=_parse_collections(raw_collections),
        transport=transport,
        host=host,
        port=port,
        upload_max_mb=_resolve_number(
            args.upload_max_mb,
            label="--upload-max-mb",
            env=env,
            var=ENV_UPLOAD_MAX_MB,
            converter=int,
            kind="integer",
            default=DEFAULT_UPLOAD_MAX_MB,
        ),
        timeout=_resolve_number(
            args.timeout,
            label="--timeout",
            env=env,
            var=ENV_TIMEOUT,
            converter=float,
            kind="number",
            default=DEFAULT_TIMEOUT,
        ),
        max_results=_resolve_number(
            args.max_results,
            label="--max-results",
            env=env,
            var=ENV_MAX_RESULTS,
            converter=int,
            kind="integer",
            default=DEFAULT_MAX_RESULTS,
        ),
    )
