"""The hub owns device state, providers, rotation settings and alert state."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable, Sequence

from .models import (
    DEFAULT_OFFLINE_AFTER_SECONDS,
    DEFAULT_OFFLINE_HISTORY_SECONDS,
    Device,
    DeviceObservation,
    DeviceStatus,
    apply_observation,
    expire_sleeping,
    is_rotatable,
    mark_absent,
    sort_devices,
)
from .scheduler import RotationScheduler
from .state import (
    POLL_CHOICES,
    AlertEvent,
    AlertTracker,
    Config,
    NotifyState,
    next_poll_seconds,
)


class DeviceHub:
    """Provider-agnostic controller behind the tray.

    Providers are polled sequentially by the worker.  A provider that raises
    is treated as having lost its devices for that poll, so its previously
    online entries become offline instead of leaving stale "ghost" gadgets in
    the rotation.
    """

    def __init__(
        self,
        providers: Iterable[object],
        config: Config | None = None,
        persisted_alerts: dict[str, NotifyState] | None = None,
        offline_after_seconds: float = DEFAULT_OFFLINE_AFTER_SECONDS,
        offline_history_seconds: float = DEFAULT_OFFLINE_HISTORY_SECONDS,
        logger: logging.Logger | None = None,
    ) -> None:
        self.providers = tuple(providers)
        self.config = config or Config()
        self.offline_after_seconds = float(offline_after_seconds)
        self.offline_history_seconds = float(offline_history_seconds)
        self.logger = logger or logging.getLogger("BatteryTrayHub")
        self._lock = threading.RLock()
        self._devices: dict[str, Device] = {}
        self._provider_devices: dict[str, set[str]] = {
            str(getattr(provider, "id", f"provider-{index}")): set()
            for index, provider in enumerate(self.providers)
        }
        self._alerts = AlertTracker(persisted_alerts)
        self._next_poll_at = 0.0
        self.scheduler = RotationScheduler(
            interval_seconds=self.config.rotation_seconds,
            rotation_enabled=self.config.rotation_enabled,
            paused=self.config.rotation_paused,
            pinned_device=self.config.pinned_device,
        )

    # ----- read-only views ------------------------------------------------
    def snapshot(self) -> list[Device]:
        with self._lock:
            return sort_devices(list(self._devices.values()))

    def get_device(self, device_id: str | None) -> Device | None:
        if device_id is None:
            return None
        with self._lock:
            return self._devices.get(device_id)

    def active_devices(self) -> list[Device]:
        with self._lock:
            return sort_devices([d for d in self._devices.values() if is_rotatable(d)])

    def current_device(self) -> Device | None:
        with self._lock:
            return self._devices.get(self.scheduler.current_id or "")

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for device in self._devices.values() if is_rotatable(device))

    def online_count(self) -> int:
        with self._lock:
            return sum(1 for device in self._devices.values() if device.status is DeviceStatus.ONLINE)

    def alert_snapshot(self) -> dict[str, NotifyState]:
        return self._alerts.snapshot()

    @property
    def next_poll_at(self) -> float:
        with self._lock:
            return self._next_poll_at

    def next_due(self, now: float) -> float:
        """Earliest epoch at which the worker must wake for a state change."""
        with self._lock:
            due = min(self.scheduler.next_due(now), self._next_poll_at)
            provider_due = self._provider_next_due(now)
            if provider_due is not None:
                due = min(due, provider_due)
            for device in self._devices.values():
                if (
                    device.status is DeviceStatus.SLEEPING
                    and device.last_seen is not None
                ):
                    due = min(due, device.last_seen + self.offline_after_seconds)
                if (
                    device.status is DeviceStatus.OFFLINE
                    and device.offline_since is not None
                ):
                    due = min(
                        due, device.offline_since + self.offline_history_seconds
                    )
            return due

    def _provider_next_due(self, now: float) -> float | None:
        """Earliest delayed-first-read / fast-fallback deadline from providers."""
        due: list[float] = []
        for provider in self.providers:
            hook = getattr(provider, "next_due", None)
            if hook is None:
                continue
            try:
                value = hook(now)
            except Exception:
                self.logger.exception(
                    "provider %s next_due failed", getattr(provider, "id", "?")
                )
                continue
            if value is not None:
                due.append(float(value))
        return min(due) if due else None

    # ----- polling / state machine ---------------------------------------
    def _poll_provider(self, provider: object, now: float) -> tuple[list[DeviceObservation], bool]:
        try:
            observations = list(provider.poll(now))  # type: ignore[attr-defined]
        except Exception:
            self.logger.exception("provider %s failed", getattr(provider, "id", "?"))
            return [], False
        valid: list[DeviceObservation] = []
        for observation in observations:
            if not isinstance(observation, DeviceObservation):
                self.logger.warning(
                    "provider %s returned a non-observation: %r",
                    getattr(provider, "id", "?"),
                    observation,
                )
                continue
            valid.append(observation)
        return valid, True

    def poll_all(self, now: float, *, force: bool = False) -> list[AlertEvent]:
        """Poll every provider and apply the observations atomically."""
        results: list[tuple[str, list[DeviceObservation], bool]] = []
        for index, provider in enumerate(self.providers):
            provider_id = str(getattr(provider, "id", f"provider-{index}"))
            if force:
                request_refresh = getattr(provider, "request_refresh", None)
                if request_refresh is not None:
                    try:
                        request_refresh()
                    except Exception:
                        self.logger.exception(
                            "provider %s request_refresh failed", provider_id
                        )
            observations, ok = self._poll_provider(provider, now)
            results.append((provider_id, observations, ok))

        events: list[AlertEvent] = []
        with self._lock:
            for provider_id, observations, ok in results:
                known = self._provider_devices.setdefault(provider_id, set())
                by_id = {observation.id: observation for observation in observations}
                for device_id in list(known - set(by_id)):
                    previous = self._devices.get(device_id)
                    if previous is None:
                        continue
                    if ok:
                        self._devices[device_id] = mark_absent(
                            previous, now, self.offline_after_seconds
                        )
                    elif previous.status is not DeviceStatus.OFFLINE:
                        self._devices[device_id] = apply_observation(
                            previous,
                            DeviceObservation(
                                id=previous.id,
                                name=previous.name,
                                kind=previous.kind,
                                percent=None,
                                charging=None,
                                transport=previous.transport,
                                present=False,
                                note="采集器异常，下次扫描重试",
                            ),
                            now,
                            self.offline_after_seconds,
                        )

                for device_id, observation in by_id.items():
                    previous = self._devices.get(device_id)
                    device = apply_observation(previous, observation, now, self.offline_after_seconds)
                    self._devices[device_id] = device
                    known.add(device_id)
                    events.extend(self._alerts.evaluate(device))

            self._prune_offline_history_locked(now)
            # Device rows are rebuilt from the current discovery every run.
            # Drop alert/cache records keyed by devices that are no longer in
            # that list (for example old role-split ids from a previous build).
            if self._alerts.prune(set(self._devices)):
                self.logger.info("pruned stale persisted device state")
            self._refresh_scheduler_locked(now)
            next_poll = now + next_poll_seconds(
                list(self._devices.values()), self.config
            )
            provider_due = self._provider_next_due(now)
            if provider_due is not None:
                next_poll = min(next_poll, provider_due)
            self._next_poll_at = next_poll
        return events

    def expire(self, now: float) -> bool:
        """Apply the sleeping -> offline timeout even between provider polls."""
        with self._lock:
            changed = False
            for device_id, device in list(self._devices.items()):
                updated = expire_sleeping(device, now, self.offline_after_seconds)
                if updated != device:
                    self._devices[device_id] = updated
                    changed = True
            expired = [
                device_id
                for device_id, device in self._devices.items()
                if device.status is DeviceStatus.OFFLINE
                and device.offline_since is not None
                and now - device.offline_since >= self.offline_history_seconds
            ]
            for device_id in expired:
                self._remove_device_locked(device_id)
                changed = True
            if changed:
                self._refresh_scheduler_locked(now)
            return changed

    def _remove_device_locked(self, device_id: str) -> bool:
        if self._devices.pop(device_id, None) is None:
            return False
        for known in self._provider_devices.values():
            known.discard(device_id)
        if self.scheduler.pinned_device == device_id:
            self.scheduler.set_pinned(None)
            self.config.pinned_device = None
        return True

    def _prune_offline_history_locked(self, now: float) -> None:
        """Keep one historical row per LogicalKey and none under an online row."""
        grouped: dict[str, list[Device]] = {}
        for device in self._devices.values():
            grouped.setdefault(device.logical_key or device.id, []).append(device)
        for devices in grouped.values():
            active = [
                device
                for device in devices
                if device.status is not DeviceStatus.OFFLINE
            ]
            offline = [
                device
                for device in devices
                if device.status is DeviceStatus.OFFLINE
            ]
            if active:
                for device in offline:
                    self._remove_device_locked(device.id)
                continue
            if len(offline) <= 1:
                continue
            keep = max(
                offline,
                key=lambda item: (
                    item.updated_at or 0.0,
                    item.last_seen or 0.0,
                    item.id,
                ),
            )
            for device in offline:
                if device.id != keep.id:
                    self._remove_device_locked(device.id)

    def remove_offline_record(self, device_id: str, now: float) -> bool:
        """Manually remove one historical offline record."""
        with self._lock:
            device = self._devices.get(device_id)
            if device is None or device.status is not DeviceStatus.OFFLINE:
                return False
            removed = self._remove_device_locked(device_id)
            if removed:
                self._refresh_scheduler_locked(now)
                self.logger.info("removed offline history for %s", device_id)
            return removed

    def tick_rotation(self, now: float) -> None:
        with self._lock:
            self.scheduler.tick(now)

    def _refresh_scheduler_locked(self, now: float) -> None:
        self.scheduler.update(
            [d for d in self._devices.values() if is_rotatable(d)], now
        )

    def release_missing_pin(self) -> bool:
        """Clear a persisted pin whose device has not appeared in this run."""
        with self._lock:
            pinned = self.scheduler.pinned_device
            if pinned is not None and pinned not in self._devices:
                self.scheduler.set_pinned(None)
                self.config.pinned_device = None
                return True
            return False

    # ----- user controls --------------------------------------------------
    def set_rotation_paused(self, paused: bool, now: float) -> None:
        with self._lock:
            self.config.rotation_paused = bool(paused)
            self.scheduler.set_paused(bool(paused), now)

    def set_rotation_enabled(self, enabled: bool, now: float) -> None:
        with self._lock:
            self.config.rotation_enabled = bool(enabled)
            self.scheduler.set_rotation_enabled(bool(enabled), now)
            self.config.rotation_paused = False

    def toggle_rotation_enabled(self, now: float) -> bool:
        with self._lock:
            enabled = not self.config.rotation_enabled
            self.set_rotation_enabled(enabled, now)
            return enabled

    def toggle_rotation_paused(self, now: float) -> bool:
        with self._lock:
            paused = not self.config.rotation_paused
            self.set_rotation_paused(paused, now)
            return paused

    def set_rotation_seconds(self, seconds: int | float, now: float) -> None:
        with self._lock:
            self.scheduler.set_interval(seconds, now)
            self.config.rotation_seconds = int(seconds)

    def set_poll_seconds(
        self, seconds: int, now: float | None = None
    ) -> None:
        if seconds not in POLL_CHOICES:
            raise ValueError(f"poll interval must be one of {POLL_CHOICES}")
        with self._lock:
            self.config.poll_seconds = int(seconds)
            self._next_poll_at = 0.0
            timestamp = time.time() if now is None else float(now)
            for provider in self.providers:
                setter = getattr(provider, "set_poll_interval", None)
                if setter is None:
                    continue
                try:
                    setter(int(seconds), timestamp)
                except Exception:
                    self.logger.exception(
                        "changing poll interval for provider %s failed",
                        getattr(provider, "id", "?"),
                    )

    def set_pinned(self, device_id: str | None, now: float) -> bool:
        with self._lock:
            if not self.scheduler.set_pinned(device_id, now):
                return False
            self.config.pinned_device = self.scheduler.pinned_device
            return True

    def toggle_pinned(self, device_id: str, now: float) -> bool:
        with self._lock:
            if not self.scheduler.toggle_pinned(device_id, now):
                return False
            self.config.pinned_device = self.scheduler.pinned_device
            return True
