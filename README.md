# mcp-threads

**Let Claude, or any MCP client, draft, publish and measure posts on your [Threads](https://www.threads.net) account.**

[![CI](https://github.com/pete-builds/mcp-threads/actions/workflows/ci.yml/badge.svg)](https://github.com/pete-builds/mcp-threads/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

It is a small self-hosted server that uses Meta's official Threads API. It runs in Docker on a machine you leave on, and your clients connect to it over HTTP. Once it is connected, you can ask for things like:

- "Split this draft into a thread and show me the pieces. Don't post it yet."
- "Which of my last ten posts got the most replies?"
- "Read the replies to my latest post and draft an answer to each question."
- "Post this image with alt text."

## Why use this one

- **Posting takes two steps.** `create_post` makes a draft that nobody can see. `publish_post` makes it live.
- **Long text becomes a proper thread.** It splits on paragraphs, then sentences, then words. If a post fails partway through, you get back what went live and what is left.
- **Limits are checked before anything is sent.** That covers post length (emoji included), links per post, and Meta's own count of your daily quota. In a thread, the quota is checked for the whole thread first, and links are checked one post at a time.
- **One copy of your Threads token.** It stays on the server. Clients only hold a separate password for this server.

If you want something that runs only while a desktop app is open, a stdio Threads server is a simpler fit.

## Quick start

You need Docker, a **public** Threads account, and a Meta developer app with the Threads use case.

**1. Get a Threads token.** Follow [Getting a token](docs/token.md#getting-a-token). You finish with an app ID, an app secret and a token.

**2. Configure it.**

```bash
git clone https://github.com/pete-builds/mcp-threads.git
cd mcp-threads
cp .env.example .env
chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Fill in four values in `.env`:

| Variable | Value |
|---|---|
| `THREADS_APP_ID` | From your Meta app |
| `THREADS_APP_SECRET` | From your Meta app |
| `THREADS_SEED_TOKEN` | The Threads token from step 1 |
| `MCP_AUTH_TOKEN` | The random string the last command printed. Clients use it to connect. |

**3. Start it.** Version 0.3.0 is not on the image registry yet, so build it first:

```bash
docker build -t ghcr.io/pete-builds/mcp-threads:0.3.0 .
docker compose up -d
curl http://localhost:3726/healthz
```

A working server answers with `"status": "ok"`. The compose file uses host networking, which suits Linux. On Docker Desktop, replace `network_mode: host` with `ports: ["3726:3726"]`.

**4. Connect a client.** For Claude Code:

```bash
claude mcp add --transport http --scope user threads http://<host>:3726/mcp \
  --header "Authorization: Bearer <MCP_AUTH_TOKEN>"
```

<details>
<summary>JSON config for other clients</summary>

```json
{
  "mcpServers": {
    "threads": {
      "type": "http",
      "url": "http://<host>:3726/mcp",
      "headers": { "Authorization": "Bearer <MCP_AUTH_TOKEN>" }
    }
  }
}
```

</details>

Start a new session so the client loads the tools, then ask: "Who am I on Threads?"

## Keep the token alive

A Threads token lasts 60 days, and an expired one cannot be renewed. The server renews it for you, but **only when a tool calls the Threads API during the last 15 days of the token's life**. There is no background timer. If nobody uses the server in that window, the token dies and you have to get a new one.

If you start with a freshly generated token and post or read at least once a week, you are covered. If the server may sit idle, schedule a weekly `whoami` call from any MCP client, and point an uptime monitor at `/healthz`, which returns `503` once 14 days or fewer remain. Always start with a fresh token: the server counts 60 days from the day it first sees one, so an older token can die without a warning. See [Keeping it alive](docs/token.md#keeping-it-alive).

## Tools

| Tool | What it does |
|---|---|
| **Write** | |
| `create_post` | Draft a text post, an image post, or a reply to any post. Not visible to anyone. |
| `get_container_status` | Check whether an image draft is ready to publish. |
| `publish_post` | Publish a draft. **Goes live.** |
| `preview_chain` | Show how long text would split. Sends nothing. |
| `post_chain` | Split long text and publish it as a thread. **Goes live in one step.** |
| `delete_post` | Delete a post. Off by default: it needs [an extra permission](docs/token.md#permissions). |
| **Read** | |
| `whoami` | Your profile. Also a quick connection test. |
| `list_posts` | Your recent posts, with links. |
| `get_replies` | Replies to a post: top level, or the whole conversation. |
| `get_post_insights` | Views, likes, replies, reposts, quotes and shares for one post. |
| `get_account_insights` | Views, likes, replies, reposts, quotes, link clicks, followers and demographics for your account. |
| **Check** | |
| `get_publishing_limit` | How much of Meta's daily quota you have used. |
| `token_status` | Days left on the token. Never shows the token. |

**The server does not ask before it publishes.** It marks which tools write and which delete, and your client decides whether to prompt you. Keep approval turned on for `publish_post`, `post_chain` and `delete_post`.

## Limits

| Limit | Value |
|---|---|
| Post length | 500 UTF-8 bytes. Most emoji cost 4 or more. |
| Links | 5 different links per post |
| Images | One JPEG or PNG per post, at a public URL that Meta can download |
| Alt text | 1000 characters |
| Daily quota | 250 posts, 1000 replies, 100 deletes, over a rolling 24 hours |

A new thread of N posts uses 1 post and N-1 replies. A thread added under an existing post uses N replies. Video, carousels and quote posts are not supported.

## More

- [Token guide](docs/token.md): getting a token, permissions, renewal, replacing a dead one
- [Operations guide](docs/operations.md): all settings, monitoring, security, error format, troubleshooting
- [Changelog](CHANGELOG.md)
- [Security policy](SECURITY.md)

## Development

```bash
uv venv --python 3.13 .venv
uv pip install -r requirements-dev.in --python .venv/bin/python
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
```

`server.py` wires everything together, `tools/` holds the MCP tools, and `clients/` holds the Threads API and token code. To run it without HTTP or a bearer token, see [Running over stdio](docs/operations.md#running-over-stdio).

## License

[MIT](LICENSE)
