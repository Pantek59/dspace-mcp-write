# Fork plan: authenticate to DSpace-CRIS with a Personal API Token

Status: **implemented on `feat/api-token-auth` (v0.2.0)** · Base: `mpasternak/dspace-mcp-write` @ `be7d50d` · Local clone: this repo.

## 1. Goal

This fork lets the MCP server authenticate against a university DSpace repository with a **long-lived Personal Access Token** (created by the user in their EPerson profile page) instead of a technical account's **username + password**.

Primary target: DSpace-CRIS instances (the university profile-page feature: *Profile → Access Token / Personal Access Token*), i.e. the same mechanism used by UZH ZORA and EPFL Infoscience. Password login stays supported as a fallback so the diff is additive and upstreamable.

## 2. Verified technical facts

These were verified against `4Science/Rest7Contract` (CRIS REST contract), the CRIS source
(`4Science/DSpace`, `4Science/dspace-angular`) and reference client implementations
(`the-library-code/dspace-rest-python` PR #65):

1. **The profile-page "Personal Access Token" IS the machine token.**
   The CRIS profile-page UI component (`src/app/profile-page/profile-page-access-token/profile-page-access-token.component.ts`,
   branch `main-cris` of `4Science/dspace-angular`) calls `authService.createMachineToken()` /
   `deleteMachineToken()` — i.e. it drives the documented endpoints:
   - mint: `POST /api/authn/machinetokens` (needs an already-authenticated session, done in the profile page)
   - revoke: `DELETE /api/authn/machinetokens`
   The returned token is a JWT carrying a `machine` claim (`MachineClaimProvider`), long-lived, and
   invalidatable independently of login JWTs. Generating a new token revokes the previous one.

2. **How it is sent.** `JWTTokenRestAuthenticationServiceImpl` (branch `main-cris`) extracts the
   credential with `authHeader.replace("Bearer", "").trim()` — so a **raw token** and a
   **`Bearer <token>`** header are *both* accepted. We standardize on `Authorization: Bearer <token>`
   (the RFC 6750 scheme the contract documents for login JWTs; a "correct-prefix" client is robust
   if the server ever switches to strict parsing).

3. **CSRF is unchanged and still required for writes.** Token auth does not exempt a client from the
   `DSPACE-XSRF-TOKEN` (response header) / `X-XSRF-TOKEN` (request header) rotation on
   POST/PUT/PATCH/DELETE. Upstream's header-based CSRF handling (never relying on the cookie jar,
   ref. `src/dspace_mcp_write/auth.py` comments) already works for cookie-less CLI clients — keep it.

4. **Verification endpoint.** `GET {api}/authn/status` with the token returns
   `authenticated: true` plus the embedded EPerson — ideal for a startup self-check and for knowing *which*
   account acts. `GET {api}/security/csrf` still 404s on DSpace 7.0–7.4 (fallback `/authn/status`) — keep upstream's fallback.

5. **401 semantics differ.** A login JWT silently expires (~30 min) → upstream re-logs in on 401.
   A machine token is static: `401` means *invalid, expired or revoked* and there is **no re-login** —
   the correct behavior is a hard, actionable error ("generate a new Personal Access Token").
   The 403-on-write → refresh-CSRF → retry-once path must stay.

6. **Parent package constraint.** `WriteConfig(Config)` inherits `username`/`password` from
   `dspace_mcp.config.Config` (pinned `>=0.1.1,<0.2`); those fields default to `None` and carry no
   hard validation there — requiredness is enforced by *this repo's* loaders
   (`src/dspace_mcp_write/config.py::config_from_env` / `::parse_args`). So all validation changes stay local.

## 3. Design decisions

- **Dual-mode auth, token preferred.** If `DSPACE_API_TOKEN` (or token-file) is set → token mode; the
  username/password pair (if both present) is ignored with a warning. If no token → upstream password
  behavior (unchanged). This keeps existing deployments, demo.dspace.org live tests, and a future
  upstream PR all viable.
- **Keep the package/CLI name** `dspace-mcp-write` (drop-in for MCP client configs and the `.mcpb`
  install buttons); bump to `0.2.0` and note fork provenance in `README.md`/`pyproject.toml`.
