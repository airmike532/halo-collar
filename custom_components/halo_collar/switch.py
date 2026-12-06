"""Fences and Beacons switches (Skynet fork, 2026-11-25).

A switch shows what the collar last reported (its telemetry), falling back to what Halo was asked for. A change is
sent to Halo, which passes it to the collar; the collar confirms it on a later poll, so the switch reads `requested`
and `confirmed` in its attributes until the two agree. Turning fences off ends containment: say so in a dashboard's
confirmation.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api.client import HaloClient
from .api.exceptions import HaloError
from .api.models import Pet
from .coordinator import HaloCoordinator
from .entity import HaloPetEntity, async_setup_pets

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class HaloSwitchDescription(SwitchEntityDescription):
    """A switch mapped onto a pet's mode and the command that changes it."""

    reported_fn: Callable[[Pet], bool | None]
    requested_fn: Callable[[Pet], bool | None]
    send_fn: Callable[[HaloClient, str, bool], Awaitable[Any]]


SWITCHES: tuple[HaloSwitchDescription, ...] = (
    HaloSwitchDescription(
        key="fences_switch",
        translation_key="fences_switch",
        reported_fn=lambda pet: pet.telemetry.fences_on if pet.telemetry is not None else None,
        requested_fn=lambda pet: pet.fences_on,
        send_fn=lambda client, pet_id, on: client.async_set_fences(pet_id, on),
    ),
    HaloSwitchDescription(
        key="beacons_switch",
        translation_key="beacons_switch",
        reported_fn=lambda pet: pet.telemetry.beacons_on if pet.telemetry is not None else None,
        requested_fn=lambda pet: pet.beacons_on,
        send_fn=lambda client, pet_id, on: client.async_set_beacons(pet_id, on),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: object,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the switches for each pet."""
    coordinator: HaloCoordinator = entry.runtime_data  # type: ignore[attr-defined]
    async_setup_pets(coordinator, async_add_entities, _switches)


def _switches(coordinator: HaloCoordinator, pet_id: str) -> list[HaloModeSwitch]:
    return [HaloModeSwitch(coordinator, pet_id, description) for description in SWITCHES]


class HaloModeSwitch(HaloPetEntity, SwitchEntity):
    """Fences or beacons on a pet's collar."""

    entity_description: HaloSwitchDescription

    def __init__(
        self,
        coordinator: HaloCoordinator,
        pet_id: str,
        description: HaloSwitchDescription,
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, pet_id)
        self.entity_description = description
        self._attr_unique_id = f"{pet_id}_{description.key}"

    @property
    def is_on(self) -> bool | None:
        """What the collar reported, else what Halo was asked for."""
        pet = self.pet
        if pet is None:
            return None
        reported = self.entity_description.reported_fn(pet)
        return reported if reported is not None else self.entity_description.requested_fn(pet)

    @property
    def extra_state_attributes(self) -> dict[str, bool | None]:
        """What was asked for and what the collar confirmed."""
        pet = self.pet
        if pet is None:
            return {}
        requested = self.entity_description.requested_fn(pet)
        reported = self.entity_description.reported_fn(pet)
        return {
            "requested": requested,
            "confirmed": reported,
            "pending": requested is not None and reported is not None and requested != reported,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on."""
        await self._send(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
        await self._send(False)

    async def _send(self, on: bool) -> None:
        if self.pet is None:
            raise HomeAssistantError("This pet is no longer on the Halo account.")
        try:
            await self.entity_description.send_fn(self.coordinator.client, self._pet_id, on)
        except HaloError as err:
            raise HomeAssistantError(f"Halo did not take the change: {err}") from err
        await self.coordinator.async_request_refresh()
