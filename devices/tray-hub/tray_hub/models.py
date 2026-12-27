"""The small, provider-independent data model used by the whole hub."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

LOW_BATTERY_LEVEL = 15
CRITICAL_BATTERY_LEVEL = 10
DEFAULT_OFFLINE_AFTER_SECONDS = 10 * 60
DEFAULT_OFFLINE_HISTORY_SECONDS = 24 * 60 * 60


class DeviceKind(str, Enum):
    """Device families the hub knows how to draw and label."""

    MOUSE = "mouse"
    KEYBOARD = "keyboard"
    HEADSET = "headset"
    GAMEPAD = "gamepad"
    OTHER = "other"

    @property
    def label(self) -> str:
        return {
            DeviceKind.MOUSE: "鼠标",
            DeviceKind.KEYBOARD: "键盘",
            DeviceKind.HEADSET: "耳机",
            DeviceKind.GAMEPAD: "手柄",
            DeviceKind.OTHER: "设备",
        }[self]

    @property
    def badge(self) -> str:
        return {
            DeviceKind.MOUSE: "M",
            DeviceKind.KEYBOARD: "K",
            DeviceKind.HEADSET: "H",
            DeviceKind.GAMEPAD: "G",
            DeviceKind.OTHER: "?",
        }[self]

    @property
    def order(self) -> int:
        return {
            DeviceKind.MOUSE: 0,
            DeviceKind.KEYBOARD: 1,
            DeviceKind.HEADSET: 2,
            DeviceKind.GAMEPAD: 3,
            DeviceKind.OTHER: 4,
        }[self]


class DeviceStatus(str, Enum):
    ONLINE = "online"
    SLEEPING = "sleeping"
    OFFLINE = "offline"


@dataclass(frozen=True)
class Device:
    """One device as shown by the tray.

    ``percent``/``charging``/``updated_at`` describe the last successful
    battery reading.  ``last_seen`` is the last time that successful reading
    happened; it deliberately does not advance while a receiver is present but
    its paired device is asleep, otherwise a ghost entry would never expire.
    """

    id: str
    name: str
    kind: DeviceKind
    percent: int | None
    charging: bool | None
    transport: str
    updated_at: float | None
    status: DeviceStatus = DeviceStatus.OFFLINE
    last_seen: float | None = None
    note: str = ""
    status_reason: str = ""
    logical_key: str = ""
    session_key: str = ""
    offline_since: float | None = None
    recognized: bool = True


@dataclass(frozen=True)
class DeviceObservation:
    """What a provider returns after one poll of one device.

    ``present`` means the device/receiver is physically reachable (for a 2.4G
    receiver this stays true while the paired mouse/keyboard sleeps).  A fresh
    battery reading has ``percent`` set; a sleeping device has ``present=True``
    and ``percent=None``.  An unplugged receiver has ``present=False``.
    ``online_only`` marks a device that is confirmed connected but has no
    usable battery channel (e.g. HFP unavailable or HID access denied): the hub
    shows it online with an unknown percentage and must not reuse a stale one.
    """

    id: str
    name: str
    kind: DeviceKind
    percent: int | None
    charging: bool | None
    transport: str
    present: bool
    note: str = ""
    online_only: bool = False
    status_reason: str = ""
    logical_key: str = ""
    session_key: str = ""
    recognized: bool | None = None


def clean_percent(value: object) -> int | None:
    """Return a valid 0..100 integer percentage, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = int(value)
    if number < 0 or number > 100:
        return None
    return number


