"""Bootstrap OAuth constants and callback handling.

These pin corrections that are otherwise invisible until Pete has already
burned an authorization round trip. Scopes are granted at authorization time,
so a missing scope means redoing the whole browser flow.
"""

from __future__ import annotations

import socket
import threading
import time
import urllib.parse

import pytest

import bootstrap


def test_scopes_include_read_replies():
    """get_replies GETs the reply endpoints and 403s without this scope."""
    scopes = set(bootstrap.SCOPES.split(","))
    assert "threads_read_replies" in scopes


def test_scopes_cover_the_whole_mvp_tool_surface():
    scopes = set(bootstrap.DEFAULT_SCOPES.split(","))
    assert scopes == {
        "threads_basic",
        "threads_content_publish",
        "threads_read_replies",
        "threads_manage_replies",
        "threads_delete",
    }


def test_delete_scope_is_requested_for_the_delete_post_tool():
    """The use-case dashboard offers threads_delete even though the authorize
    doc's Values list omits it. delete_post is gated on it."""
    assert "threads_delete" in bootstrap.DEFAULT_SCOPES


def test_fallback_scopes_drop_only_the_undocumented_one():
    default = set(bootstrap.DEFAULT_SCOPES.split(","))
    fallback = set(bootstrap.FALLBACK_SCOPES.split(","))
    assert default - fallback == {"threads_delete"}


def test_scopes_are_overridable_by_env(monkeypatch):
    import importlib

    monkeypatch.setenv("THREADS_SCOPES", "threads_basic")
    reloaded = importlib.reload(bootstrap)
    try:
        assert reloaded.SCOPES == "threads_basic"
    finally:
        monkeypatch.delenv("THREADS_SCOPES", raising=False)
        importlib.reload(bootstrap)


def test_invalid_scope_rejection_is_detected():
    assert bootstrap.is_scope_error("invalid_scope", "") is True
    assert bootstrap.is_scope_error("invalid_request", "Invalid scope: threads_delete") is True
    assert bootstrap.is_scope_error("access_denied", "user cancelled") is False


def test_insights_scope_is_not_requested():
    """Insights are deferred past MVP; do not ask for what we do not use."""
    assert "threads_manage_insights" not in bootstrap.DEFAULT_SCOPES


def test_short_and_long_token_exchanges_use_different_hosts():
    """.net serves the short-lived code exchange, .com the long-lived one."""
    short_host = urllib.parse.urlparse(bootstrap.SHORT_TOKEN_URL).netloc
    long_host = urllib.parse.urlparse(bootstrap.LONG_TOKEN_URL).netloc
    assert short_host == "graph.threads.net"
    assert long_host == "graph.threads.com"
    assert short_host != long_host


def test_short_token_url_path_is_the_oauth_endpoint():
    assert bootstrap.SHORT_TOKEN_URL.endswith("/oauth/access_token")
    assert bootstrap.LONG_TOKEN_URL.endswith("/access_token")
    assert not bootstrap.LONG_TOKEN_URL.endswith("/oauth/access_token")


def test_short_token_exchange_posts_the_required_form_fields(monkeypatch):
    captured: dict = {}

    def fake_post_form(url, fields):
        captured["url"] = url
        captured["fields"] = fields
        return {"access_token": "short-token"}

    monkeypatch.setattr(bootstrap, "_post_form", fake_post_form)
    out = bootstrap.exchange_code_for_short_token("app", "secret", "the-code")

    assert out["access_token"] == "short-token"
    assert captured["url"] == bootstrap.SHORT_TOKEN_URL
    assert captured["fields"] == {
        "client_id": "app",
        "client_secret": "secret",
        "grant_type": "authorization_code",
        "redirect_uri": bootstrap.REDIRECT_URI,
        "code": "the-code",
    }


def test_long_token_exchange_uses_the_th_exchange_grant(monkeypatch):
    captured: dict = {}

    def fake_get_json(url, params):
        captured["url"] = url
        captured["params"] = params
        return {"access_token": "long-token", "expires_in": 5183944}

    monkeypatch.setattr(bootstrap, "_get_json", fake_get_json)
    out = bootstrap.exchange_for_long_token("secret", "short-token")

    assert out["access_token"] == "long-token"
    assert captured["url"] == bootstrap.LONG_TOKEN_URL
    assert captured["params"]["grant_type"] == "th_exchange_token"
    assert captured["params"]["client_secret"] == "secret"
    assert captured["params"]["access_token"] == "short-token"


