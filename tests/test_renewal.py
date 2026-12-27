"""The token is renewed on a timer, with no tool call.

Renewal used to happen only inside a Threads API request, so a server nobody
used let its token expire.
"""

from __future__ import annotations

import asyncio
import logging

import httpx
import pytest
import respx

from clients import threads
from clients.tokenstore import LONG_LIVED_TTL_SECONDS, TokenStore
from tests.test_auth_required import TOKEN, load_server, serving  # noqa: F401
from tests.test_client import AUTH, DAY, GRAPH, REFRESHED, SEED, make_client, seed_volume

RENEWED = httpx.Response(
    200, json={"access_token": REFRESHED, "expires_in": LONG_LIVED_TTL_SECONDS}
)


async def wait_until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


def stored_token(data_dir) -> str:
    return TokenStore(data_dir / "token.json").load().access_token


@respx.mock
async def test_idle_server_renews_a_due_token(load_server, tmp_path):  # noqa: F811
    """Start the real server, send it nothing, and the stored token changes."""
    route = respx.get(f"{AUTH}/refresh_access_token").mock(return_value=RENEWED)
    data = tmp_path / "data"
    seed_volume(data, SEED, age_days=46)
    server = load_server(MCP_AUTH_TOKEN=TOKEN)

    async with serving(server):
        await wait_until(lambda: stored_token(data) == REFRESHED)

    assert route.call_count == 1
    assert "token-renewal" not in {t.get_name() for t in asyncio.all_tasks()}


@respx.mock
async def test_idle_server_leaves_a_young_token_alone(load_server, tmp_path):  # noqa: F811
    route = respx.get(f"{AUTH}/refresh_access_token").mock(return_value=RENEWED)
    data = tmp_path / "data"
    seed_volume(data, SEED, age_days=10)
    server = load_server(MCP_AUTH_TOKEN=TOKEN)

    async with serving(server):
        await asyncio.sleep(0.05)

    assert route.call_count == 0
    assert stored_token(data) == SEED


@respx.mock
async def test_failed_renewals_are_retried(tmp_path, monkeypatch, caplog):
    """A refusal and a network error must not end the timer, or log the token."""
    monkeypatch.setattr(threads, "RENEWAL_RETRY_SECONDS", 0.01)
    respx.get(f"{AUTH}/refresh_access_token").mock(
        side_effect=[httpx.Response(500), httpx.ConnectError(f"access_token={SEED}"), RENEWED]
    )
    seed_volume(tmp_path, SEED, age_days=46)
    client = make_client(tmp_path, seed=None)

    with caplog.at_level(logging.ERROR, logger="mcp-threads.client"):
        task = asyncio.create_task(client.keep_token_renewed())
        await wait_until(lambda: stored_token(tmp_path) == REFRESHED)
        task.cancel()

    failures = [r.getMessage() for r in caplog.records if "renewal check failed" in r.message]
    assert len(failures) == 2
    assert SEED not in "".join(failures)
    await client.close()


@pytest.mark.parametrize(
    ("age_days", "expected"),
    [
        pytest.param(10, threads.RENEWAL_CHECK_SECONDS, id="far-off-so-capped"),
        pytest.param(44.9, 0.1 * DAY, id="due-soon-so-wakes-on-time"),
        pytest.param(46, threads.RENEWAL_RETRY_SECONDS, id="overdue-so-retries"),
    ],
)
async def test_sleep_ends_when_the_renewal_is_due(tmp_path, age_days, expected):
    seed_volume(tmp_path, SEED, age_days=age_days)
    client = make_client(tmp_path, seed=None)
    client.load_state()
    assert client._seconds_to_next_renewal_check() == pytest.approx(expected, abs=5)
    await client.close()


async def test_no_token_waits_and_does_not_spin(tmp_path):
    client = make_client(tmp_path, seed=None)
    assert client._seconds_to_next_renewal_check() == threads.RENEWAL_RETRY_SECONDS
    await client.close()


async def test_stdio_does_not_start_the_timer(load_server):  # noqa: F811
    """Several stdio processes can share one store and would renew it at once."""
    server = load_server(MCP_TRANSPORT="stdio", THREADS_SEED_TOKEN=SEED)
    async with server.lifespan(server.mcp):
        assert server.client._renewal is None


@respx.mock
async def test_shutdown_waits_for_a_renewal_in_flight(tmp_path):
    """Meta has replaced the token but the reply is still on its way."""
    requested = asyncio.Event()

    async def slow_reply(_request):
        requested.set()
        await asyncio.sleep(0.05)
        return RENEWED

    respx.get(f"{AUTH}/refresh_access_token").mock(side_effect=slow_reply)
    seed_volume(tmp_path, SEED, age_days=46)
    client = make_client(tmp_path, seed=None)
    client.start_renewal()
    async with asyncio.timeout(5):
        await requested.wait()
        await client.close()
    assert stored_token(tmp_path) == REFRESHED


@respx.mock
async def test_401_on_a_token_already_replaced_uses_the_new_one(tmp_path):
    """The timer replaces the token while a tool call holds the old one."""
    refresh = respx.get(f"{AUTH}/refresh_access_token").mock(return_value=RENEWED)
    seed_volume(tmp_path, SEED, age_days=10)
    client = make_client(tmp_path, seed=None)

    async def me(request):
        if request.url.params["access_token"] == SEED:
            if refresh.call_count == 0:
                await client._refresh_token(client._state)
            return httpx.Response(401)
        return httpx.Response(200, json={"id": "77"})

    respx.get(f"{GRAPH}/me").mock(side_effect=me)
    assert (await client.get_profile())["id"] == "77"
    assert refresh.call_count == 1, "refreshed the token that had just been issued"
    await client.close()


async def test_a_non_finite_expiry_does_not_end_the_timer(tmp_path):
    """json accepts NaN, and asyncio.sleep(NaN) raises."""
    seed_volume(tmp_path, SEED, age_days=float("nan"))
    client = make_client(tmp_path, seed=None)
    client.load_state()
    assert client._seconds_to_next_renewal_check() == threads.RENEWAL_RETRY_SECONDS
    await client.close()
