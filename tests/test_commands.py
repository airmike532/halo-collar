"""The three commands (Skynet fork): find collar, fences, beacons."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from custom_components.halo_collar.api.client import HaloClient
from custom_components.halo_collar.api.exceptions import HaloApiError, HaloConnectionError
from custom_components.halo_collar.api.models import TokenSet
from tests.fake_http import FakeResponse, FakeSession
from tests.payloads import TOKEN

API = "https://api.halocollar.com"
TOKEN_URL = "https://auth.halocollar.com/connect/token"
VERSION = {"Halo-ParallelCall-Version": "7"}


def _client(session: FakeSession, *, expired: bool = False) -> HaloClient:
    delta = timedelta(minutes=-5 if expired else 30)
    tokens = TokenSet(access_token="a", refresh_token="r", expires_at=(datetime.now(timezone.utc) + delta).timestamp())

    async def _save(_tokens: TokenSet) -> None:
        return None

    return HaloClient(session, tokens, app_instance_id="i", timezone_name="UTC", on_tokens_updated=_save)  # type: ignore[arg-type]


def _writes(session: FakeSession) -> list[tuple[str, str, dict]]:
    return [call for call in session.calls if call[0] == "PUT"]


async def test_find_collar_learns_the_call_version_first_then_puts_once() -> None:
    """The first write fetches the parallel-call version; the find is one PUT with no body, 204 answered."""
    session = FakeSession()
    session.add("GET", f"{API}/system/server-date-time", FakeResponse(200, {"now": "x"}, VERSION))
    session.add("PUT", f"{API}/collar/c1/find", FakeResponse(204))
    client = _client(session)
    assert await client.async_find_collar("c1") is None
    writes = _writes(session)
    assert [url for _, url, _ in writes] == [f"{API}/collar/c1/find"]
    assert writes[0][2]["json"] is None
    assert writes[0][2]["headers"]["Halo-ParallelCall-Version"] == "7"
    assert session.calls[0][1] == f"{API}/system/server-date-time"


async def test_a_known_call_version_is_not_fetched_again() -> None:
    """After a response carried the version, a write goes straight out."""
    session = FakeSession()
    session.add("GET", f"{API}/system/server-date-time", FakeResponse(200, {}, VERSION))
    session.add("PUT", f"{API}/pet/p1/instant-mode", FakeResponse(200, {"desiredMode": {"fencesOn": False}}, VERSION))
    session.add("PUT", f"{API}/pet/p1/instant-mode", FakeResponse(200, {}, VERSION))
    client = _client(session)
    await client.async_set_fences("p1", False)
    await client.async_set_fences("p1", True)
    assert [m for m, *_ in session.calls].count("GET") == 1


async def test_fences_and_beacons_send_the_documented_bodies() -> None:
    """Fences: ModePatch with BeaconsOn left alone (null). Beacons: IsAssigned for the pet."""
    session = FakeSession()
    session.add("GET", f"{API}/system/server-date-time", FakeResponse(200, {}, VERSION))
    session.add("PUT", f"{API}/pet/p1/instant-mode", FakeResponse(200, {}))
    session.add("PUT", f"{API}/beacon/set-is-assigned/p1", FakeResponse(204))
    client = _client(session)
    await client.async_set_fences("p1", True)
    await client.async_set_beacons("p1", False)
    bodies = [kwargs["json"] for _, _, kwargs in _writes(session)]
    assert bodies == [{"ModePatch": {"FencesOn": True, "BeaconsOn": None}}, {"IsAssigned": False}]


async def test_a_refused_command_raises_and_is_never_retried() -> None:
    """A 4xx/5xx raises HaloApiError after exactly one PUT."""
    session = FakeSession()
    session.add("GET", f"{API}/system/server-date-time", FakeResponse(200, {}, VERSION))
    session.add("PUT", f"{API}/collar/c1/find", FakeResponse(400, {"errorCode": 3001, "message": "stale"}))
    with pytest.raises(HaloApiError):
        await _client(session).async_find_collar("c1")
    assert len(_writes(session)) == 1


async def test_a_connection_error_on_a_command_is_not_retried() -> None:
    """A transport failure raises HaloConnectionError after one PUT: the command may or may not have reached Halo."""
    import aiohttp

    session = FakeSession()
    session.add("GET", f"{API}/system/server-date-time", FakeResponse(200, {}, VERSION))
    session.add("PUT", f"{API}/pet/p1/instant-mode", aiohttp.ClientConnectionError("down"))
    with pytest.raises(HaloConnectionError):
        await _client(session).async_set_fences("p1", True)
    assert len(_writes(session)) == 1


async def test_an_expired_login_on_a_command_refreshes_once_and_sends_once_more() -> None:
    """401 on a write: refresh the login, then one more PUT; a second 401 is not retried again."""
    session = FakeSession()
    session.add("GET", f"{API}/system/server-date-time", FakeResponse(200, {}, VERSION))
    session.add("PUT", f"{API}/collar/c1/find", FakeResponse(401, {"error": "expired"}))
    session.add("POST", TOKEN_URL, FakeResponse(200, TOKEN))
    session.add("PUT", f"{API}/collar/c1/find", FakeResponse(401, {"error": "expired"}))
    with pytest.raises(HaloApiError):
        await _client(session).async_find_collar("c1")
    assert len(_writes(session)) == 2