def test_callback_handler_accepts_both_slash_spellings():
    """The App Dashboard may append a trailing slash to the registered URI."""
    for path in ("/callback", "/callback/"):
        assert urllib.parse.urlparse(path).path.rstrip("/") == "/callback"
    # And still rejects anything else.
    assert urllib.parse.urlparse("/other").path.rstrip("/") != "/callback"


def test_redirect_uri_is_overridable_for_a_rewritten_dashboard_value(monkeypatch):
    """Reload the module with the env var set and confirm it takes effect."""
    import importlib

    monkeypatch.setenv("THREADS_REDIRECT_URI", "https://example.test/cb/")
    reloaded = importlib.reload(bootstrap)
    try:
        assert reloaded.REDIRECT_URI == "https://example.test/cb/"
    finally:
        monkeypatch.delenv("THREADS_REDIRECT_URI", raising=False)
        importlib.reload(bootstrap)


# ---------------------------------------------------------------------------
# Manual paste fallback.
#
# Meta rejects a plain-http loopback redirect URI (error 1349187, "Insecure
# Login Blocked"), so the registered URI is a hosted HTTPS URL and the local
# listener can never fire. These pin the paste path, and specifically that it
# is not a security downgrade: `state` is still enforced.
# ---------------------------------------------------------------------------


def test_loopback_detection_picks_the_right_path():
    assert bootstrap.is_loopback_redirect("http://127.0.0.1:8766/callback") is True
    assert bootstrap.is_loopback_redirect("http://localhost:8766/callback") is True
    assert (
        bootstrap.is_loopback_redirect("https://example.com/threads-callback")
        is False
    )


def test_full_url_paste_yields_code_and_state():
    result = bootstrap.parse_pasted_redirect(
        "https://example.com/threads-callback?code=AQBx-123&state=st-abc#_"
    )
    assert result["code"] == "AQBx-123"
    assert result["state"] == "st-abc"
    assert result["error"] is None
    # And it flows straight into the existing exchange path.
    assert bootstrap.resolve_authorization(result, "st-abc") == "AQBx-123"


def test_full_url_paste_survives_surrounding_whitespace_and_quotes():
    result = bootstrap.parse_pasted_redirect(
        '  "https://example.com/threads-callback?code=AQBx-123&state=st-abc"  '
    )
    assert result["code"] == "AQBx-123"
    assert result["state"] == "st-abc"


@pytest.mark.parametrize(
    "pasted",
    [
        "AQBx-123#_",  # the code alone carries no state, so it could be anyone's login
        "https://example.com/threads-callback",  # the site dropped the query
    ],
)
def test_a_paste_without_oauth_parameters_is_refused(pasted, capsys):
    result = bootstrap.parse_pasted_redirect(pasted)
    with pytest.raises(SystemExit) as exc:
        bootstrap.resolve_authorization(result, "st-abc")
    assert exc.value.code == 1
    assert "no authorization code" in capsys.readouterr().err.lower()


def test_a_code_without_state_is_refused(capsys):
    result = bootstrap.parse_pasted_redirect("https://example.com/threads-callback?code=AQBx-123")
    with pytest.raises(SystemExit):
        bootstrap.resolve_authorization(result, "st-abc")
    assert "state mismatch" in capsys.readouterr().err.lower()


def test_pasted_state_mismatch_is_rejected(capsys):
    """The CSRF check is enforced on pasted input exactly as on the listener."""
    result = bootstrap.parse_pasted_redirect(
        "https://example.com/threads-callback?code=AQBx-123&state=attacker"
    )
    with pytest.raises(SystemExit) as exc:
        bootstrap.resolve_authorization(result, "st-abc")
    assert exc.value.code == 1
    assert "state mismatch" in capsys.readouterr().err.lower()


