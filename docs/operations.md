# Operations guide

## Settings

All settings are environment variables, normally in `.env`.

| Variable | Default | Purpose |
|---|---|---|
| `THREADS_APP_ID` | none | Required. |
| `THREADS_APP_SECRET` | none | Required. Never sent to a client. |
| `THREADS_SEED_TOKEN` | none | First token. Ignored once the volume holds one. |
| `MCP_AUTH_TOKEN` | none | Required for HTTP. The bearer token clients send. |
| `THREADS_GRANTED_SCOPES` | all except `threads_delete` | Permissions your token has, separated by commas. Empty turns off the check. |
| `THREADS_DATA_DIR` | `/data` | Where the token is stored. Must survive restarts. |
| `THREADS_GRAPH_BASE` | `https://graph.threads.net/v1.0` | Meta's posting and reading endpoints. |
| `THREADS_AUTH_BASE` | `https://graph.threads.com` | Meta's token renewal endpoint. |
| `MCP_HOST` | `0.0.0.0` | Bind address. |
| `MCP_PORT` | `3726` | Port. |
| `MCP_TRANSPORT` | `streamable-http` | `streamable-http` or `stdio`. |
| `MCP_HEALTH_PATH` | `/healthz` | Path the container healthcheck calls. Do not set it to `/mcp`: each probe would open a session. |

`docker-compose.yml` sets the host, port, transport, health path and data directory itself. Change those there, not in `.env`.

Meta uses two domains, and its documentation is not consistent about them. If one starts returning 404, change the matching `_BASE` setting.

## Security

Anyone who can call this server can post as you.

- **HTTP always needs the bearer token.** The server refuses to start without `MCP_AUTH_TOKEN`, and no setting turns that off. A missing or wrong token gets `401`.
- **The server speaks plain HTTP.** Keep it on a trusted network, or put it behind a VPN or an HTTPS proxy.
- **To change the bearer token,** edit `.env`, run `docker compose up -d --force-recreate`, then update every client.
- **Secrets stay out of the logs.** Meta's API takes the token in the URL, so the server filters tokens and secrets from its log lines.

## Monitoring

`GET /healthz` needs no bearer token. It reads the stored token, never calls Meta, and never returns the token.

| State | HTTP code | `status` |
|---|---|---|
| More than 14 whole days left | `200` | `ok` |
| 14 whole days or fewer left | `503` | `warning` |
| Expired, or the file is unreadable | `503` | `critical` |
| No token | `503` | `unseeded` |

```json
{
  "status": "ok",
  "days_remaining": 45,
  "token_source": "refresh",
  "detail": "token healthy",
  "expires_at": "2026-10-11T14:03:22+00:00",
  "refresh_count": 3,
  "version": "0.3.0"
}
```

Days are rounded down, so 14.9 days left counts as 14.

Any uptime monitor works. Alert on any answer that is not `200`.

`ok` means the token has not reached its expiry date. It does not prove that Meta still accepts it. Call `whoami` for that.

Docker's own healthcheck treats `503` as alive, because a restart cannot fix an expiring token. A container can therefore show `healthy` while `/healthz` returns `503`. Watch `/healthz`, not the container status.

## Response format

Every tool returns a JSON string in one of two shapes:

```jsonc
{"data": ...}                                     // success
{"error": "...", "code": "...", "details": {...}} // failure; details is optional
```

`code` is one of `UPSTREAM_DOWN`, `AUTH_FAILED`, `INVALID_INPUT`, `NOT_FOUND`, `RATE_LIMITED` or `INTERNAL`.

If `post_chain` fails partway, it returns `data` with `"complete": false`, the posts that are already live, `remaining_text`, and `resume_reply_to_id`. To finish the thread, call `post_chain` again with `text` set to `remaining_text` and `reply_to_id` set to `resume_reply_to_id`.

**If the error was a timeout or a lost connection, or you got an `INTERNAL` error with no `data`, check your timeline first.** The failed post may have gone live anyway, and it is still in `remaining_text`. Find the last post that is live, then send only the text after it, with `reply_to_id` set to that post. Sending the whole text again publishes it twice.

`get_publishing_limit` reports a `source`. `api` is Meta's own count. Anything else means that Meta's count was not fully available and the server used its local log, which misses posts made in the Threads app.

## Troubleshooting

| What you see | Cause and fix |
|---|---|
| The container keeps restarting, and the log says `Bearer token required` | `MCP_AUTH_TOKEN` is empty. Set it in `.env`, then run `docker compose up -d --force-recreate`. |
| `docker compose up` cannot find the image | That version is not published. Build it: `docker build -t <image from docker-compose.yml> .` |
| The client says it is connected but shows no tools | Start a new client session. Many clients load tools only at startup. |
| Every request gets `401` | The client's `Authorization: Bearer` header does not match `MCP_AUTH_TOKEN`. |
| `AUTH_FAILED` with `missing_scope` | The permission is not in `THREADS_GRANTED_SCOPES`, or the token lacks it. If the token has it, add it to that setting and run `docker compose up -d --force-recreate`. If not, [add it and replace the token](token.md#replacing-a-dead-token). |
| `AUTH_FAILED` saying the token expired | [Replace the token](token.md#replacing-a-dead-token). |
| An image post never becomes ready | Call `get_container_status`. It returns Meta's reason. Images can be up to 8 MB, 320 to 1440 pixels wide, and at most 10:1. |

## Running over stdio

For local development, with no HTTP and no bearer token:

```bash
THREADS_APP_ID=... THREADS_APP_SECRET=... THREADS_SEED_TOKEN=... \
  THREADS_DATA_DIR=./data MCP_TRANSPORT=stdio .venv/bin/python server.py
```

The renewal timer runs only over HTTP. Over stdio, the token is renewed when a tool call reaches the Threads API in its last 15 days.

## Updating dependencies

`requirements.lock` is pinned by hash. After you edit `requirements.in`, regenerate it. Keep `--universal`, or a lockfile made on macOS will break the Linux build.

```bash
uv pip compile requirements.in -o requirements.lock --generate-hashes --universal --python-version 3.13
```
