"""Find Collar: the collar's locate tone (Skynet fork, 2026-11-25). Feedback buttons (2026-12-01, Michael's request):
Warning, Boundary, Emergency and Whistle, the same as the Halo app's Send Feedback panel. What each does on the collar
(tone, vibration, static) is set per dog in the Halo app."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api.exceptions import HaloError
from .coordinator import HaloCoordinator
from .entity import HaloPetEntity, async_setup_pets

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: object,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a Find Collar button for each pet."""
    coordinator: HaloCoordinator = entry.runtime_data  # type: ignore[attr-defined]
    async_setup_pets(coordinator, async_add_entities, _buttons)


def _buttons(coordinator: HaloCoordinator, pet_id: str) -> list[HaloFindCollarButton]:
    return [HaloFindCollarButton(coordinator, pet_id)] + [HaloFeedbackButton(coordinator, pet_id, *f) for f in FEEDBACK]


class HaloFindCollarButton(HaloPetEntity, ButtonEntity):
    """Plays the locate tone on the pet's collar."""

    _attr_translation_key = "find_collar"

    def __init__(self, coordinator: HaloCoordinator, pet_id: str) -> None:
        """Initialize the button."""
        super().__init__(coordinator, pet_id)
        self._attr_unique_id = f"{pet_id}_find_collar"

    async def async_press(self) -> None:
        """Ask Halo to sound the collar."""
        pet = self.pet
        if pet is None or pet.collar is None:
            raise HomeAssistantError("This pet has no collar to find.")
        try:
            await self.coordinator.client.async_find_collar(pet.collar.id)
        except HaloError as err:
            raise HomeAssistantError(f"Halo did not sound the collar: {err}") from err


# (key, name in the Halo app, Halo's type, icon)
FEEDBACK = (
    ("feedback_warning", "Warning", "Warning", "mdi:alert-circle-outline"),
    ("feedback_boundary", "Boundary", "FirstTime", "mdi:fence"),
    ("feedback_emergency", "Emergency", "Escalation", "mdi:alert-octagon-outline"),
    ("feedback_whistle", "Whistle", "ReturnWhistle", "mdi:whistle"),
)


class HaloFeedbackButton(HaloPetEntity, ButtonEntity):
    """Sends one manual feedback to the pet's collar (Skynet fork)."""

    def __init__(self, coordinator: HaloCoordinator, pet_id: str, key: str, name: str, kind: str, icon: str) -> None:
        """Initialize the button."""
        super().__init__(coordinator, pet_id)
        self._attr_unique_id = f"{pet_id}_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._kind = kind

    async def async_press(self) -> None:
        """Ask Halo to send the feedback."""
        pet = self.pet
        if pet is None or pet.collar is None:
            raise HomeAssistantError("This pet has no collar.")
        # 0.1.5 (2026-12-06): like the unofficial client, refuse unless Halo reports the collar socket-connected
        # (Wi-Fi or cellular); a command sent to a sleeping collar expires in 4-7 s and never plays.
        if pet.telemetry is None or not pet.telemetry.online:
            raise HomeAssistantError(f"{self._attr_name} not sent: Halo does not show this collar online right now.")
        try:
            await self.coordinator.client.async_send_feedback(pet.id, self._kind)
        except HaloError as err:
            raise HomeAssistantError(f"Halo did not send {self._attr_name}: {err}") from err