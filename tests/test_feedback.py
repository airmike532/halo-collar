"""Manual feedback (Skynet fork, 0.1.2 to 0.1.5): Warning, Boundary, Emergency, Whistle.

Everything here is mocked. No test talks to Halo, and none may: these commands act on a dog.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from custom_components.halo_collar.api import client as client_module
from custom_components.halo_collar.api.client import HaloClient
from custom_components.halo_collar.api.exceptions import HaloApiError, HaloConnectionError
from custom_components.halo_collar.api.models import TokenSet
from custom_components.halo_collar.button import FEEDBACK
from custom_components.halo_collar.const import DOMAIN
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from tests.conftest import entry_data, entry_options
from tests.fake_http import FakeResponse, FakeSession
from tests.payloads import COLLARS, TOKEN, account_map

API = "https://api.halocollar.com"
CORRECTION = f"{API}/pet/p1/run-instant-correction/"
VERSION = {"Halo-ParallelCall-Version": "7"}


@pytest.fixture(autouse=True)
def waits(monkeypatch) -> list[float]:
    """Record the wake-up waits instead of sleeping."""
    slept: list[float] = []

    async def _sleep(seconds: float) -> None:
        slept.append(seconds)

    fake = SimpleNamespace(sleep=_sleep, gather=asyncio.gather, Lock=asyncio.Lock)
    monkeypatch.setattr(client_module, "asyncio", fake)
    return slept


def _client(session: FakeSession) -> HaloClient:
    tokens = TokenSet(
        access_token="a",
        refresh_token="r",
        expires_at=(datetime.now(UTC) + timedelta(minutes=30)).timestamp(),
    )

    async def _save(_tokens: TokenSet) -> None:
        return None

    return HaloClient(
        session,  # type: ignore[arg-type]
        tokens,
        app_instance_id="instance-1",
        timezone_name="UTC",
        on_tokens_updated=_save,
    )


def _report(sequence: int) -> list[dict]:
    manifest = {"sequenceCode": sequence, "timestamp": f"t{sequence}"}
    return [{"petInfo": {"id": "p1"}, "telemetry": {"manifest": manifest}}]


def _session(
    *answers: FakeResponse | Exception, wakes: bool = True, rounds: int = 1
) -> FakeSession:
    """Halo's side of `rounds` feedback presses, with the given answers to the feedback POST."""
    session = FakeSession()
    session.add("GET", f"{API}/system/server-date-time", FakeResponse(200, {}, VERSION), times=20)
    session.add("POST", f"{API}/account/mobile-data", FakeResponse(200, {"mobileId": 42}))
    for number in range(rounds):
        session.add("GET", f"{API}/collar/my", FakeResponse(200, _report(number)))
        if wakes:
            session.add("GET", f"{API}/collar/my", FakeResponse(200, _report(number + 1)))
        else:
            session.add("GET", f"{API}/collar/my", FakeResponse(200, _report(number)), times=6)
    session.add("GET", f"{API}/account/my/map", FakeResponse(200, {}), times=rounds)
    for answer in answers:
        session.add("POST", CORRECTION, answer)
    return session


def _sent(session: FakeSession) -> list[dict]:
    return [
        kw["json"] for method, url, kw in session.calls if method == "POST" and url == CORRECTION
    ]


OK = FakeResponse(200, {"result": "Success"})


@pytest.mark.parametrize(
    ("kind", "seconds"),
    [("Warning", 4), ("FirstTime", 4), ("Escalation", 4), ("ReturnWhistle", 7)],
)
async def test_feedback_sends_one_command_with_a_short_deadline(kind: str, seconds: int) -> None:
    """One POST: the registered mobile id, the first number, Halo's type, and a deadline seconds away."""
    session = _session(OK)
    before = datetime.now(UTC)
    await _client(session).async_send_feedback("p1", kind)
    after = datetime.now(UTC)
    [body] = _sent(session)
    expires = datetime.fromisoformat(body.pop("ExpirationDate"))
    assert body == {"MobileId": 42, "CommandNumber": 1, "CorrectionType": kind}
    slack = timedelta(milliseconds=1)  # the deadline is cut to milliseconds
    assert before - slack <= expires - timedelta(seconds=seconds) <= after