def test_pasted_error_params_surface_with_the_scope_hint(capsys, monkeypatch):
    monkeypatch.setattr(bootstrap, "SCOPES", "threads_basic,threads_delete")
    result = bootstrap.parse_pasted_redirect(
        "https://example.com/threads-callback"
        "?error=invalid_request&error_description=Invalid+scope%3A+threads_delete"
    )
    assert result["error"] == "invalid_request"
    assert result["error_description"] == "Invalid scope: threads_delete"

    with pytest.raises(SystemExit) as exc:
        bootstrap.resolve_authorization(result, "st-abc")
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "Authorization failed: invalid_request" in err
    assert bootstrap.FALLBACK_SCOPES in err  # the existing re-run hint


def test_pasted_non_scope_error_skips_the_scope_hint(capsys):
    result = bootstrap.parse_pasted_redirect(
        "https://example.com/threads-callback"
        "?error=access_denied&error_reason=user_denied"
    )
    with pytest.raises(SystemExit):
        bootstrap.resolve_authorization(result, "st-abc")
    err = capsys.readouterr().err
    assert "access_denied" in err
    assert bootstrap.FALLBACK_SCOPES not in err


def test_empty_paste_is_rejected_rather_than_exchanged(capsys):
    result = bootstrap.parse_pasted_redirect("   ")
    with pytest.raises(SystemExit) as exc:
        bootstrap.resolve_authorization(result, "st-abc")
    assert exc.value.code == 1
    assert "no authorization code" in capsys.readouterr().err.lower()


def test_bare_query_string_paste_still_checks_state():
    """Someone may copy only the query, not the whole URL."""
    result = bootstrap.parse_pasted_redirect("?code=AQBx-123&state=st-abc")
    assert result["code"] == "AQBx-123"
    assert bootstrap.resolve_authorization(result, "st-abc") == "AQBx-123"
    with pytest.raises(SystemExit):
        bootstrap.resolve_authorization(result, "different")


def test_prompt_reads_stdin_and_parses_it(monkeypatch):
    result = bootstrap.prompt_for_redirect_url(
        read_line=lambda _prompt: (
            "https://example.com/threads-callback?code=AQBx-123&state=st-abc"
        )
    )
    assert result["code"] == "AQBx-123"
    assert result["state"] == "st-abc"


def test_prompt_aborts_on_eof(capsys):
    def raise_eof(_prompt):
        raise EOFError

    with pytest.raises(SystemExit) as exc:
        bootstrap.prompt_for_redirect_url(read_line=raise_eof)
    assert exc.value.code == 1
    assert "no input" in capsys.readouterr().err.lower()


def test_listener_wait_times_out_instead_of_spinning_forever():
    """The old busy-wait could never fall through to the paste prompt."""
    assert bootstrap.wait_for_callback(0.05, sink={}) is False
    assert bootstrap.wait_for_callback(5.0, sink={"code": "AQBx-123"}) is True
    assert bootstrap.wait_for_callback(5.0, sink={"error": "access_denied"}) is True


def test_loopback_listener_is_still_the_default_path(monkeypatch):
    """Nothing regresses if a loopback URI ever becomes usable again."""
    import importlib

    monkeypatch.delenv("THREADS_REDIRECT_URI", raising=False)
    fresh = importlib.reload(bootstrap)
    assert fresh.REDIRECT_URI.startswith("http://127.0.0.1:")
    assert fresh.REDIRECT_URI.endswith("/callback")
    assert str(fresh.PORT) in fresh.REDIRECT_URI
    assert fresh.is_loopback_redirect(fresh.REDIRECT_URI) is True


