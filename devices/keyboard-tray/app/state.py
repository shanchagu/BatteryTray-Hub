"""Configuration, persisted notification state and low-battery alert logic."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_POLL_MINUTES = 30
POLL_CHOICES = (10, 15, 30, 60)
LOW_POLL_MINUTES = 5
# The keyboard sleeps often; retry sooner than the mouse tool so a wake is
# picked up without waiting ten minutes or a manual refresh.
UNKNOWN_POLL_CAP_MINUTES = 2
LOW_BATTERY_LEVEL = 20
ALERT_LEVELS = (15, 10)
REARM_LEVEL = 17


@dataclass
class Config:
    poll_minutes: int = DEFAULT_POLL_MINUTES


@dataclass(frozen=True)
class NotifyState:
    notified_15: bool = False
    notified_10: bool = False


@dataclass(frozen=True)
class AlertEvent:
    threshold: int
    title: str
    message: str


@dataclass
class PersistedState:
    notified_15: bool = False
    notified_10: bool = False
    last_percent: int | None = None
    last_charging: bool | None = None
    last_ok_epoch: float | None = None


def load_config(path: Path) -> Config:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return Config()
        minutes = int(data.get("poll_minutes", DEFAULT_POLL_MINUTES))
        if minutes not in POLL_CHOICES:
            minutes = DEFAULT_POLL_MINUTES
        return Config(poll_minutes=minutes)
    except (OSError, ValueError, TypeError, AttributeError):
        return Config()


def save_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def save_config(path: Path, config: Config) -> None:
    save_json_atomic(path, {"poll_minutes": config.poll_minutes})


def load_persisted(path: Path) -> PersistedState:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return PersistedState()
    if not isinstance(data, dict):
        return PersistedState()

    def as_bool(value: object, default: bool = False) -> bool:
        return value if isinstance(value, bool) else default

    def as_int(value: object) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def as_float(value: object) -> float | None:
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    return PersistedState(
        notified_15=as_bool(data.get("notified_15")),
        notified_10=as_bool(data.get("notified_10")),
        last_percent=as_int(data.get("last_percent")),
        last_charging=as_bool(data.get("last_charging")) if isinstance(data.get("last_charging"), bool) else None,
        last_ok_epoch=as_float(data.get("last_ok_epoch")),
    )


def save_persisted(path: Path, state: PersistedState) -> None:
    save_json_atomic(path, asdict(state))


def evaluate_alerts(percent: int | None, charging: bool | None, state: NotifyState) -> tuple[NotifyState, list[AlertEvent]]:
    """Return the new state and at most one alert per threshold crossing.

    * No alerts while charging is known to be true.
    * 15% and 10% each fire once per discharge cycle.
    * Hysteresis: re-arm only after recovering above 17%, or while charging
      above 15%, so a single noisy reading cannot trigger duplicates.
    * The keyboard's BY channel has no proven charging flag, so charging is
      None; alerts still work because a None charging state is not "charging".
    """
    if percent is None:
        return state, []
    pct = max(0, min(100, int(percent)))
    rearm = pct > REARM_LEVEL or (bool(charging) and pct > 15)
    n15 = False if rearm else state.notified_15
    n10 = False if rearm else state.notified_10
    events: list[AlertEvent] = []

    if not charging and pct <= 15:
        if pct <= 10:
            if not n10:
                events.append(
                    AlertEvent(
                        10,
                        "键盘电量告急",
                        f"当前电量 {pct}%，已降到 10% 或以下，请尽快充电。",
                    )
                )
                n10 = True
                n15 = True
        elif not n15:
            events.append(
                AlertEvent(
                    15,
                    "键盘电量偏低",
                    f"当前电量 {pct}%，已降到 15% 或以下，建议充电。",
                )
            )
            n15 = True
    return NotifyState(n15, n10), events


def next_poll_seconds(percent: int | None, config: Config) -> float:
    """Adaptive interval: quieter when healthy, quicker around low battery."""
    if percent is None:
        minutes = min(config.poll_minutes, UNKNOWN_POLL_CAP_MINUTES)
    elif percent <= LOW_BATTERY_LEVEL:
        minutes = min(config.poll_minutes, LOW_POLL_MINUTES)
    else:
        minutes = config.poll_minutes
    return float(minutes * 60)
