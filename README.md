# dspace-mcp-write

[![CI](https://github.com/mpasternak/dspace-mcp-write/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/mpasternak/dspace-mcp-write/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/dspace-mcp-write.svg)](https://pypi.org/project/dspace-mcp-write/)
[![Python](https://img.shields.io/pypi/pyversions/dspace-mcp-write.svg)](https://pypi.org/project/dspace-mcp-write/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[![Install in Claude Desktop](https://img.shields.io/badge/Install_in-Claude_Desktop-D97757?style=for-the-badge&logo=anthropic&logoColor=white)](https://github.com/mpasternak/dspace-mcp-write/releases/latest/download/dspace-mcp-write.mcpb)
[![Install in Cursor](https://img.shields.io/badge/Install_in-Cursor-000000?style=for-the-badge&logo=cursor&logoColor=white)](https://cursor.com/en/install-mcp?name=dspace-mcp-write&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJkc3BhY2UtbWNwLXdyaXRlIl0sImVudiI6eyJEU1BBQ0VfQkFTRV9VUkwiOiIiLCJEU1BBQ0VfQVBJX1RPS0VOIjoiIn19)
[![Install in VS Code](https://img.shields.io/badge/Install_in-VS_Code-0098FF?style=for-the-badge&logo=visualstudiocode&logoColor=white)](https://vscode.dev/redirect?url=vscode:mcp/install?%7B%22name%22%3A%22dspace-mcp-write%22%2C%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22dspace-mcp-write%22%5D%2C%22env%22%3A%7B%22DSPACE_BASE_URL%22%3A%22%22%2C%22DSPACE_API_TOKEN%22%3A%22%22%7D%7D)

> **This server changes your repository.** One click installs it, but it acts
> with the rights of the account you give it. The installer asks for the base
> URL and a **Personal Access Token** (or an EPerson e-mail + password instead);
> the Cursor and VS Code links carry those keys empty, to be filled in locally
> rather than pasted into a URL. Set `DSPACE_WRITE_COLLECTIONS` to an allow-list
> of collection UUIDs unless you really mean "may write anywhere this account
> can reach".

An authenticated, **write-capable** [MCP](https://modelcontextprotocol.io/)
server for [DSpace](https://dspace.org/) 7+ repositories. It lets an AI
assistant **deposit new items, upload files, edit metadata, and create
collections** — on top of everything the read-only
[`dspace-mcp`](https://github.com/mpasternak/dspace-mcp) server already does
(search, fetch, browse, extract PDF text). All of `dspace-mcp`'s read tools are
included here, now authenticated.

> **This is the sharp tool.** If you only need to *read* a repository, run
> [`dspace-mcp`](https://github.com/mpasternak/dspace-mcp) instead — it holds no
> credentials and cannot change anything. Run `dspace-mcp-write` only when you
> actually want an assistant that can modify your repository, and read the
> Security section below first.

## Security — read this before you run it

Unlike the read-only server, `dspace-mcp-write` **holds credentials** for a real
DSpace account and **can modify your repository**. Be deliberate about it:

- **`confirm` is a usability guardrail, not a security boundary.** Every
  mutating tool defaults to `confirm=False`, returning a *preview* of what it
  would do without doing it. That helps a well-behaved assistant show you a plan
  before acting — but it is set by the same model that calls the tool, and this
  server also ingests untrusted repository content (PDF text), a classic
  prompt-injection vector. Do not treat `confirm` as a wall.
- **The real trust boundary is DSpace itself:** the permissions of the account
  you configure, plus your MCP host's approval of each tool call.
- **Recommended setup:** authenticate with a **Personal Access Token** created
  on a dedicated, **narrowly-permissioned** account (submit rights only on the
  collections you intend, not an admin), and set **`DSPACE_WRITE_COLLECTIONS`**
  to the specific collections you want writable. With that, the blast radius is
  bounded by DSpace, not by the model's goodwill.
- **Tokens are revocable credentials.** A personal token lives longer than a
  login JWT, so treat it like a key: keep it out of shell history (env var or
  `DSPACE_API_TOKEN_FILE`), and revoke it on the profile page (generating a new
  one revokes the old) whenever it may have leaked.

Deposits are **draft-first**: creating an item and uploading a file leave it as a
*workspace* draft. Nothing becomes public until the separate, explicit
`deposit_workspace_item` tool submits it to the collection's workflow.

## Install

With [uv](https://docs.astral.sh/uv/), authenticating with a Personal Access
Token:

```bash
uvx dspace-mcp-write --base-url https://demo.dspace.org/server \
  --api-token '••••••'
```

Or with password login (fallback for instances without the profile-page token
feature):

```bash
uvx dspace-mcp-write --base-url https://demo.dspace.org/server \
  --username you@example.org --password '••••••'
```

Or with pip:

```bash
pip install dspace-mcp-write
```

Credentials are **required** (a token, or a username/password pair) — running
this server *is* the opt-in to writing. Prefer environment variables (or a
token file) over command-line flags so secrets don't land in your shell history
or process list (see Configuration).

## Authentication

Two modes, selected by configuration:

- **Token mode (preferred).** `DSPACE_API_TOKEN` carries a long-lived
  **Personal Access Token** generated on your account profile page (DSpace-CRIS
  instances: *Profile → "Access Token" / "Personal Access Token"*). The server
  sends it as `Authorization: Bearer …` on every request and verifies it once at
  startup against `/api/authn/status`, logging the EPerson it acts as. The token
  never expires like a session JWT and can be revoked from the profile page at
  any time; generating a new one revokes the old.
- **Password mode (fallback).** `DSPACE_USERNAME` + `DSPACE_PASSWORD` perform
  the classic CSRF + `POST /api/authn/login` handshake; the session JWT is kept
  fresh automatically. Behaviour identical to v0.1.x.

Rules:

- A configured token **takes precedence** over username/password; leftovers are
  ignored (the server notes this on startup) rather than rejected.
- If neither is configured, the server refuses to start.
- A 401 in token mode is reported as "token invalid/expired/revoked — generate
  a new one in your profile page" and is *not* retried: a static token cannot
  refresh. In password mode, 401 triggers the usual re-login + retry.

## Configure your MCP client

**Claude Code:**

```bash
claude mcp add dspace-write \
  --env DSPACE_BASE_URL=https://demo.dspace.org/server \
  --env DSPACE_API_TOKEN=<your-personal-access-token> \
  --env DSPACE_WRITE_COLLECTIONS=<collection-uuid>,<collection-uuid> \
  -- uvx dspace-mcp-write
```

**Claude Desktop / any client using `mcp.json`:**

```json
{
  "mcpServers": {
    "dspace-write": {
      "command": "uvx",
      "args": ["dspace-mcp-write"],
      "env": {
        "DSPACE_BASE_URL": "https://demo.dspace.org/server",
        "DSPACE_API_TOKEN": "<your-personal-access-token>",
        "DSPACE_WRITE_COLLECTIONS": "<collection-uuid>"
      }
    }
  }
}
```

Password mode works the same way — use `DSPACE_USERNAME`/`DSPACE_PASSWORD`
instead of the token.

## Tools

Every mutating tool takes a `confirm` flag: call it with `confirm=false` (the
default) to get a preview, `confirm=true` to actually perform the change.

### Write tools

| Tool | What it does |
|---|---|
| `get_submission_form` | Show a collection's submission fields and which are required — check this *before* depositing. |
| `create_workspace_item` | Start a draft in a collection and fill its metadata (leaves it as a draft). |
| `update_workspace_item_metadata` | Fix or complete a draft's metadata after a validation error. |
| `upload_file_to_workspace_item` | Attach a file to a draft. |
| `deposit_workspace_item` | Submit a draft to the collection's workflow — the **only** tool that publishes. Requires `grant_license=true` when the collection needs the deposit licence accepted. |
| `discard_workspace_item` | Delete a draft you created. |
| `add_file_to_item` | Attach a file to an existing, archived item. |
| `update_item_metadata` | Edit an existing item's metadata. |
| `create_collection` / `create_community` | Create repository structure. |

### Read tools

All nine tools from [`dspace-mcp`](https://github.com/mpasternak/dspace-mcp) are
registered here too (`search_items`, `get_item`, `list_communities`,
`list_collections`, `list_bitstreams`, `get_bitstream_text`,
`list_facet_values`, `get_item_statistics`, `get_repository_info`) — now
authenticated, so they can also see non-public content the account is allowed to
read.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DSPACE_BASE_URL` | *(required)* | REST API root, e.g. `https://demo.dspace.org/server` |
| `DSPACE_API_TOKEN` | *(empty)* | Personal Access Token from your DSpace profile page — enables token mode, takes precedence |
| `DSPACE_API_TOKEN_FILE` | *(empty)* | read the token from this file instead (mutually exclusive with `DSPACE_API_TOKEN`) |
| `DSPACE_USERNAME` | *(empty)* | technical account e-mail — required together with `DSPACE_PASSWORD` when no token is set |
| `DSPACE_PASSWORD` | *(empty)* | account password — used only in password mode |
| `DSPACE_WRITE_COLLECTIONS` | *(empty = all)* | comma-separated collection UUIDs the server may deposit into / attach files to |
| `DSPACE_UPLOAD_MAX_MB` | `100` | refuse to upload files larger than this |
| `DSPACE_TIMEOUT` | `15` | seconds per HTTP request |
| `DSPACE_MAX_RESULTS` | `50` | ceiling on records the read tools return |
| `DSPACE_TRANSPORT` | `stdio` | MCP transport: `stdio` (CLI/desktop MCP clients), `sse`, or `streamable-http` (containers) |
| `DSPACE_HOST` | `127.0.0.1` | bind address for the HTTP transports — containers need `0.0.0.0` |
| `DSPACE_PORT` | `8000` | TCP port for the HTTP transports (SSE serves `/sse`, HTTP serves `/mcp`) |

Every variable has a matching flag (`--base-url`, `--api-token`,
`--api-token-file`, `--username`, `--password`, `--write-collections`,
`--upload-max-mb`, `--transport`, `--host`, `--port`, …).
`DSPACE_WRITE_COLLECTIONS` bounds deposits and file
uploads; it does **not** restrict `create_collection` / `create_community`,
which have no target collection — rely on the account's permissions for those.

## How it talks to DSpace

DSpace 7+ writes go over an authenticated REST surface: a CSRF handshake
(`GET /api/security/csrf`) and a JWT login (`POST /api/authn/login`), or — in
token mode — the profile-page Personal Access Token sent directly as
`Authorization: Bearer …`; either way followed by the submission flow
(`/api/submission/workspaceitems` → JSON-Patch metadata → multipart file upload
→ `/api/workflow/workflowitems`). This server manages the rotating CSRF token
and the session JWT for you, scopes those credentials strictly to your DSpace
host (never leaking them to redirect targets such as S3/CDN), and discovers
each collection's submission form at runtime rather than assuming a fixed field
layout. The design and its rationale — including the API quirks verified
against a live instance — live in `docs/superpowers/specs/`.

## Docker / LibreChat

Besides the stdio default (for desktop MCP clients), the server can serve
`streamable-http` (`/mcp`) or `sse` (`/sse`) — enough to run as a **sidecar
container next to a [LibreChat](https://librechat.ai) compose stack**, reachable
by service name. A `docker-compose.yml` ships with the repo:

```bash
# 1. Credentials + base URL in a .env file next to docker-compose.yml:
cat > .env <<'EOF'
DSPACE_BASE_URL=https://<your-uni-server>/server
DSPACE_API_TOKEN=<personal-access-token>
DSPACE_WRITE_COLLECTIONS=<collection-uuid>,<collection-uuid>
LIBRECHAT_NETWORK=librechat_default   # `docker network ls` to check the name
# Optional: pull the published image instead of building locally:
# DSPACE_IMAGE=ghcr.io/pantek59/dspace-mcp-write:latest
EOF

# 2. Start the sidecar (builds locally; with DSPACE_IMAGE set it pulls instead):
docker compose up -d
```

> **Automatic versioning + container images.** Versioning is driven by
> [python-semantic-release](https://python-semantic-release.readthedocs.io/)
> from [Conventional Commits](https://www.conventionalcommits.org/):
>
> | Commit on `main` | Result |
> |---|---|
> | `feat: …` | minor bump (`0.3.0` → `0.4.0`) |
> | `fix: …` / `perf: …` | patch bump (`0.3.0` → `0.3.1`) |
> | `feat!: …` / `BREAKING CHANGE:` | major (on `0.x`: minor bump) |
> | `chore:`, `docs:`, `ci:`, … | no release |
>
> Every push to `main` runs `.github/workflows/release.yml`: it updates
> `version` in `pyproject.toml`/`manifest.json`/`uv.lock`, commits that as
> `chore(release): x.y.z`, tags `vx.y.z`, and pushes
> `ghcr.io/pantek59/dspace-mcp-write:x.y.z` + `:latest` — no manual steps. To
> check what the next release would be locally:
> `uv run semantic-release --noop version --print`. Point `DSPACE_IMAGE` at
> the published image and builds stop being local.

# 3. Point LibreChat at it in librechat.yaml:

```yaml
mcpServers:
  dspace-write:
    type: streamable-http
    url: http://dspace-mcp-write:8000/mcp
    # or, on older LibreChat versions, the SSE transport instead:
    # type: sse
    # url: http://dspace-mcp-write:8000/sse
```

```bash
# 4. Restart LibreChat so it picks the MCP server up:
docker compose restart api
```

Notes:

- The container is **stdio by default** (`docker run -i` desktop-style usage);
  the compose file above already sets `DSPACE_TRANSPORT=streamable-http`,
  `DSPACE_HOST=0.0.0.0`, `DSPACE_PORT=8000`.
- Token-file mode works in the container: mount the file and set
  `DSPACE_API_TOKEN_FILE` (see the commented `volumes:` block in
  `docker-compose.yml`).
- The tool schema is served over the MCP protocol the same way in every
  transport — switching between stdio and HTTP modes needs no other config.

## Development

```bash
git clone https://github.com/mpasternak/dspace-mcp-write
cd dspace-mcp-write
uv sync --dev
uv run pytest              # unit tests, offline (respx)
uv run ruff check .

# Live contract tests hit a real DSpace and need real credentials.
# Either a DSpace-CRIS Personal Access Token:
export DSPACE_TEST_TOKEN='<personal-access-token>'
# … or the classic password route; demo.dspace.org has a public demo admin:
export DSPACE_TEST_USER='dspacedemo+admin@gmail.com'
export DSPACE_TEST_PASSWORD='dspace'
uv run pytest -m live
```

The live round-trip creates a draft, uploads a small file, verifies it, and
discards the draft — it cleans up after itself. `demo.dspace.org` is a shared,
frequently-reset instance, so the live job is best-effort, not a release gate.

## License

MIT — see [LICENSE](LICENSE).
