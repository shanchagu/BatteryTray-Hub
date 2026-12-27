"""Pure tray display scheduler: lowest-battery focus plus optional rotation."""

from __future__ import annotations

import math
import threading
from collections.abc import Iterable

from .models import Device, is_rotatable, is_urgent

ROTATION_CHOICES = (15, 30, 60, 300)
ROTATION_LABELS = {
    15: "15 秒",
    30: "30 秒",
    60: "60 秒",
    300: "5 分钟",
}
DEFAULT_ROTATION_SECONDS = 30
DEFAULT_ROTATION_ENABLED = False
URGENT_DWELL_FACTOR = 2
URGENT_DWELL_CAP_SECONDS = 60


class RotationScheduler:
    """Choose the tray device: lowest battery by default, rotation optional.

    * Only rotatable devices (connected + known percentage) participate.
    * Default mode follows the lowest battery that is not charging; charging
      devices only win when every candidate is charging.  Ties use a stable
      discovery order, so the icon does not flicker between equal readings.
    * Enabling rotation switches to round-robin with a jump-the-queue rule for
      newly low batteries.  A pinned device or a single rotatable device never
      rotates and pausing freezes the current rotation device.
    * Freshly urgent devices (<=20 %, not charging) are placed at the front and
      trigger an immediate switch while auto rotation is active.  Urgent
      devices stay on screen for up to two intervals, capped at one minute so
      a 5-minute rotation slot never becomes a 10-minute low-battery takeover.
      A pinned device always wins; it is never displaced by an urgent device.
    """

    def __init__(
        self,
        interval_seconds: int = DEFAULT_ROTATION_SECONDS,
        rotation_enabled: bool = DEFAULT_ROTATION_ENABLED,
        paused: bool = False,
        pinned_device: str | None = None,
    ) -> None:
        if interval_seconds not in ROTATION_CHOICES:
            interval_seconds = DEFAULT_ROTATION_SECONDS
        self._lock = threading.RLock()
        self._interval = float(interval_seconds)
        self._rotation_enabled = bool(rotation_enabled)
        self._paused = bool(paused)
        self._pinned = pinned_device
        self._current: str | None = None
        self._last_switch = float("-inf")
        self._active: dict[str, Device] = {}
        self._order: list[str] = []
        self._urgent: set[str] = set()
        self._rank: dict[str, int] = {}
        self._next_rank = 0

    # ----- read-only state ------------------------------------------------
    @property
    def interval_seconds(self) -> float:
        with self._lock:
            return self._interval

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    @property
    def rotation_enabled(self) -> bool:
        with self._lock:
            return self._rotation_enabled

    @property
    def pinned_device(self) -> str | None:
        with self._lock:
            return self._pinned

    @property
    def current_id(self) -> str | None:
        with self._lock:
            return self._current

    @property
    def active_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._order)

    @property
    def can_rotate(self) -> bool:
        with self._lock:
            return self._can_rotate_locked()

    def _can_rotate_locked(self) -> bool:
        return (
            self._rotation_enabled
            and not self._paused
            and self._pinned is None
            and len(self._order) > 1
            and self._current is not None
        )

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "interval_seconds": self._interval,
                "rotation_enabled": self._rotation_enabled,
                "paused": self._paused,
                "pinned_device": self._pinned,
                "current_id": self._current,
                "active_ids": tuple(self._order),
                "can_rotate": self._can_rotate_locked(),
            }

    # ----- updates --------------------------------------------------------
    def _ensure_rank(self, device_id: str) -> int:
        if device_id not in self._rank:
            self._rank[device_id] = self._next_rank
            self._next_rank += 1
        return self._rank[device_id]

    def _build_order(self, active: dict[str, Device]) -> list[str]:
        def key(device: Device) -> tuple[int, int, int]:
            rank = self._ensure_rank(device.id)
            if is_urgent(device):
                return (0, device.percent if device.percent is not None else 101, rank)
            return (1, 0, rank)

        return [device.id for device in sorted(active.values(), key=key)]

    def _lowest_battery_id(self, active: dict[str, Device]) -> str | None:
        """Most attention-worthy device: non-charging first, then lowest %."""
        if not active:
            return None

        def key(device: Device) -> tuple[int, int, int]:
            percent = device.percent if device.percent is not None else 101
            return (
                1 if device.charging is True else 0,
                percent,
                self._ensure_rank(device.id),
            )

        return min(active.values(), key=key).id

    def _dwell_locked(self) -> float:
        current = self._active.get(self._current) if self._current else None
        if current is not None and is_urgent(current):
            return min(self._interval * URGENT_DWELL_FACTOR, URGENT_DWELL_CAP_SECONDS)
        return self._interval

    def update(self, devices: Iterable[Device], now: float) -> None:
        """Replace the active set and apply priority/reconciliation rules."""
        with self._lock:
            active = {d.id: d for d in devices if is_rotatable(d)}
            order = self._build_order(active)
            urgent = {d.id for d in active.values() if is_urgent(d)}
            new_urgent = urgent - self._urgent
            previous_current = self._current
            self._active = active
            self._order = order

            if self._pinned is not None:
                self._current = self._pinned if self._pinned in active else None
            elif not order:
                self._current = None
            elif not self._rotation_enabled:
                lowest = self._lowest_battery_id(active)
                if lowest != self._current:
                    self._current = lowest
                    self._last_switch = now
            elif self._current is None or self._current not in active:
                self._current = order[0]
                self._last_switch = now
            elif (
                not self._paused
                and not self._pinned
                and self._rotation_enabled
                and new_urgent
                and self._current not in urgent
            ):
                self._current = min(
                    urgent,
                    key=lambda device_id: (
                        active[device_id].percent
                        if active[device_id].percent is not None
                        else 101,
                        self._ensure_rank(device_id),
                    ),
                )
                self._last_switch = now
            elif (
                previous_current is not None
                and previous_current == self._current
                and self._current in new_urgent
            ):
                # The device currently on screen just became urgent: keep it
                # there for a full long dwell instead of cutting it short.
                self._last_switch = now

            self._urgent = urgent

    def tick(self, now: float) -> str | None:
        """Advance only when auto rotation is active and the dwell is over."""
        with self._lock:
            if not self._can_rotate_locked() or not self._order:
                return self._current
            if now - self._last_switch < self._dwell_locked():
                return self._current
            if self._current not in self._order:
                self._current = self._order[0]
            else:
                index = self._order.index(self._current)
                self._current = self._order[(index + 1) % len(self._order)]
            self._last_switch = now
            return self._current

    def next_due(self, now: float) -> float:
        """Epoch when the next automatic switch happens, or ``inf``."""
        with self._lock:
            if not self._can_rotate_locked():
                return math.inf
            return self._last_switch + self._dwell_locked()

    # ----- controls -------------------------------------------------------
    def set_interval(self, seconds: int | float, now: float | None = None) -> None:
        with self._lock:
            value = int(seconds)
            if value not in ROTATION_CHOICES:
                raise ValueError(f"rotation interval must be one of {ROTATION_CHOICES}")
            self._interval = float(value)

    def set_rotation_enabled(self, enabled: bool, now: float | None = None) -> None:
        """Switch between lowest-battery focus and full rotation."""
        with self._lock:
            enabled = bool(enabled)
            self._rotation_enabled = enabled
            self._paused = False
            if enabled:
                # Selecting "rotate all devices" should actually start moving;
                # a pause left over from a previous session is cleared.
                if self._pinned is None and (
                    self._current is None or self._current not in self._active
                ):
                    self._current = self._lowest_battery_id(self._active)
            elif self._pinned is None:
                self._current = self._lowest_battery_id(self._active)
            if now is not None:
                self._last_switch = now

    def set_paused(self, paused: bool, now: float | None = None) -> None:
        with self._lock:
            paused = bool(paused)
            if self._paused == paused:
                return
            self._paused = paused
            if not paused and now is not None:
                # Resuming should show the frozen device for a full interval,
                # not jump immediately because it was paused for a long time.
                self._last_switch = now

    def toggle_paused(self, now: float | None = None) -> bool:
        with self._lock:
            self.set_paused(not self._paused, now)
            return self._paused

    def set_pinned(self, device_id: str | None, now: float | None = None) -> bool:
        """Pin an active device, or pass None for automatic rotation.

        Refuses to pin an offline/unknown device while automatic mode is
        requested; an existing pin is kept even if that device later sleeps or
        goes offline (so the user's lock is never silently discarded).
        """
        with self._lock:
            if device_id is not None and device_id not in self._active:
                return False
            self._pinned = device_id
            if device_id is not None:
                self._current = device_id
                if now is not None:
                    self._last_switch = now
            else:
                # Unlocking while the pinned device was offline must hand the
                # icon back to the appropriate device, not leave it blank.
                if not self._rotation_enabled:
                    self._current = self._lowest_battery_id(self._active)
                elif self._current is None or self._current not in self._active:
                    self._current = self._order[0] if self._order else None
                if now is not None:
                    self._last_switch = now
            return True

    def toggle_pinned(self, device_id: str, now: float | None = None) -> bool:
        """Toggle a pin, returning whether the requested state was applied."""
        with self._lock:
            if self._pinned == device_id:
                return self.set_pinned(None, now)
            return self.set_pinned(device_id, now)
