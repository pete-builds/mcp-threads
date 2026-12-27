# Threads token guide

## Getting a token

### 1. Create the app

In the [Meta App Dashboard](https://developers.facebook.com/apps/), create an app with the **Threads** use case. Copy the app ID and the **Threads App secret** from App settings > Basic.

You do not need App Review to post to your own account. You only need it to post for other people.

### 2. Add the permissions

Add these **before** you generate a token. A token only carries the permissions the app had at that moment, and renewing it does not add more.

### Permissions

| Permission | Needed for |
|---|---|
| `threads_basic` | Everything |
| `threads_content_publish` | Publishing |
| `threads_read_replies` | `get_replies` |
| `threads_manage_replies` | Replying |
| `threads_manage_insights` | Both insights tools |
| `threads_delete` | `delete_post` (optional) |

`threads_delete` is a special case. The dashboard offers it, but the OAuth authorize step can reject it. The server assumes you do not have it, so `delete_post` refuses before it calls Meta. If your token does have it, list all of your permissions in `THREADS_GRANTED_SCOPES`, or set that variable to empty to skip the check.

### 3. Generate the token

Use the **User Token Generator** on the Threads use case's Settings page:

1. Make sure the Threads account is public. Private accounts cannot generate a token.
2. Add the account under **Add or Remove Threads Testers**.
3. Accept the invite in Threads: Settings > Account > Website permissions > Invites.
4. Reload the dashboard's Settings page and generate the token.
5. Put it in `.env` as `THREADS_SEED_TOKEN` and start the server soon after. The server cannot see when Meta issued the token, so it counts 60 days from its own first start. If you wait 30 days, the real expiry comes 30 days before the date the server shows.

### If the generator is not available: OAuth

`bootstrap.py` runs the browser login and prints a 60-day token. Run it on your own computer, not in the container.

Meta rejects plain `http://` redirect addresses, including the script's default of `http://127.0.0.1:8766/callback`. Use an HTTPS address on a site you control, such as `https://example.com/threads-callback`. The page does not have to exist, but it must not redirect. Register the address as a redirect URI in the dashboard, then copy it back from the dashboard exactly, because Meta may add a trailing slash.

```bash
export THREADS_APP_ID=...
export THREADS_APP_SECRET=...
export THREADS_REDIRECT_URI=https://example.com/threads-callback
export THREADS_SCOPES=threads_basic,threads_content_publish,threads_read_replies,threads_manage_replies,threads_manage_insights
python3 bootstrap.py
```

After you approve the login, the browser lands on that address, often on a 404 page. Copy the whole URL from the address bar and paste it into the script. The code on its own is not enough. Do it promptly, because the code in the URL is short-lived and works once.

Set `THREADS_SCOPES` as shown. The script's default list leaves out insights and includes `threads_delete`. The script does not read `.env`.

## Keeping it alive

This section describes the HTTP server, which is what Docker runs. [Over stdio](operations.md#running-over-stdio) there is no timer, and only a tool call that reaches the Threads API between day 45 and day 60 renews the token.

Threads has no separate refresh token. The access token renews itself, and each renewal replaces it.

- **Days 0 to 45:** the server uses the token as it is.
- **Day 45:** the server renews the token and saves the new one. The 60 days start again. No tool call is needed.
- **If renewal fails:** the server logs `token renewal check failed` and tries again every hour. A tool call that reaches the Threads API also tries.
- **After day 60:** the token is dead. No API call can bring it back.

The server must be running at some point between day 45 and day 60. If it was off on day 45, it renews when it starts.

Watch `/healthz` as well. It returns `503` once 14 days or fewer remain, which means that renewal is not working and you have about two weeks to fix it. See [Monitoring](operations.md#monitoring).

## Where it is stored

The server copies `THREADS_SEED_TOKEN` to the `threads-data` Docker volume on first start. After that it uses only the copy on the volume and ignores the one in `.env`. The file is `/data/token.json`, readable only by the server's user.

Keep that volume. If you delete it, the server falls back to the token in `.env`, which may have expired by then.

## Replacing a dead token

A new token in `.env` does nothing while the old one is still on the volume. Remove the old one too:

1. [Generate a new token](#3-generate-the-token) and put it in `.env` as `THREADS_SEED_TOKEN`.
2. Delete the old token file and restart. The rest of the volume holds the local quota log, so keep it. If you changed `THREADS_DATA_DIR`, use that path instead of `/data`.

   ```bash
   docker compose down
   docker compose run --rm mcp-threads rm -f /data/token.json
   docker compose up -d
   ```

3. Call `whoami` to confirm that it works.

Use the same steps to add a permission to a working token. If the new permission is `threads_delete`, or you have set `THREADS_GRANTED_SCOPES` yourself, also list every permission the token now has in `THREADS_GRANTED_SCOPES` before the restart. Otherwise the server still refuses the call.