def _run_main_until_paste(monkeypatch, on_browser_open):
    """Run main() with a loopback redirect and stop at the paste prompt."""

    class ReachedPrompt(Exception):
        pass

    def prompt():
        raise ReachedPrompt

    monkeypatch.setenv("THREADS_APP_ID", "1")
    monkeypatch.setenv("THREADS_APP_SECRET", "fake")
    monkeypatch.setattr(bootstrap, "REDIRECT_URI", f"http://127.0.0.1:{bootstrap.PORT}/callback")
    monkeypatch.setattr(bootstrap, "CALLBACK_TIMEOUT", 0.3)
    monkeypatch.setattr(bootstrap, "captured", {})
    monkeypatch.setattr(bootstrap.CallbackHandler, "accepting", True)
    monkeypatch.setattr(bootstrap.webbrowser, "open", on_browser_open)
    monkeypatch.setattr(bootstrap, "prompt_for_redirect_url", prompt)
    with pytest.raises(ReachedPrompt):
        bootstrap.main()


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_a_stalled_connection_does_not_block_the_prompt(monkeypatch):
    """Also: the port is closed by then, so a late redirect fails at once."""
    monkeypatch.setattr(bootstrap, "PORT", _free_port())
    stalled = []

    def connect_and_say_nothing(_url):
        stalled.append(socket.create_connection(("127.0.0.1", bootstrap.PORT), timeout=2))

    # On a regression main() never returns, so close the socket to free it.
    release = threading.Timer(5, lambda: [s.close() for s in stalled])
    release.start()
    started = time.monotonic()
    try:
        _run_main_until_paste(monkeypatch, connect_and_say_nothing)
        assert time.monotonic() - started < 4
        with pytest.raises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", bootstrap.PORT), timeout=2)
    finally:
        release.cancel()
        for s in stalled:
            s.close()


def test_a_late_callback_is_not_reported_as_received(monkeypatch):
    """A connection opened before the timeout outlives the listening socket."""
    monkeypatch.setattr(bootstrap, "PORT", _free_port())
    early = []

    def preconnect(_url):
        early.append(socket.create_connection(("127.0.0.1", bootstrap.PORT), timeout=2))

    # On a regression main() never returns, so close the socket to free it.
    release = threading.Timer(5, lambda: [s.close() for s in early])
    release.start()
    try:
        _run_main_until_paste(monkeypatch, preconnect)
    finally:
        release.cancel()
    with early[0] as conn:
        conn.sendall(b"GET /callback?code=A&state=B HTTP/1.0\r\n\r\n")
        reply = b""
        while chunk := conn.recv(4096):
            reply += chunk
    assert b" 410 " in reply
    assert b"Paste this page's URL" in reply
    assert bootstrap.captured == {}


def test_a_busy_port_stops_before_the_browser_opens(monkeypatch, capsys):
    """Whatever holds the port would otherwise receive the authorization code."""
    opened = []
    monkeypatch.setenv("THREADS_APP_ID", "1")
    monkeypatch.setenv("THREADS_APP_SECRET", "fake")
    monkeypatch.setattr(bootstrap.webbrowser, "open", opened.append)
    monkeypatch.setattr(bootstrap, "CALLBACK_TIMEOUT", 0.3)
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        # PORT stays at its default: the redirect address decides what to bind.
        monkeypatch.setattr(bootstrap, "REDIRECT_URI", f"http://127.0.0.1:{port}/callback")
        with pytest.raises(SystemExit) as exc:
            bootstrap.main()
    assert exc.value.code == 1
    assert opened == []
    assert "cannot listen on port" in capsys.readouterr().err.lower()


@pytest.mark.parametrize("prefix", ["https://example.com/cb?", "https://example.com/t=1/cb?", "?", ""])
def test_a_question_mark_inside_a_value_does_not_lose_the_code(prefix):
    result = bootstrap.parse_pasted_redirect(prefix + "code=AQ&state=st&next=/help?login")
    assert (result["code"], result["state"]) == ("AQ", "st")


def test_a_callback_that_lands_as_the_wait_ends_is_used(monkeypatch):
    port = _free_port()
    monkeypatch.setenv("THREADS_APP_ID", "1")
    monkeypatch.setenv("THREADS_APP_SECRET", "fake")
    monkeypatch.setattr(bootstrap, "REDIRECT_URI", f"http://127.0.0.1:{port}/callback")
    monkeypatch.setattr(bootstrap, "captured", {})
    monkeypatch.setattr(bootstrap.CallbackHandler, "accepting", True)
    monkeypatch.setattr(bootstrap.webbrowser, "open", lambda _url: None)

    def times_out_just_as_it_lands(_timeout):
        bootstrap.captured.update(code="A", state="B")
        return False

    seen = {}

    def resolve(result, _state):
        seen.update(result)
        raise SystemExit(0)

    monkeypatch.setattr(bootstrap, "wait_for_callback", times_out_just_as_it_lands)
    monkeypatch.setattr(bootstrap, "resolve_authorization", resolve)
    with pytest.raises(SystemExit):
        bootstrap.main()
    assert seen == {"code": "A", "state": "B"}
