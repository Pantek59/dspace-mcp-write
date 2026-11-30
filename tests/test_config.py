"""Tests for the write server's configuration layer."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from conftest import make_config
from dspace_mcp_write.config import (
    DEFAULT_UPLOAD_MAX_MB,
    config_from_env,
    parse_args,
)

_CONFIG_ENV_VARS = (
    "DSPACE_BASE_URL",
    "DSPACE_USERNAME",
    "DSPACE_PASSWORD",
    "DSPACE_API_TOKEN",
    "DSPACE_API_TOKEN_FILE",
    "DSPACE_WRITE_COLLECTIONS",
    "DSPACE_UPLOAD_MAX_MB",
    "DSPACE_TIMEOUT",
    "DSPACE_MAX_RESULTS",
    "DSPACE_TRANSPORT",
    "DSPACE_HOST",
    "DSPACE_PORT",
)


def _base_env(**overrides: str) -> dict[str, str]:
    env = {
        "DSPACE_BASE_URL": "https://dspace.example.org/server",
        "DSPACE_USERNAME": "tech@example.org",
        "DSPACE_PASSWORD": "secret",
    }
    env.update(overrides)
    return env


# --- config_from_env: happy path ------------------------------------------


def test_config_from_env_minimal() -> None:
    cfg = config_from_env(_base_env())
    assert cfg.base_url == "https://dspace.example.org/server"
    assert cfg.username == "tech@example.org"
    assert cfg.password == "secret"
    assert cfg.write_collections == ()
    assert cfg.upload_max_mb == DEFAULT_UPLOAD_MAX_MB


def test_config_from_env_normalizes_base_url() -> None:
    # normalize_base_url strips a trailing /api and trailing slashes.
    cfg = config_from_env(
        _base_env(DSPACE_BASE_URL="https://dspace.example.org/server/api/")
    )
    assert cfg.base_url == "https://dspace.example.org/server"


# --- config_from_env: required credentials --------------------------------


def test_missing_base_url_raises() -> None:
    env = _base_env()
    del env["DSPACE_BASE_URL"]
    with pytest.raises(ValueError, match="DSPACE_BASE_URL"):
        config_from_env(env)


def test_missing_username_raises() -> None:
    env = _base_env()
    del env["DSPACE_USERNAME"]
    with pytest.raises(ValueError, match="DSPACE_USERNAME"):
        config_from_env(env)


def test_missing_password_raises() -> None:
    env = _base_env()
    del env["DSPACE_PASSWORD"]
    with pytest.raises(ValueError, match="DSPACE_PASSWORD"):
        config_from_env(env)


def test_blank_username_raises() -> None:
    with pytest.raises(ValueError, match="DSPACE_USERNAME"):
        config_from_env(_base_env(DSPACE_USERNAME="   "))


def test_blank_password_raises() -> None:
    with pytest.raises(ValueError, match="DSPACE_PASSWORD"):
        config_from_env(_base_env(DSPACE_PASSWORD=""))


# --- Personal Access Token (DSpace-CRIS) ------------------------------------


def test_token_env_alone_is_valid() -> None:
    env = _base_env()
    del env["DSPACE_USERNAME"]
    del env["DSPACE_PASSWORD"]
    env["DSPACE_API_TOKEN"] = "tok"
    cfg = config_from_env(env)
    assert cfg.auth_mode == "token"
    assert cfg.api_token == "tok"
    assert cfg.username is None
    assert cfg.password is None


def test_token_takes_precedence_over_account() -> None:
    # Both credential sets configured: the token wins; the pair is accepted
    # (MCP-client env blocks often carry it) and ignored, not an error.
    cfg = config_from_env(_base_env(DSPACE_API_TOKEN="tok"))
    assert cfg.auth_mode == "token"
    assert cfg.username == "tech@example.org"
    assert cfg.password == "secret"


def test_token_with_half_account_is_valid() -> None:
    # A half-configured account next to a token is tolerated (ignored).
    env = _base_env()
    del env["DSPACE_PASSWORD"]
    env["DSPACE_API_TOKEN"] = "tok"
    assert config_from_env(env).auth_mode == "token"


def test_blank_token_is_unset() -> None:
    # MCPB installers emit empty strings for unfilled optional fields.
    env = _base_env()
    del env["DSPACE_USERNAME"]
    del env["DSPACE_PASSWORD"]
    env["DSPACE_API_TOKEN"] = "   "
    with pytest.raises(ValueError, match="DSPACE_API_TOKEN"):
        config_from_env(env)


def test_bearer_prefix_is_stripped() -> None:
    # A token pasted straight from a working curl often carries the scheme.
    env = _base_env(DSPACE_API_TOKEN="Bearer tok")
    assert config_from_env(env).api_token == "tok"
    env = _base_env(DSPACE_API_TOKEN="bearer\ttok")
    assert config_from_env(env).api_token == "tok"
    # A bare token passes through untouched.
    assert config_from_env(_base_env(DSPACE_API_TOKEN="tok")).api_token == "tok"


def test_no_credentials_message_names_both_options() -> None:
    env = _base_env()
    del env["DSPACE_USERNAME"]
    del env["DSPACE_PASSWORD"]
    with pytest.raises(ValueError, match="DSPACE_API_TOKEN"):
        config_from_env(env)


def test_token_file_happy_path(tmp_path: Path) -> None:
    token_file = tmp_path / "dspace.token"
    token_file.write_text("Bearer filetok\n", encoding="utf-8")
    env = _base_env(DSPACE_API_TOKEN_FILE=str(token_file))
    del env["DSPACE_USERNAME"]
    del env["DSPACE_PASSWORD"]
    cfg = config_from_env(env)
    assert cfg.auth_mode == "token"
    assert cfg.api_token == "filetok"


def test_token_file_missing_raises(tmp_path: Path) -> None:
    env = _base_env(DSPACE_API_TOKEN_FILE=str(tmp_path / "nope.token"))
    with pytest.raises(ValueError, match="Could not read the DSpace API token file"):
        config_from_env(env)


def test_token_file_empty_raises(tmp_path: Path) -> None:
    token_file = tmp_path / "empty.token"
    token_file.write_text("  \n", encoding="utf-8")
    env = _base_env(DSPACE_API_TOKEN_FILE=str(token_file))
    with pytest.raises(ValueError, match="is empty"):
        config_from_env(env)


def test_token_value_and_file_conflict_raises(tmp_path: Path) -> None:
    token_file = tmp_path / "t.token"
    token_file.write_text("tok", encoding="utf-8")
    env = _base_env(DSPACE_API_TOKEN="tok", DSPACE_API_TOKEN_FILE=str(token_file))
    with pytest.raises(ValueError, match="not both"):
        config_from_env(env)


# --- whitelist CSV parsing -------------------------------------------------


def test_whitelist_csv_parsing() -> None:
    cfg = config_from_env(_base_env(DSPACE_WRITE_COLLECTIONS="uuid-1, uuid-2 ,uuid-3"))
    assert cfg.write_collections == ("uuid-1", "uuid-2", "uuid-3")


def test_whitelist_empty_means_all() -> None:
    cfg = config_from_env(_base_env(DSPACE_WRITE_COLLECTIONS=""))
    assert cfg.write_collections == ()


def test_whitelist_skips_blank_entries() -> None:
    cfg = config_from_env(_base_env(DSPACE_WRITE_COLLECTIONS="uuid-1,,  , uuid-2"))
    assert cfg.write_collections == ("uuid-1", "uuid-2")


# --- upload_max_mb parsing -------------------------------------------------


def test_upload_max_mb_parsing() -> None:
    cfg = config_from_env(_base_env(DSPACE_UPLOAD_MAX_MB="250"))
    assert cfg.upload_max_mb == 250
    assert cfg.upload_max_bytes == 250 * 1024 * 1024


def test_upload_max_mb_invalid_raises() -> None:
    with pytest.raises(ValueError, match="DSPACE_UPLOAD_MAX_MB"):
        config_from_env(_base_env(DSPACE_UPLOAD_MAX_MB="not-a-number"))


def test_upload_max_mb_non_positive_raises() -> None:
    with pytest.raises(ValueError, match="DSPACE_UPLOAD_MAX_MB"):
        config_from_env(_base_env(DSPACE_UPLOAD_MAX_MB="0"))


# --- frozen dataclass ------------------------------------------------------


def test_writeconfig_is_frozen() -> None:
    cfg = make_config()
    with pytest.raises(dataclasses.FrozenInstanceError):
        cfg.upload_max_mb = 5  # type: ignore[misc]


def test_writeconfig_enable_write_is_ignored_default() -> None:
    # enable_write is inherited but plays no role here; it defaults to False.
    cfg = make_config()
    assert cfg.enable_write is False


# --- collection_allowed / upload_max_bytes ---------------------------------


def test_collection_allowed_empty_allows_all() -> None:
    cfg = make_config(write_collections=())
    assert cfg.collection_allowed("any-uuid") is True


def test_collection_allowed_respects_whitelist() -> None:
    cfg = make_config(write_collections=("uuid-1", "uuid-2"))
    assert cfg.collection_allowed("uuid-1") is True
    assert cfg.collection_allowed("uuid-2") is True
    assert cfg.collection_allowed("uuid-3") is False


def test_upload_max_bytes_property() -> None:
    cfg = make_config(upload_max_mb=100)
    assert cfg.upload_max_bytes == 100 * 1024 * 1024


# --- parse_args ------------------------------------------------------------


def test_parse_args_from_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    cfg = parse_args(
        [
            "--base-url",
            "https://dspace.example.org/server",
            "--username",
            "tech@example.org",
            "--password",
            "secret",
            "--write-collections",
            "uuid-a,uuid-b",
            "--upload-max-mb",
            "42",
        ]
    )
    assert cfg.base_url == "https://dspace.example.org/server"
    assert cfg.username == "tech@example.org"
    assert cfg.password == "secret"
    assert cfg.write_collections == ("uuid-a", "uuid-b")
    assert cfg.upload_max_mb == 42


def test_parse_args_defaults_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DSPACE_BASE_URL", "https://dspace.example.org/server")
    monkeypatch.setenv("DSPACE_USERNAME", "tech@example.org")
    monkeypatch.setenv("DSPACE_PASSWORD", "secret")
    cfg = parse_args([])
    assert cfg.username == "tech@example.org"
    assert cfg.upload_max_mb == DEFAULT_UPLOAD_MAX_MB


def test_parse_args_missing_password_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(ValueError, match="DSPACE_PASSWORD"):
        parse_args(
            [
                "--base-url",
                "https://dspace.example.org/server",
                "--username",
                "tech@example.org",
            ]
        )


def test_parse_args_missing_base_url_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(ValueError, match="DSPACE_BASE_URL"):
        parse_args(["--username", "tech@example.org", "--password", "secret"])


def test_parse_args_non_positive_upload_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(ValueError, match="upload-max-mb"):
        parse_args(
            [
                "--base-url",
                "https://dspace.example.org/server",
                "--username",
                "tech@example.org",
                "--password",
                "secret",
                "--upload-max-mb",
                "-3",
            ]
        )


# --- parse_args: API token flags ---------------------------------------------


def test_parse_args_api_token_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    cfg = parse_args(
        [
            "--base-url",
            "https://dspace.example.org/server",
            "--api-token",
            "tok",
        ]
    )
    assert cfg.auth_mode == "token"
    assert cfg.api_token == "tok"
    assert cfg.username is None
    assert cfg.password is None


def test_parse_args_api_token_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DSPACE_BASE_URL", "https://dspace.example.org/server")
    monkeypatch.setenv("DSPACE_API_TOKEN", "Bearer envtok")
    cfg = parse_args([])
    assert cfg.auth_mode == "token"
    assert cfg.api_token == "envtok"


def test_parse_args_api_token_file_flag(tmp_path: Path) -> None:
    token_file = tmp_path / "t.token"
    token_file.write_text("filetok\n", encoding="utf-8")
    cfg = parse_args(
        [
            "--base-url",
            "https://dspace.example.org/server",
            "--api-token-file",
            str(token_file),
        ]
    )
    assert cfg.auth_mode == "token"
    assert cfg.api_token == "filetok"


def test_parse_args_token_conflict_raises(tmp_path: Path) -> None:
    token_file = tmp_path / "t.token"
    token_file.write_text("tok", encoding="utf-8")
    with pytest.raises(ValueError, match="not both"):
        parse_args(
            [
                "--base-url",
                "https://dspace.example.org/server",
                "--api-token",
                "tok",
                "--api-token-file",
                str(token_file),
            ]
        )


def test_parse_args_blank_api_token_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    # A blank CLI token means "unset": the run then fails with the combined
    # credentials error, not with a one-space password.
    with pytest.raises(ValueError, match="DSPACE_API_TOKEN"):
        parse_args(
            [
                "--base-url",
                "https://dspace.example.org/server",
                "--api-token",
                "   ",
            ]
        )


# --- transport / host / port (container serving) -----------------------------


def test_serving_defaults() -> None:
    cfg = config_from_env(_base_env())
    assert cfg.transport == "stdio"
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 8000


def test_serving_env_values() -> None:
    cfg = config_from_env(
        _base_env(
            DSPACE_TRANSPORT="streamable-http",
            DSPACE_HOST="0.0.0.0",
            DSPACE_PORT="8935",
        )
    )
    assert cfg.transport == "streamable-http"
    assert cfg.host == "0.0.0.0"
    assert cfg.port == 8935


def test_transport_invalid_raises() -> None:
    with pytest.raises(ValueError, match="DSPACE_TRANSPORT.*websocket"):
        config_from_env(_base_env(DSPACE_TRANSPORT="websocket"))


def test_port_out_of_range_raises() -> None:
    for bad in ("0", "70000"):
        with pytest.raises(ValueError, match="DSPACE_PORT"):
            config_from_env(_base_env(DSPACE_PORT=bad))


def test_port_non_integer_raises() -> None:
    with pytest.raises(ValueError, match="DSPACE_PORT"):
        config_from_env(_base_env(DSPACE_PORT="89o5"))


def test_port_blank_env_is_default() -> None:
    # MCPB/installer-style empty strings must not crash the int conversion.
    cfg = config_from_env(_base_env(DSPACE_PORT=""))
    assert cfg.port == 8000


def test_parse_args_serving_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    cfg = parse_args(
        [
            "--base-url",
            "https://dspace.example.org/server",
            "--username",
            "tech@example.org",
            "--password",
            "secret",
            "--transport",
            "sse",
            "--host",
            "0.0.0.0",
            "--port",
            "9000",
        ]
    )
    assert cfg.transport == "sse"
    assert cfg.host == "0.0.0.0"
    assert cfg.port == 9000


def test_parse_args_transport_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DSPACE_BASE_URL", "https://dspace.example.org/server")
    monkeypatch.setenv("DSPACE_API_TOKEN", "tok")
    monkeypatch.setenv("DSPACE_TRANSPORT", "streamable-http")
    cfg = parse_args([])
    assert cfg.transport == "streamable-http"


def test_parse_args_unknown_transport_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(SystemExit):
        parse_args(
            [
                "--base-url",
                "https://dspace.example.org/server",
                "--username",
                "tech@example.org",
                "--password",
                "secret",
                "--transport",
                "grpc",
            ]
        )


def test_env_transport_invalid_rejected_by_shared_validator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The CLI choices={} guard does not apply to env values, so the shared
    # validator must catch them too.
    for var in _CONFIG_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DSPACE_BASE_URL", "https://dspace.example.org/server")
    monkeypatch.setenv("DSPACE_API_TOKEN", "tok")
    monkeypatch.setenv("DSPACE_TRANSPORT", "ws")
    with pytest.raises(ValueError, match="DSPACE_TRANSPORT"):
        parse_args([])
