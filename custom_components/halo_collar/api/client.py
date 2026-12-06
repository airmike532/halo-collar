"""Async Halo API client: reads, plus commands (Skynet fork): find collar, fences, beacons, and manual feedback
(Warning, Boundary, Emergency, Whistle - added 2026-12-01 at Michael's request)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import aiohttp

from .auth import refresh_login
from .const import (
    ANDROID_APP_VERSION,
    ANDROID_CLIENT_ID,
    API_BASE_URL,
    UNKNOWN_PARALLEL_CALL_VERSION,
)
from .exceptions import HaloApiError, HaloAuthError, HaloConnectionError, HaloError
from .models import (
    AccountSnapshot,
    TokenSet,
    UserProfile,
    parse_account_snapshot,
    parse_user_profile,
)

OnTokensUpdated = Callable[[TokenSet], Awaitable[None]]
_LOGGER = logging.getLogger(__name__)
_ERROR_KEYS = (
    "error",
    "error_description",
    "errorCode",
    "ErrorCode",
    "message",
    "Message",
    "title",
    "detail",
    "code",
)


class HaloClient:
    """GET-only Halo client that refreshes its own access token."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        tokens: TokenSet,
        *,
        app_instance_id: str,
        timezone_name: str,
        on_tokens_updated: OnTokensUpdated | None = None,
    ) -> None:
        self._session = session
        self._tokens = tokens
        self._app_instance_id = app_instance_id
        self._timezone_name = timezone_name or "UTC"
        self._on_tokens_updated = on_tokens_updated
        self._parallel_call_version = UNKNOWN_PARALLEL_CALL_VERSION
        self._amplitude_session_id = str(int(datetime.now(UTC).timestamp() * 1000))
        self._lock = asyncio.Lock()
        self._command_numbers: dict[str, int] = {}
        self._mobile_id: int | None = None
        self.last_raw: dict[str, Any] = {}
        self.feedback_log: list[dict[str, Any]] = []   # what the feedback buttons sent and Halo's answers (no secrets)

    async def async_user_profile(self) -> UserProfile:
        """Fetch the signed-in account profile."""
        return parse_user_profile(await self._get_json("/user-profile"))

    async def async_account_snapshot(self, *, refresh_telemetry: bool = False) -> AccountSnapshot:
        """Fetch the map and the collar list."""
        account_map, collars = await asyncio.gather(
            self._get_json(
                "/account/my/map",
                params={
                    "RefreshTelemetry": str(refresh_telemetry),
                    "MaxCorrectionsCount": "20",
                },
            ),
            self._get_json("/collar/my"),
        )
        # Skynet fork 0.1.5 (2026-12-06): keep the last raw answers for diagnostics only (redacted there), to see
        # Halo's correction history and any command-number fields next to what the buttons sent.
        self.last_raw = {"map": account_map, "collars": collars}
        return parse_account_snapshot(account_map, collars)

    # ---- Skynet fork (2026-11-25): three commands, never a correction ----
    # Request shapes from the unofficial client sevenlayercookie/halo-collar-api (client.py, API.md). Corrections
    # (run-instant-correction) and collar tests (correction-rule/test-on-collar) are deliberately absent: they act on
    # the dog, and Halo can report success when the collar did nothing.

    async def async_find_collar(self, collar_id: str) -> None:
        """Make the collar play its locate tone (audible only). Halo answers 204."""
        await self._send(f"/collar/{collar_id}/find", None)

    async def async_set_fences(self, pet_id: str, enabled: bool) -> Any:
        """Ask Halo to turn the pet's fences on or off; the collar confirms on a later poll."""
        return await self._send(
            f"/pet/{pet_id}/instant-mode",
            {"ModePatch": {"FencesOn": bool(enabled), "BeaconsOn": None}},
        )

    async def async_set_beacons(self, pet_id: str, enabled: bool) -> Any:
        """Ask Halo to assign (on) or unassign (off) the account's beacons for the pet."""
        return await self._send(f"/beacon/set-is-assigned/{pet_id}", {"IsAssigned": bool(enabled)})

    # ---- Skynet fork (2026-12-01): manual feedback, like the Halo app's "Send Feedback" panel ----
    # Michael asked for it with the collars off the dogs for testing. Request shape from the unofficial client
    # sevenlayercookie/halo-collar-api (run-instant-correction). App button -> Halo type (Michael: Oakley's warning is a
    # tone, boundary tone + vibration, emergency static): Warning -> Warning, Boundary -> FirstTime, Emergency ->
    # Escalation, Whistle -> ReturnWhistle. What the collar does for each comes from the dog's settings in the Halo app.
    # Halo numbers every command per pet; a stale number answers "oldcommandnumber" with the current one, so this
    # learns it and tries once more. Success means Halo's cloud took it, not that the collar acted.
    FEEDBACK_SECONDS = {"Warning": 4, "FirstTime": 4, "Escalation": 4, "ReturnWhistle": 7, "GoodBehavior": 7, "HeadingHome": 7}

    async def _async_mobile_id(self) -> int:
        """Register this Home Assistant with Halo as a mobile device, the way the apps do once after login, and use the
        id Halo gives back on every feedback (2026-12-01: without it the fallback id 2 was used and the collar did
        nothing). Halo keys it on the app instance id, so registering again after a restart returns the same device."""
        if self._mobile_id is not None:
            return self._mobile_id
        body = {
            "InternalMobileId": self._app_instance_id,
            "Model": "Home Assistant",
            "Manufacturer": "Skynet",
            "VersionString": "2026.11",
            "Platform": "Android",
            "Idiom": "Phone",
        }
        result = await self._send("/account/mobile-data", body, method="POST")
        mobile_id = result.get("mobileId") if isinstance(result, dict) else None
        _LOGGER.warning("Halo mobile registration -> mobileId %s", mobile_id)
        if not isinstance(mobile_id, int) or isinstance(mobile_id, bool):
            raise HaloApiError("Halo did not return a usable mobile id.")
        self._mobile_id = mobile_id
        return mobile_id
    @staticmethod
    def _collar_report(collars: Any, pet_id: str) -> Any:
        """The collar's last report marker (telemetry.manifest sequenceCode/timestamp) for one pet, or None."""
        for collar in collars if isinstance(collars, list) else []:
            info = collar.get("petInfo") if isinstance(collar, dict) else None
            if isinstance(info, dict) and str(info.get("id")) == pet_id:
                telemetry = collar.get("telemetry") if isinstance(collar.get("telemetry"), dict) else {}
                manifest = telemetry.get("manifest") if isinstance(telemetry.get("manifest"), dict) else {}
                return (manifest.get("sequenceCode"), manifest.get("timestamp"))
        return None

    async def _async_wake_collar(self, pet_id: str) -> bool:
        """0.1.5 (2026-12-06): wake the collar first, the way the Halo app does when it opens (map with
        RefreshTelemetry=True; Halo then stamps lastCollarWakeUpRequestDate). The 4-7 s feedback commands from 0.1.2-0.1.4
        were taken by Halo but never played, and HA never woke the collar (refresh_telemetry is off). Waits up to
        ~12 s for a newer collar report; sends either way and records whether the collar answered."""
        before = self._collar_report(await self._get_json("/collar/my"), pet_id)
        await self._get_json("/account/my/map", params={"RefreshTelemetry": "True", "MaxCorrectionsCount": "1"})
        for _ in range(6):
            await asyncio.sleep(2)
            now = self._collar_report(await self._get_json("/collar/my"), pet_id)
            if now is not None and now != before:
                _LOGGER.warning("Halo wake-up: collar for pet ...%s reported again (%s -> %s)", pet_id[-4:], before, now)
                return True
        _LOGGER.warning("Halo wake-up: no new report from the collar for pet ...%s within 12 s (%s)", pet_id[-4:], before)
        return False

    async def async_send_feedback(self, pet_id: str, kind: str) -> Any:
        """Send one manual feedback to the pet's collar."""
        if kind not in self.FEEDBACK_SECONDS:
            raise HaloApiError(f"Unknown feedback type {kind}.")
        if not re.fullmatch(r"[A-Za-z0-9-]+", pet_id):
            raise HaloApiError("Unexpected pet id.")
        mobile_id = await self._async_mobile_id()
        woke = await self._async_wake_collar(pet_id)
        server = await self._get_json("/system/server-date-time")   # also learns the parallel-call version
        # 2026-12-01: commands were taken but never played; the deadline came from Halo's clock read as UTC. Use this
        # machine's clock (NTP) and log what Halo's clock said, to compare.
        now = datetime.now(UTC)
        _LOGGER.warning("Halo clock check: server said %s, Home Assistant UTC %s", str(server)[:80], now.isoformat(timespec="seconds"))
        number = self._command_numbers.get(pet_id, 0) + 1
        for attempt in range(2):
            expires = (now + timedelta(seconds=self.FEEDBACK_SECONDS[kind])).astimezone(UTC)
            body = {
                "MobileId": mobile_id,
                "CommandNumber": number,
                "ExpirationDate": expires.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "CorrectionType": kind,
            }
            result = await self._send(f"/pet/{pet_id}/run-instant-correction/", body, method="POST")
            answer = str(result.get("result", "")).casefold() if isinstance(result, dict) else ""
            # 2026-12-01: kept as a warning so it can be read from Home Assistant's log (Oakley's first whistle was taken but never played)
            _LOGGER.warning("Halo feedback %s to pet ...%s: mobile %s, command %s -> %s", kind, pet_id[-4:], mobile_id, number,
                            {k: v for k, v in result.items() if k in ("result", "currentCommandNumber", "message", "errorCode")} if isinstance(result, dict) else result)
            self.feedback_log = (self.feedback_log + [{
                "at": datetime.now(UTC).isoformat(timespec="seconds"), "pet": pet_id[-4:], "type": kind,
                "mobile_id": mobile_id, "command_number": number, "expires": body["ExpirationDate"], "collar_woke": woke,
                "answer": {k: v for k, v in result.items() if k != "token"} if isinstance(result, dict) else str(result)[:200],
            }])[-20:]
            if answer == "success":
                self._command_numbers[pet_id] = number
                return result
            if answer == "oldcommandnumber" and attempt == 0 and isinstance(result, dict):
                current = result.get("currentCommandNumber")
                try:
                    number = int(current) + 1
                except (TypeError, ValueError):
                    number += 1
                self._command_numbers[pet_id] = number - 1
                continue
            raise HaloApiError(f"Halo did not take the feedback ({answer or 'no answer'}).")
        raise HaloApiError("Halo did not take the feedback.")
    async def _send(self, path: str, body: dict[str, Any] | None, *, allow_reauth: bool = True, method: str = "PUT") -> Any:
        """One write to Halo (PUT). Never retried, except once after a refreshed login (401)."""
        # Halo rejects a write that carries no parallel-call version (HTTP 400, errorCode 3001): learn it first
        if self._parallel_call_version == UNKNOWN_PARALLEL_CALL_VERSION:
            await self._get_json("/system/server-date-time")
        headers = await self._headers()
        try:
            async with self._session.request(
                method,
                f"{API_BASE_URL}{path}",
                json=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=20, connect=10),
            ) as response:
                self._remember_parallel_version(response)
                status = response.status
                if status < 400:
                    if status == 204:
                        return None
                    try:
                        return await response.json(content_type=None)
                    except (json.JSONDecodeError, aiohttp.ContentTypeError, ValueError, TypeError):
                        return None
                detail = await _error_detail(response)
        except HaloError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HaloConnectionError("Could not reach the Halo API.") from err
        if status == 401 and allow_reauth:
            await self._ensure_token(force=True)
            return await self._send(path, body, allow_reauth=False, method=method)
        _LOGGER.error("Halo write %s failed with HTTP %s (%s)", path, status, detail or "no body")
        raise HaloApiError(f"Halo returned HTTP {status} for {path}. {detail}".rstrip(), status_code=status, path=path)

    async def _get_json(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
    ) -> Any:
        return await self._request(path, params=params, allow_reauth=True)

    async def _request(
        self,
        path: str,
        *,
        params: dict[str, str] | None,
        allow_reauth: bool,
    ) -> Any:
        headers = await self._headers()
        status = 0
        reauth = False
        detail = ""
        user_agent = headers.get("User-Agent", "(session default)")
        try:
            async with self._session.request(
                "GET",
                f"{API_BASE_URL}{path}",
                params=params,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=20, connect=10),
            ) as response:
                self._remember_parallel_version(response)
                status = response.status
                user_agent = _sent_user_agent(response) or user_agent
                if status < 400:
                    try:
                        return await response.json(content_type=None)
                    except (
                        json.JSONDecodeError,
                        aiohttp.ContentTypeError,
                        ValueError,
                        TypeError,
                    ) as err:
                        raise HaloApiError(
                            f"Halo returned a response that was not JSON for {path}.",
                            status_code=status,
                            path=path,
                        ) from err
                detail = await _error_detail(response)
                reauth = status == 401 and allow_reauth
        except HaloError:
            raise
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HaloConnectionError("Could not reach the Halo API.") from err

        if reauth:
            _LOGGER.debug(
                "Halo GET %s returned HTTP 401 (%s); refreshing the login once",
                path,
                detail or "no body",
            )
            await self._ensure_token(force=True)
            return await self._request(path, params=params, allow_reauth=False)
        if status == 401:
            _LOGGER.error("Halo rejected the login on GET %s (%s)", path, detail or "no body")
            raise HaloAuthError("Halo rejected the login.")
        _LOGGER.error(
            "Halo GET %s failed with HTTP %s (%s). user-agent=%s "
            "halo-client=%s parallel-version=%s",
            path,
            status,
            detail or "no body",
            user_agent,
            headers.get("Halo-Client"),
            headers.get("Halo-ParallelCall-Version"),
        )
        raise HaloApiError(
            f"Halo returned HTTP {status} for {path}. {detail}".rstrip(),
            status_code=status,
            path=path,
        )

    async def _headers(self) -> dict[str, str]:
        await self._ensure_token(force=False)
        return {
            "Accept": "application/json",
            "Authorization": f"{self._tokens.token_type} {self._tokens.access_token}",
            "Halo-Client": urlencode(
                {
                    "clientId": ANDROID_CLIENT_ID,
                    "version": ANDROID_APP_VERSION,
                    "appInstanceId": self._app_instance_id,
                    "timezone": self._timezone_name,
                }
            ),
            "Halo-ParallelCall-Version": self._parallel_call_version,
            "Halo-Amplitude-SessionId": self._amplitude_session_id,
        }

    async def _ensure_token(self, *, force: bool) -> None:
        async with self._lock:
            if not force and not self._tokens.is_expired:
                return
            self._tokens = await refresh_login(self._session, self._tokens.refresh_token)
            if self._on_tokens_updated is not None:
                await self._on_tokens_updated(self._tokens)

    def _remember_parallel_version(self, response: aiohttp.ClientResponse) -> None:
        version = response.headers.get("Halo-ParallelCall-Version")
        if version:
            self._parallel_call_version = version



