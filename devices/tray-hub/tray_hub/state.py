"""Configuration, persisted alert state and low-battery alert logic."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import Device, DeviceStatus, is_urgent
from .scheduler import (
    DEFAULT_ROTATION_ENABLED,
    DEFAULT_ROTATION_SECONDS,
    ROTATION_CHOICES,
)

DEFAULT_POLL_MINUTES = 30
POLL_CHOICES = (10, 15, 30, 60)
LOW_POLL_MINUTES = 5
# A sleeping keyboard (or an offline receiver that may be replugged) should
# come back quickly, so any non-online entry caps the timer at two minutes.
UNKNOWN_POLL_MINUTES = 2
ALERT_LEVELS = (15, 10)
REARM_LEVEL = 17


@dataclass
class Config:
    poll_minutes: int = DEFAULT_POLL_MINUTES
    rotation_seconds: int = DEFAULT_ROTATION_SECONDS
    rotation_enabled: bool = DEFAULT_ROTATION_ENABLED
    rotation_paused: bool = False
    pinned_device: str | None = None


@dataclass(frozen=True)
class NotifyState:
    notified_15: bool = False
    notified_10: bool = False


@dataclass(frozen=True)
class AlertEvent:
    threshold: int
    title: str
    message: str
    device_id: str = ""


@dataclass(frozen=True)
class PersistedState:
    alerts: dict[str, NotifyState] = field(default_factory=dict)


def _as_bool(value: object, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def load_config(path: Path) -> Config:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return Config()
    if not isinstance(data, dict):
        return Config()

    try:
        poll_minutes = int(data.get("poll_minutes", DEFAULT_POLL_MINUTES))
    except (ValueError, TypeError):
        poll_minutes = DEFAULT_POLL_MINUTES
    if poll_minutes not in POLL_CHOICES:
        poll_minutes = DEFAULT_POLL_MINUTES

    try:
        rotation_seconds = int(data.get("rotation_seconds", DEFAULT_ROTATION_SECONDS))
    except (ValueError, TypeError):
        rotation_seconds = DEFAULT_ROTATION_SECONDS
    if rotation_seconds not in ROTATION_CHOICES:
        rotation_seconds = DEFAULT_ROTATION_SECONDS

    pinned = data.get("pinned_device")
    if not isinstance(pinned, str) or not pinned:
        pinned = None

    return Config(
        poll_minutes=poll_minutes,
        rotation_seconds=rotation_seconds,
        rotation_enabled=_as_bool(data.get("rotation_enabled")),
        rotation_paused=_as_bool(data.get("rotation_paused")),
        pinned_device=pinned,
    )


def save_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def save_config(path: Path, config: Config) -> None:
    save_json_atomic(
        path,
        {
            "poll_minutes": config.poll_minutes,
            "rotation_seconds": config.rotation_seconds,
            "rotation_enabled": config.rotation_enabled,
            "rotation_paused": config.rotation_paused,
            "pinned_device": config.pinned_device,
        },
    )


def _notify_state_from_json(value: object) -> NotifyState:
    if not isinstance(value, dict):
        return NotifyState()
    return NotifyState(
        notified_15=_as_bool(value.get("notified_15")),
        notified_10=_as_bool(value.get("notified_10")),
    )


def load_persisted(path: Path) -> PersistedState:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return PersistedState()
    if not isinstance(data, dict) or not isinstance(data.get("alerts"), dict):
        return PersistedState()
    alerts = {
        str(device_id): _notify_state_from_json(value)
        for device_id, value in data["alerts"].items()
    }
    return PersistedState(alerts=alerts)


def save_persisted(path: Path, state: PersistedState) -> None:
    save_json_atomic(
        path,
        {
            "alerts": {
                device_id: {
                    "notified_15": value.notified_15,
                    "notified_10": value.notified_10,
                }
                for device_id, value in state.alerts.items()
            }
        },
    )


def evaluate_alerts(
    percent: int | None,
    charging: bool | None,
    state: NotifyState,
    kind_label: str = "设备",
    device_name: str = "",
    device_id: str = "",
) -> tuple[NotifyState, list[AlertEvent]]:
    """Return the new state and at most one alert per threshold crossing.

    Same hysteresis as the two original trays: 15 % and 10 % fire once per
    discharge cycle and re-arm only above 17 % (or while charging above 15 %).
    Unknown charging is treated as "not charging", so the keyboard (whose
    protocol has no proven charging flag) still raises low-battery alerts.
    """
    if percent is None:
        return state, []
    pct = max(0, min(100, int(percent)))
    rearm = pct > REARM_LEVEL or (bool(charging) and pct > 15)
    n15 = False if rearm else state.notified_15
    n10 = False if rearm else state.notified_10
    events: list[AlertEvent] = []
    subject = device_name or kind_label

    if not charging and pct <= 15:
        if pct <= 10:
            if not n10:
                events.append(
                    AlertEvent(
                        10,
                        f"{kind_label}电量告急",
                        f"{subject} 当前电量 {pct}%，已降到 10% 或以下，请尽快充电。",
                        device_id,
                    )
                )
                n10 = True
                n15 = True
        elif not n15:
            events.append(
                AlertEvent(
                    15,
                    f"{kind_label}电量偏低",
                    f"{subject} 当前电量 {pct}%，已降到 15% 或以下，建议充电。",
                    device_id,
                )
            )
            n15 = True
    return NotifyState(n15, n10), events


def next_poll_seconds(devices: list[Device], config: Config) -> float:
    """Adaptive polling: low -> 5 min, any sleeping/offline -> 2 min."""
    if not devices:
        minutes = min(config.poll_minutes, UNKNOWN_POLL_MINUTES)
    elif any(is_urgent(device) for device in devices):
        minutes = min(config.poll_minutes, LOW_POLL_MINUTES)
    elif any(device.status is not DeviceStatus.ONLINE for device in devices):
        minutes = min(config.poll_minutes, UNKNOWN_POLL_MINUTES)
    else:
        minutes = config.poll_minutes
    return float(minutes * 60)


class AlertTracker:
    """Per-device alert state, thread-safe because worker/menu both touch it."""

    def __init__(self, initial: dict[str, NotifyState] | None = None) -> None:
        self._lock = threading.Lock()
        self._states: dict[str, NotifyState] = dict(initial or {})

    def evaluate(self, device: Device) -> list[AlertEvent]:
        if device.status is not DeviceStatus.ONLINE:
            return []
        with self._lock:
            state = self._states.get(device.id, NotifyState())
            new_state, events = evaluate_alerts(
                device.percent,
                device.charging,
                state,
                device.kind.label,
                device.name,
                device.id,
            )
            self._states[device.id] = new_state
        return events

    def snapshot(self) -> dict[str, NotifyState]:
        with self._lock:
            return dict(self._states)