- **Header format:** `Authorization: Bearer <token>`; the token is *stripped of an optional leading
  `Bearer `* if the user pasted it with a prefix, so both file/env conventions work.
- **No secrets in logs/tool output.** The verification result exposes the EPerson UUID, not the token.

## 4. Change list by file

### `src/dspace_mcp_write/config.py` (core)
- New constants: `ENV_API_TOKEN = "DSPACE_API_TOKEN"`, `ENV_API_TOKEN_FILE = "DSPACE_API_TOKEN_FILE"`
  (file support mirrors `dspace-rest-client`'s `PERSONAL_API_TOKEN_FILE`; tokens are then never in
  shell history / process lists).
- `WriteConfig`: new field `api_token: str | None = None` and a property `auth_mode` →
  `"token" | "password"` (token wins).
- `config_from_env` / `parse_args`: treat **empty/whitespace env values as unset** (important: MCPB/
  Claude-Desktop installers may emit `DSPACE_PASSWORD=""`). Validation matrix:

  | token | username | password | result |
  |---|---|---|---|
  | set | any | any | token mode (warn if password also set) |
  | unset | set | set | password mode (upstream) |
  | unset | set | missing | `ValueError` "set both USERNAME and PASSWORD, or an API_TOKEN" |
  | unset | missing | set | `ValueError` (same) |
  | unset | unset | unset | `ValueError`: "either DSPACE_API_TOKEN or both DSPACE_USERNAME/DSPACE_PASSWORD" |

- Token file resolution: `ENV_API_TOKEN_FILE` (or CLI `--api-token-file`); missing file → clear error.

### `src/dspace_mcp_write/auth.py` (core)
- New `verify_token(http, base_api_url, get_csrf_token) -> tuple[str, str | None]`:
  no login POST — send `GET {api}/authn/status` with `Authorization: Bearer <token>`;
  expect `200` + `authenticated: true` (401/403 → actionable `DSpaceError`), return the EPerson UUID
  from `_embedded.eperson.uuid` and the rotated CSRF token (this primes CSRF for later writes).
- New `AUTH_SCHEME = "Bearer"`; helper `bearer_header(token)` that strips a user-supplied duplicate prefix.
- `login_handshake` stays for password mode.

### `src/dspace_mcp_write/client.py` (core)
- Add `_eperson_uuid: str | None = None`; in `__init__` register a token-mode bootstrap in place of
  the initial `login()` call site (whatever the parent/client triggers first login from).
- `login()` → keep semantics for password mode; add `ensure_authenticated()` that branches on
  `config.auth_mode`: token → `verify_token` (no `_login_lock` needed, token is static);
  password → existing path.
- **Retry policy becomes mode-aware** (`_should_relogin`, `_send_with_retry`):
  token mode: 401 → raise "… rejected by the repository (HTTP 401): the Personal Access Token is
  invalid, expired or revoked — generate a new one in your Profile page" (no retry, never a login POST);
  403 → CSRF-refresh retry stays. Password mode: unchanged.
- `_error_for_status` 401/403 wording: mention `DSPACE_API_TOKEN` when `auth_mode == "token"`.
- Optional: expose `eperson_uuid`/account identity for `get_repository_info` (see server.py).

### `src/dspace_mcp_write/tools.py` (small)
- `get_repository_info`: include the authenticated EPerson UUID (from `authn/status`) and the
  auth mode — helps the human verify *whose rights* the agent acts with.

### `manifest.json` / `mcpb/launch.py`
- `user_config`: make `username`/`password` optional; add `api_token` (`"sensitive": true`, required as
  a group — describe in its description). Keep env mapping `DSPACE_API_TOKEN: "${user_config.api_token}"`.
- `launch.py`: no change (pure packaging glue).
- Also update the two install-badge URLs in `README.md` (Cursor / VS Code links embed the env key set).

### `README.md` + `docs/superpowers/specs/2026-07-24-dspace-mcp-write-design.md`
- Configuration table: add `DSPACE_API_TOKEN` / `DSPACE_API_TOKEN_FILE`, mark password pair optional.
- New "Authentication" section: where the token comes from (Profile → Access Token on DSpace-CRIS
  instances; the instance must offer the feature), lifetime/revocation notes, `Bearer` detail,
  and the dual-mode matrix above.