async def test_the_collar_is_woken_before_the_command(waits) -> None:
    """0.1.5: ask for fresh telemetry, see a new collar report, only then send."""
    session = _session(OK)
    client = _client(session)
    await client.async_send_feedback("p1", "Warning")
    urls = [url for _, url, _ in session.calls]
    wake = urls.index(f"{API}/account/my/map")
    assert session.calls[wake][2]["params"]["RefreshTelemetry"] == "True"
    assert urls.index(f"{API}/collar/my") < wake < urls.index(CORRECTION)
    assert waits == [2]
    assert client.feedback_log[-1]["collar_woke"] is True


async def test_a_collar_that_stays_asleep_is_waited_for_12_seconds(waits) -> None:
    """No new report: the command still goes out once, and the log says the collar did not answer."""
    session = _session(OK, wakes=False)
    client = _client(session)
    await client.async_send_feedback("p1", "Warning")
    assert sum(waits) == 12
    assert len(_sent(session)) == 1
    assert client.feedback_log[-1]["collar_woke"] is False


async def test_the_mobile_is_registered_once_and_numbers_go_up() -> None:
    """A second press reuses the mobile id and sends the next command number."""
    session = _session(OK, OK, rounds=2)
    client = _client(session)
    await client.async_send_feedback("p1", "Warning")
    await client.async_send_feedback("p1", "ReturnWhistle")
    assert [url for _, url, _ in session.calls].count(f"{API}/account/mobile-data") == 1
    assert [body["CommandNumber"] for body in _sent(session)] == [1, 2]


async def test_an_old_command_number_is_corrected_once() -> None:
    """`oldCommandNumber` names the current number: send the next one, and remember it."""
    old = FakeResponse(200, {"result": "OldCommandNumber", "currentCommandNumber": 8})
    session = _session(old, OK, OK, rounds=2)
    client = _client(session)
    await client.async_send_feedback("p1", "Warning")
    await client.async_send_feedback("p1", "Warning")
    assert [body["CommandNumber"] for body in _sent(session)] == [1, 9, 10]


async def test_a_second_old_command_number_gives_up() -> None:
    """Never more than two sends for one press."""
    old = FakeResponse(200, {"result": "oldCommandNumber", "currentCommandNumber": 8})
    session = _session(old, old, OK)
    with pytest.raises(HaloApiError):
        await _client(session).async_send_feedback("p1", "Escalation")
    assert len(_sent(session)) == 2


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (FakeResponse(200, {"result": "Failed"}), HaloApiError),
        (FakeResponse(200, None), HaloApiError),
        (FakeResponse(500, {"message": "down"}), HaloApiError),
        (TimeoutError(), HaloConnectionError),
    ],
)
async def test_a_failed_feedback_raises_and_is_not_repeated(answer, error) -> None:
    """Any other answer, an HTTP error or a lost connection: one POST, then an error."""
    session = _session(answer, OK)
    with pytest.raises(error):
        await _client(session).async_send_feedback("p1", "Escalation")
    assert len(_sent(session)) == 1


async def test_an_expired_login_refreshes_and_posts_again() -> None:
    """401 on the feedback: refresh the login, then one more POST (still a POST, same number)."""
    session = _session(FakeResponse(401, {"error": "expired"}), OK)
    session.add("POST", "https://auth.halocollar.com/connect/token", FakeResponse(200, TOKEN))
    await _client(session).async_send_feedback("p1", "Warning")
    assert [body["CommandNumber"] for body in _sent(session)] == [1, 1]


