"""Guard what the integration may ask Halo to do (Skynet fork).

Reads, the OAuth token request, and a fixed list of writes: find the collar, fences on/off, beacons on/off, registering
Home Assistant as a mobile device, and manual feedback (0.1.2, Michael's request). A new write path, or feedback sent from
anywhere but a button press, fails the build until this list is changed on purpose.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
COMPONENT = ROOT / "custom_components" / "halo_collar"

FORBIDDEN = ("correction", "test-on-collar", "run-instant", "static", "vibrat", "shock")
FEEDBACK_PATH = "/pet/{pet_id}/run-instant-correction/"
ALLOWED_WRITES = {
    '"/collar/{collar_id}/find"',
    '"/pet/{pet_id}/instant-mode"',
    '"/beacon/set-is-assigned/{pet_id}"',
    '"/account/mobile-data"',
    f'"{FEEDBACK_PATH}"',
}


def _code(path: Path) -> str:
    """The file without comments and docstrings' prose would still count: only string literals and code are read."""
    return path.read_text(encoding="utf-8")


def test_the_only_correction_path_is_manual_feedback() -> None:
    """One request path names a correction: the app's Send Feedback panel. No collar test."""
    named: list[str] = []
    for path in COMPONENT.rglob("*.py"):
        for literal in re.findall(r'f?"(/[^"]*)"', _code(path)):
            if any(word in literal.lower() for word in FORBIDDEN):
                named.append(f"{path.name}: {literal}")
    assert named == [f"client.py: {FEEDBACK_PATH}"]


def test_feedback_is_only_sent_by_a_button_press() -> None:
    """No coordinator, sensor, switch or setup code may send feedback by itself."""
    users = {p.name: _code(p).count("async_send_feedback(") for p in COMPONENT.rglob("*.py")}
    assert {name: n for name, n in users.items() if n} == {"client.py": 1, "button.py": 1}
    button = _code(COMPONENT / "button.py")
    press = button.index("async def async_press", button.index("class HaloFeedbackButton"))
    assert button.index("async_send_feedback(") > press


def test_posts_are_the_token_the_mobile_and_the_feedback() -> None:
    """POST: once for the OAuth token, twice in the client (mobile registration, feedback)."""
    expected = {"auth.py": 1, "client.py": 2}
    for path in COMPONENT.rglob("*.py"):
        assert _code(path).count('"POST"') == expected.get(path.name, 0), path.name


def test_writes_are_only_the_listed_commands() -> None:
    """Every write goes through `_send`, and `_send` is only called with the listed paths."""
    client = _code(COMPONENT / "api" / "client.py")
    assert client.count('"PUT"') == 1  # the default method of _send
    sent = set(re.findall(r'self\._send\(\s*f?("[^"]*")', client))
    assert sent == ALLOWED_WRITES
    for path in COMPONENT.rglob("*.py"):
        if path.name != "client.py":
            for word in ('"PUT"', '"PATCH"', '"DELETE"'):
                assert word not in _code(path), f"{path.name} names {word}"