- Update the spec doc's env table (it currently lists `DSPACE_USERNAME`/`DSPACE_PASSWORD` as required).

### Tests (`tests/`)
- `test_config.py`: extend `BASE_ENV`; blank-string-tolerant token/password; precedence + warning;
  mutual-inclusion errors; `--api-token`/`--api-token-file` parsing; missing token file.
- `test_auth.py`: respx — `/authn/status` happy path (captures `Bearer` header + CSRF header), 401 →
  actionable error, optional `Bearer ` prefix stripping.
- `test_client.py`: token-mode 401 → **no** re-login (no POST to `/authn/login` was made);
  403 → CSRF refresh retry still works in token mode; origin-scoping hooks unchanged.
- `test_live.py`: support `DSPACE_TEST_TOKEN` (token-mode live round-trip) alongside the existing
  `DSPACE_TEST_USER`/`DSPACE_TEST_PASSWORD` path.

### `pyproject.toml`
- Version `0.2.0`; keywords/add "cris", "api token"; provenance note in description or authors
  (fork author + original author both listed).

Estimated diff: ~150–200 LOC in `src/`, ~150 LOC tests, docs/manifest updates.

## 5. Security notes

- The personal token is **long-lived and acts with the full rights of its EPerson** — same trust
  boundary as before, but no automatic expiry. Prefer: token-file delivery, `DSPACE_WRITE_COLLECTIONS`
  allow-list, a dedicated user account, and treat token leaks as "revoke immediately" (generating a
  new one revokes the old).
- Keep it out of logs: never echo the token (upstream already only logs statuses/eperson info).
- CSRF handling is unchanged — the token does not remove the CSRF dance for writes.

## 6. Acceptance criteria / verification recipe

1. `uv run pytest` green (unit, offline, respx).
2. Password mode unchanged: existing test suite + live test pass against `demo.dspace.org`.
3. Token mode, offline: hooks attach `Authorization: Bearer …` + `X-XSRF-TOKEN` exactly as in password mode.
4. Token mode, live (own instance):
   - `uv run dspace-mcp-write --base-url <server> --api-token $TOKEN` starts,
     logs "authenticated as eperson <uuid>" (tool `get_repository_info` confirms);
   - create → upload → discard round-trip in an allow-listed collection;
   - revoked-token run fails at startup with the regenerate instruction (401, no retry loop).
5. curl cross-check of the wire format:
   `curl -s "<server>/api/authn/status" -H "Authorization: Bearer $TOKEN"` → `"authenticated": true`.

## 7. Deployment sketch (university instance)

1. Confirm the instance shows *Profile → Access Token* (DSpace-CRIS 7.x/8.x machine-token feature);
   if not, the fork must be run in password mode or the feature needs enabling server-side.
2. Operator generates the token in the profile page and stores it in the token file.
3. Configure the MCP client (Claude Code example):

   ```
   claude mcp add dspace-write \
     --env DSPACE_BASE_URL=https://<uni-server>/server \
     --env DSPACE_API_TOKEN_FILE=/path/to/token.file \
     --env DSPACE_WRITE_COLLECTIONS=<uuid>,<uuid> \
     -- uvx dspace-mcp-write
   ```

## 8. Open questions

- Exact DSpace(-CRIS) version + token TTL of the target university instance (verify machine-token
  expiry config; contract says "long lived" but TTL is server-configured).
- Does the target use JWT signing keys shared with login tokens (restarts invalidate?) — affects
  operational guidance only.
- Rename decision (§3 recommends keeping `dspace-mcp-write`); confirm before publishing.

## 9. Suggested implementation order

1. Branch `feat/api-token-auth`.
2. `config.py` (env/CLI/validation matrix) + `test_config.py`.
3. `auth.py` (`verify_token`, `bearer_header`) + `test_auth.py`.
4. `client.py` (mode-aware bootstrap/retry) + `test_client.py`.
5. `tools.get_repository_info` identity addition.
6. `manifest.json`, `README.md`, spec doc, `pyproject.toml`.
7. Full unit suite + live smoke test (password mode against demo; token mode against the uni instance).
8. Optional: upstream PR (dual-mode design is upstreamable).
