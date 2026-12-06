"""The Find collar button and the Fences / Beacons switches inside Home Assistant (Skynet fork)."""

from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.halo_collar.const import DOMAIN
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from tests.conftest import entry_data, entry_options
from tests.payloads import COLLARS, account_map

API = "https://api.halocollar.com"


def _mock(aioclient_mock) -> None:
    aioclient_mock.get(f"{API}/account/my/map", params={"RefreshTelemetry": "False", "MaxCorrectionsCount": "20"}, json=account_map())
    aioclient_mock.get(f"{API}/collar/my", json=COLLARS)
    aioclient_mock.get(f"{API}/system/server-date-time", json={}, headers={"Halo-ParallelCall-Version": "7"})


async def _setup(hass) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="user-1", title="owner@example.com", data=entry_data(), options=entry_options())
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _id(hass, domain: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id is not None
    return entity_id


def _puts(aioclient_mock) -> list[tuple[str, dict | None]]:
    return [(str(call[1]), call[2]) for call in aioclient_mock.mock_calls if call[0].lower() == "put"]


async def test_find_collar_button_sounds_the_pets_collar(hass, aioclient_mock) -> None:
    """Pressing the button PUTs /collar/<the pet's collar>/find, once."""
    _mock(aioclient_mock)
    aioclient_mock.put(f"{API}/collar/collar-1/find", status=204)
    await _setup(hass)
    await hass.services.async_call("button", "press", {"entity_id": _id(hass, "button", "pet-1_find_collar")}, blocking=True)
    assert [url for url, _ in _puts(aioclient_mock)] == [f"{API}/collar/collar-1/find"]


async def test_a_pet_without_a_collar_has_nothing_to_find(hass, aioclient_mock) -> None:
    """The collarless pet's button is unavailable, and nothing is sent."""
    _mock(aioclient_mock)
    await _setup(hass)
    assert hass.states.get(_id(hass, "button", "pet-2_find_collar")).state == "unavailable"
    assert _puts(aioclient_mock) == []


async def test_fences_switch_sends_the_mode_and_reads_the_collar(hass, aioclient_mock) -> None:
    """Turning fences off sends FencesOn false (beacons untouched); the switch shows what the collar reports."""
    _mock(aioclient_mock)
    aioclient_mock.put(f"{API}/pet/pet-1/instant-mode", json={})
    await _setup(hass)
    entity = _id(hass, "switch", "pet-1_fences_switch")
    assert hass.states.get(entity).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": entity}, blocking=True)
    assert _puts(aioclient_mock) == [(f"{API}/pet/pet-1/instant-mode", {"ModePatch": {"FencesOn": False, "BeaconsOn": None}})]


async def test_beacons_switch_sends_is_assigned(hass, aioclient_mock) -> None:
    """Turning beacons off sends IsAssigned false for the pet."""
    _mock(aioclient_mock)
    aioclient_mock.put(f"{API}/beacon/set-is-assigned/pet-1", status=204)
    await _setup(hass)
    await hass.services.async_call("switch", "turn_off", {"entity_id": _id(hass, "switch", "pet-1_beacons_switch")}, blocking=True)
    assert _puts(aioclient_mock) == [(f"{API}/beacon/set-is-assigned/pet-1", {"IsAssigned": False})]


async def test_a_refused_command_tells_the_person(hass, aioclient_mock) -> None:
    """Halo refusing the change surfaces as an error in Home Assistant, not a silent success."""
    _mock(aioclient_mock)
    aioclient_mock.put(f"{API}/pet/pet-1/instant-mode", status=500, json={"message": "nope"})
    await _setup(hass)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("switch", "turn_off", {"entity_id": _id(hass, "switch", "pet-1_fences_switch")}, blocking=True)