@pytest.mark.parametrize(
    "payload", [{}, {"mobileId": None}, {"mobileId": True}, {"mobileId": "42"}]
)
async def test_without_a_usable_mobile_id_nothing_is_sent(payload) -> None:
    """Halo not returning a whole-number mobile id stops the command before the collar is touched."""
    session = FakeSession()
    session.add("GET", f"{API}/system/server-date-time", FakeResponse(200, {}, VERSION))
    session.add("POST", f"{API}/account/mobile-data", FakeResponse(200, payload))
    with pytest.raises(HaloApiError):
        await _client(session).async_send_feedback("p1", "Warning")
    assert _sent(session) == []


@pytest.mark.parametrize(
    ("pet", "kind"), [("p1", "Shock"), ("p1", "warning"), ("p1/../p2", "Warning"), ("", "Warning")]
)
async def test_unknown_types_and_odd_pet_ids_send_nothing(pet: str, kind: str) -> None:
    """Only Halo's known types, and only a plain pet id in the path."""
    session = FakeSession()
    with pytest.raises(HaloApiError):
        await _client(session).async_send_feedback(pet, kind)
    assert session.calls == []


# ---- the buttons in Home Assistant ----


async def _setup(hass, aioclient_mock, wifi: str = "socketconnected") -> None:
    account = account_map()
    account["pets"][0]["telemetry"]["wiFi"]["status"] = wifi
    aioclient_mock.get(f"{API}/account/my/map", json=account)
    aioclient_mock.get(f"{API}/collar/my", json=COLLARS)
    aioclient_mock.get(f"{API}/system/server-date-time", json={}, headers=VERSION)
    aioclient_mock.post(f"{API}/account/mobile-data", json={"mobileId": 42})
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="user-1",
        title="owner@example.com",
        data=entry_data(),
        options=entry_options(),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _press(hass, unique_id: str) -> None:
    entity_id = er.async_get(hass).async_get_entity_id("button", DOMAIN, unique_id)
    assert entity_id is not None
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)


def _posts(aioclient_mock) -> list[tuple[str, dict]]:
    return [
        (str(call[1]), call[2])
        for call in aioclient_mock.mock_calls
        if call[0].lower() == "post" and "run-instant-correction" in str(call[1])
    ]


def test_the_four_buttons_match_the_halo_app() -> None:
    """The name on the button and Halo's type belong together; a mix-up would send the wrong one."""
    assert {(name, kind) for _, name, kind, _ in FEEDBACK} == {
        ("Warning", "Warning"),
        ("Boundary", "FirstTime"),
        ("Emergency", "Escalation"),
        ("Whistle", "ReturnWhistle"),
    }


@pytest.mark.parametrize(("key", "kind"), [(key, kind) for key, _, kind, _ in FEEDBACK])
async def test_each_button_sends_its_own_type_to_its_own_pet(
    hass, aioclient_mock, key, kind
) -> None:
    """One press, one command, for the pet on the button."""
    url = f"{API}/pet/pet-1/run-instant-correction/"
    aioclient_mock.post(url, json={"result": "Success"})
    await _setup(hass, aioclient_mock)
    assert _posts(aioclient_mock) == []  # setting up never sends one
    await _press(hass, f"pet-1_{key}")
    assert [(u, body["CorrectionType"]) for u, body in _posts(aioclient_mock)] == [(url, kind)]


async def test_an_offline_collar_refuses_the_press(hass, aioclient_mock) -> None:
    """0.1.5: neither Wi-Fi nor cellular connected means an error and no command."""
    await _setup(hass, aioclient_mock, wifi="disconnected")
    with pytest.raises(HomeAssistantError, match="online"):
        await _press(hass, "pet-1_feedback_warning")
    assert _posts(aioclient_mock) == []


async def test_a_refused_feedback_tells_the_person(hass, aioclient_mock) -> None:
    """Halo saying no shows as an error in Home Assistant."""
    aioclient_mock.post(f"{API}/pet/pet-1/run-instant-correction/", json={"result": "Failed"})
    await _setup(hass, aioclient_mock)
    with pytest.raises(HomeAssistantError, match="Whistle"):
        await _press(hass, "pet-1_feedback_whistle")