def _server_time(payload: Any) -> datetime:
    """Halo's clock from /system/server-date-time (Skynet fork); this machine's clock if it can't be read."""
    value = payload
    if isinstance(payload, dict):
        for key in ("serverDateTime", "serverTime", "dateTime", "utcDateTime", "date", "value"):
            if payload.get(key):
                value = payload[key]
                break
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)

def _sent_user_agent(response: aiohttp.ClientResponse) -> str | None:
    request_info = getattr(response, "request_info", None)
    if request_info is None:
        return None
    user_agent = request_info.headers.get("User-Agent")
    return str(user_agent) if user_agent else None


async def _error_detail(response: aiohttp.ClientResponse) -> str:
    """Describe an error body without tokens, passwords, or coordinates."""
    content_type = response.headers.get("Content-Type", "missing").split(";", 1)[0]
    try:
        payload = await response.json(content_type=None)
    except (json.JSONDecodeError, aiohttp.ContentTypeError, ValueError, TypeError):
        return f"content-type={content_type}"
    if not isinstance(payload, dict):
        return f"content-type={content_type} body={type(payload).__name__}"
    parts = [
        f"content-type={content_type}",
        "fields=" + (",".join(sorted(str(key) for key in payload)) or "none"),
    ]
    for key in _ERROR_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(f"{key}={_redact(value)}")
        elif isinstance(value, int) and not isinstance(value, bool):
            parts.append(f"{key}={value}")
    validation = payload.get("ValidationErrors")
    if validation is None:
        validation = payload.get("validationErrors")
    if isinstance(validation, dict):
        parts.append("validation=" + ",".join(str(key) for key in validation))
    return " ".join(parts)


def _redact(value: str) -> str:
    value = re.sub(r"\S+://\S+", "<redacted-url>", value)
    value = re.sub(r"\b[A-Za-z0-9_-]{16,}\b", "<redacted-value>", value)
    return " ".join(value.split())[:240]