def apply_observation(
    previous: Device | None,
    observation: DeviceObservation,
    now: float,
    offline_after_seconds: float = DEFAULT_OFFLINE_AFTER_SECONDS,
) -> Device:
    """Apply one provider observation and derive online/sleeping/offline."""
    percent = clean_percent(observation.percent)
    common = {
        "id": observation.id,
        "name": observation.name or (previous.name if previous else observation.kind.label),
        "kind": observation.kind,
        "transport": observation.transport or (previous.transport if previous else ""),
        "logical_key": (
            observation.logical_key
            or (previous.logical_key if previous else "")
            or observation.id
        ),
        "session_key": (
            observation.session_key
            or (previous.session_key if previous else "")
        ),
        "recognized": (
            observation.recognized
            if observation.recognized is not None
            else (previous.recognized if previous else True)
        ),
    }

    if percent is not None:
        return Device(
            **common,
            percent=percent,
            charging=observation.charging,
            updated_at=now,
            status=DeviceStatus.ONLINE,
            last_seen=now,
            note=observation.note,
            status_reason=(
                observation.status_reason
                or (previous.status_reason if previous else "")
            ),
        )

    if observation.present and observation.online_only:
        return Device(
            **common,
            percent=None,
            charging=(
                observation.charging
                if observation.charging is not None
                else (previous.charging if previous else None)
            ),
            updated_at=previous.updated_at if previous else None,
            status=DeviceStatus.ONLINE,
            last_seen=previous.last_seen if previous else None,
            note=observation.note,
            status_reason=observation.status_reason,
        )

    if observation.present:
        charging = (
            observation.charging
            if observation.charging is not None
            else (previous.charging if previous else None)
        )
        fresh_enough = (
            previous is not None
            and previous.last_seen is not None
            and now - previous.last_seen <= offline_after_seconds
        )
        return Device(
            **common,
            percent=previous.percent if previous else None,
            charging=charging,
            updated_at=previous.updated_at if previous else None,
            status=DeviceStatus.SLEEPING if fresh_enough else DeviceStatus.OFFLINE,
            last_seen=previous.last_seen if previous else None,
            note=observation.note,
            status_reason=(
                observation.status_reason
                or (previous.status_reason if previous else "")
            ),
            offline_since=(
                None
                if fresh_enough
                else (
                    previous.offline_since
                    if previous is not None
                    and previous.status is DeviceStatus.OFFLINE
                    and previous.offline_since is not None
                    else now
                )
            ),
        )

    return Device(
        **common,
        percent=previous.percent if previous else None,
        charging=previous.charging if previous else None,
        updated_at=previous.updated_at if previous else None,
        status=DeviceStatus.OFFLINE,
        last_seen=previous.last_seen if previous else None,
        note=observation.note,
        status_reason=observation.status_reason,
        offline_since=(
            previous.offline_since
            if previous is not None
            and previous.status is DeviceStatus.OFFLINE
            and previous.offline_since is not None
            else now
        ),
    )


def mark_absent(
    previous: Device,
    now: float,
    offline_after_seconds: float = DEFAULT_OFFLINE_AFTER_SECONDS,
) -> Device:
    """Provider no longer listed the device (unplugged or not discovered)."""
    observation = DeviceObservation(
        id=previous.id,
        name=previous.name,
        kind=previous.kind,
        percent=None,
        charging=None,
        transport=previous.transport,
        present=False,
        note="本次扫描未检测到设备",
    )
    return apply_observation(previous, observation, now, offline_after_seconds)


def expire_sleeping(
    device: Device,
    now: float,
    offline_after_seconds: float = DEFAULT_OFFLINE_AFTER_SECONDS,
) -> Device:
    """Move a sleeping device to offline once its last good reading is stale."""
    if device.status is not DeviceStatus.SLEEPING:
        return device
    if device.last_seen is None or now - device.last_seen > offline_after_seconds:
        return replace(
            device,
            status=DeviceStatus.OFFLINE,
            note="超过离线阈值仍未读到电量",
            offline_since=now,
        )
    return device


def is_connected(device: Device) -> bool:
    return device.status in (DeviceStatus.ONLINE, DeviceStatus.SLEEPING)


def is_rotatable(device: Device) -> bool:
    """A connected device with at least one known battery reading."""
    return is_connected(device) and device.percent is not None


def is_urgent(device: Device) -> bool:
    """Low and not known to be charging."""
    return (
        device.status is DeviceStatus.ONLINE
        and device.percent is not None
        and device.percent <= LOW_BATTERY_LEVEL
        and device.charging is not True
    )


def sort_devices(devices: list[Device]) -> list[Device]:
    """Stable, readable order for menus and tests."""
    return sorted(
        devices,
        key=lambda d: (
            d.kind.order,
            d.name.casefold(),
            d.id,
        ),
    )
