"""Declarative 2.4G HID battery profiles loaded from an external directory.

The core does not know any vendor protocol.  A profile describes which HID
collection to open, how to query it, and which byte/mask/scale turns a report
into a percentage.  Every file/rule is parsed independently: one malformed
profile must not break the other rules or the core provider.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from ..models import DeviceKind

PROFILE_SCHEMA_FIELDS = (
    "vid",
    "pid",
    "usagePage",
    "usage",
    "reportId",
    "reportType",
    "offset",
    "mask",
    "scale",
)


class ProfileError(ValueError):
    """One malformed profile/rule; callers isolate it and continue."""


def _integer(value: object, name: str, low: int, high: int) -> int:
    if isinstance(value, bool):
        raise ProfileError(f"{name} must be an integer, not a boolean")
    if isinstance(value, str):
        try:
            number = int(value.strip(), 0)
        except ValueError as exc:
            raise ProfileError(f"{name} is not an integer: {value!r}") from exc
    elif isinstance(value, int):
        number = value
    else:
        raise ProfileError(f"{name} must be an integer or hex string")
    if number < low or number > high:
        raise ProfileError(f"{name}={number} is outside {low}..{high}")
    return number


def _number(value: object, name: str, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProfileError(f"{name} must be a number")
    number = float(value)
    if number < minimum:
        raise ProfileError(f"{name} must be >= {minimum}")
    return number


def _hex_bytes(value: object, name: str) -> bytes:
    if isinstance(value, list):
        if not all(isinstance(item, int) and not isinstance(item, bool) for item in value):
            raise ProfileError(f"{name} list must contain byte integers")
        if any(item < 0 or item > 255 for item in value):
            raise ProfileError(f"{name} bytes must be in 0..255")
        return bytes(value)
    if not isinstance(value, str):
        raise ProfileError(f"{name} must be a hex string or byte list")
    cleaned = value.replace(" ", "").replace(":", "").replace("-", "")
    try:
        return bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ProfileError(f"{name} is not valid hex: {value!r}") from exc


def _kind(value: object) -> DeviceKind:
    try:
        return DeviceKind(str(value or DeviceKind.OTHER.value).casefold())
    except ValueError as exc:
        raise ProfileError(f"unknown device kind {value!r}") from exc


def _transport(value: object) -> str:
    """Optional explicit transport metadata; battery rules stay unchanged."""
    text = str(value or "").strip().casefold()
    if not text:
        return ""
    if text in {"2.4g", "2.4ghz", "2.4_g", "dongle24g", "dongle_24g", "wireless"}:
        return "2.4g"
    if text in {"usb", "wired", "usb_wired"}:
        return "wired"
    if text in {"bluetooth", "bluetooth_hid", "bt"}:
        return "bluetooth"
    raise ProfileError("transport must be '2.4g', 'wired' or 'bluetooth'")


@dataclass(frozen=True)
class ReportQuery:
    usage_page: int
    usage: int
    report_type: str
    report_id: int
    data: bytes


@dataclass(frozen=True)
class BatteryProfile:
    id: str
    name: str
    kind: DeviceKind
    vid: int
    pid: int
    usage_page: int
    usage: int
    report_id: int
    report_type: str
    offset: int
    mask: int
    scale: float
    minimum: int
    maximum: int
    signature: bytes
    query: ReportQuery | None
    report_length: int
    source: str
    transport: str = ""

    def matches(self, vid: int, pid: int, entries: tuple[dict, ...]) -> bool:
        if self.vid != vid or self.pid != pid:
            return False
        return any(
            entry.get("usage_page") == self.usage_page
            and entry.get("usage") == self.usage
            for entry in entries
        )

    def matches_interface(
        self,
        entry: dict,
        fallback_vid: int | None = None,
        fallback_pid: int | None = None,
    ) -> bool:
        """Match one child HID interface, not the aggregated parent node.

        A composite receiver can expose collections with different VID/PID
        values, so the profile's identity and target Usage must both exist on
        the *same* child interface.  Entries lacking IDs fall back to the
        parent group's VID/PID.
        """
        if (
            entry.get("usage_page") != self.usage_page
            or entry.get("usage") != self.usage
        ):
            return False
        try:
            entry_vid = int(
                entry.get("vendor_id", entry.get("vid", fallback_vid))
            )
            entry_pid = int(
                entry.get("product_id", entry.get("pid", fallback_pid))
            )
        except (TypeError, ValueError):
            return False
        return self.vid == entry_vid and self.pid == entry_pid


def parse_profile(data: object, *, fallback_id: str, source: str = "") -> BatteryProfile:
    if not isinstance(data, dict):
        raise ProfileError("a profile must be a JSON object")
    missing = [name for name in PROFILE_SCHEMA_FIELDS if name not in data]
    if missing:
        raise ProfileError("missing required field(s): " + ", ".join(missing))

    profile_id = str(data.get("id") or fallback_id).strip()
    if not profile_id:
        raise ProfileError("profile id is empty")
    name = str(data.get("name") or profile_id).strip()
    kind = _kind(data.get("kind"))
    report_type = str(data.get("reportType", "")).strip().casefold()
    if report_type not in {"input", "feature"}:
        raise ProfileError("reportType must be 'input' or 'feature'")

    minimum = _integer(data.get("min", 0), "min", 0, 100)
    maximum = _integer(data.get("max", 100), "max", 0, 100)
    if minimum > maximum:
        raise ProfileError("min must be <= max")

    signature = _hex_bytes(data.get("signature", ""), "signature")
    report_length = _integer(data.get("reportLength", 64), "reportLength", 1, 4096)
    scale = _number(data["scale"], "scale")
    if scale <= 0:
        raise ProfileError("scale must be > 0")

    query: ReportQuery | None = None
    raw_query = data.get("query")
    if raw_query is not None:
        if not isinstance(raw_query, dict):
            raise ProfileError("query must be an object")
        query_type = str(raw_query.get("reportType", "feature")).strip().casefold()
        if query_type not in {"feature", "output"}:
            raise ProfileError("query.reportType must be 'feature' or 'output'")
        query_data = _hex_bytes(raw_query.get("data", ""), "query.data")
        if not query_data:
            raise ProfileError("query.data must not be empty")
        query = ReportQuery(
            usage_page=_integer(
                raw_query.get("usagePage", data["usagePage"]),
                "query.usagePage",
                0,
                0xFFFF,
            ),
            usage=_integer(raw_query.get("usage", data["usage"]), "query.usage", 0, 0xFFFF),
            report_type=query_type,
            report_id=_integer(raw_query.get("reportId", 0), "query.reportId", 0, 255),
            data=query_data,
        )

    return BatteryProfile(
        id=profile_id,
        name=name,
        kind=kind,
        vid=_integer(data["vid"], "vid", 0, 0xFFFF),
        pid=_integer(data["pid"], "pid", 0, 0xFFFF),
        usage_page=_integer(data["usagePage"], "usagePage", 0, 0xFFFF),
        usage=_integer(data["usage"], "usage", 0, 0xFFFF),
        report_id=_integer(data["reportId"], "reportId", 0, 255),
        report_type=report_type,
        offset=_integer(data["offset"], "offset", 0, 4095),
        mask=_integer(data["mask"], "mask", 1, 255),
        scale=scale,
        minimum=minimum,
        maximum=maximum,
        signature=signature,
        query=query,
        report_length=report_length,
        source=source,
        transport=_transport(data.get("transport")),
    )


def default_profiles_dir() -> Path:
    """Program-adjacent profiles/ (override with BATTERY_HUB_PROFILES)."""
    override = os.environ.get("BATTERY_HUB_PROFILES")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "profiles"
    return Path(__file__).resolve().parents[2] / "profiles"


class ProfileStore:
    """Load JSON profiles and keep per-file/per-rule failures isolated."""

    def __init__(self, directory: Path, logger: logging.Logger | None = None) -> None:
        self.directory = Path(directory)
        self.logger = logger or logging.getLogger("BatteryTrayHub.battery.profiles")
        self.profiles: tuple[BatteryProfile, ...] = ()
        self.errors: dict[str, str] = {}

    def load(self) -> tuple[BatteryProfile, ...]:
        profiles: list[BatteryProfile] = []
        errors: dict[str, str] = {}
        if self.directory.is_dir():
            for path in sorted(self.directory.glob("*.json")):
                label = path.name
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    errors[label] = str(exc)
                    self.logger.warning("battery[profiles] ignoring %s: %s", label, exc)
                    continue
                entries = data if isinstance(data, list) else [data]
                for index, entry in enumerate(entries):
                    rule_label = label if len(entries) == 1 else f"{label}#{index}"
                    try:
                        profile = parse_profile(
                            entry,
                            fallback_id=f"{path.stem}-{index}" if len(entries) > 1 else path.stem,
                            source=str(path),
                        )
                    except Exception as exc:
                        errors[rule_label] = str(exc)
                        self.logger.warning(
                            "battery[profiles] ignoring %s: %s", rule_label, exc
                        )
                        continue
                    if any(existing.id == profile.id for existing in profiles):
                        message = f"duplicate profile id {profile.id!r}"
                        errors[rule_label] = message
                        self.logger.warning(
                            "battery[profiles] ignoring %s: %s", rule_label, message
                        )
                        continue
                    profiles.append(profile)
        self.profiles = tuple(sorted(profiles, key=lambda item: item.id))
        self.errors = errors
        if self.profiles:
            self.logger.info(
                "battery[profiles] loaded %d profile(s) from %s",
                len(self.profiles),
                self.directory,
            )
        return self.profiles

    def find(
        self,
        vid: int,
        pid: int,
        entries: tuple[dict, ...],
        *,
        role: DeviceKind | None = None,
    ) -> BatteryProfile | None:
        profile, _ = self.find_interface(vid, pid, entries, role=role)
        return profile

    def find_interface(
        self,
        vid: int,
        pid: int,
        entries: tuple[dict, ...],
        *,
        role: DeviceKind | None = None,
    ) -> tuple[BatteryProfile | None, dict | None]:
        """Return the profile and the child interface that owns its Usage."""
        for profile in self.profiles:
            # A composite 2.4G receiver can expose mouse, keyboard and vendor
            # collections at once.  Its role sub-groups are discovered without
            # looking at profiles; here a role-specific profile may only attach
            # to the matching role so one physical receiver yields one reading
            # per role instead of duplicating the same protocol on every card.
            if (
                role not in (None, DeviceKind.OTHER)
                and profile.kind
                not in (role, DeviceKind.OTHER)
            ):
                continue
            for entry in entries:
                if profile.matches_interface(entry, vid, pid):
                    return profile, entry
        return None, None
