"""Guard what the integration may ask Halo to do (Skynet fork).

Reads, the OAuth token request, and three commands: find the collar (tone only), fences on/off, beacons on/off.
Never a correction (static, vibration, a test on the collar): those act on the dog, and Halo can report success when
the collar did nothing. These tests fail the build if one ever appears.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
COMPONENT = ROOT / "custom_components" / "halo_collar"

FORBIDDEN = ("correction", "test-on-collar", "run-instant", "static", "vibrat", "shock")
ALLOWED_WRITES = {
    '"/collar/{collar_id}/find"',
    '"/pet/{pet_id}/instant-mode"',
    '"/beacon/set-is-assigned/{pet_id}"',
}


def _code(path: Path) -> str:
    """The file without comments and docstrings' prose would still count: only string literals and code are read."""
    return path.read_text(encoding="utf-8")


def test_no_correction_endpoint_is_named_anywhere_a_request_is_made() -> None:
    """No request path in the integration names a correction or a collar test."""
    offenders: list[str] = []
    for path in COMPONENT.rglob("*.py"):
        for literal in re.findall(r'f?"(/[^"]*)"', _code(path)):
            if any(word in literal.lower() for word in FORBIDDEN):
                offenders.append(f"{path.name}: {literal}")
    assert offenders == []


def test_only_the_token_request_is_a_post() -> None:
    """The one POST is the OAuth token request."""
    for path in COMPONENT.rglob("*.py"):
        text = _code(path)
        expected = 1 if path.name == "auth.py" else 0
        assert text.count('"POST"') == expected, path.name


def test_writes_are_only_the_three_commands() -> None:
    """Every PUT goes through `_send`, and `_send` is only called with the three command paths."""
    client = (COMPONENT / "api" / "client.py").read_text(encoding="utf-8")
    assert client.count('"PUT"') == 1  # inside _send
    sent = set(re.findall(r'self\._send\(\s*f?("[^"]*")', client))
    assert sent == ALLOWED_WRITES
    for path in COMPONENT.rglob("*.py"):
        if path.name != "client.py":
            for word in ('"PUT"', '"PATCH"', '"DELETE"'):
                assert word not in path.read_text(encoding="utf-8"), f"{path.name} names {word}"
