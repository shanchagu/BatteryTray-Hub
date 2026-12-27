"""BatteryTrayHub tray application: one icon, one worker, many providers."""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import winreg
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pystray

from providers import default_providers
from providers.base import Provider, ProviderInfo

from . import __version__
from .hub import DeviceHub
from .icons import IconCache, get_system_icon_size, make_icon
from .menu import (
    MenuActions,
    build_menu,
    menu_signature,
    tooltip_text,
)
from .models import (
    DeviceKind,
    DeviceObservation,
    DeviceStatus,
    is_urgent,
)
from .state import (
    AlertEvent,
    Config,
    NotifyState,
    PersistedState,
    evaluate_alerts,
    load_config,
    load_persisted,
    save_config,
    save_persisted,
)

APP_NAME = "BatteryTrayHub"
APP_TITLE = "外设电量"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = APP_NAME
TOPOLOGY_INTERVAL_SECONDS = 2.0
_mutex_handle = None


def data_dir_candidates() -> list[Path]:
    """Prefer a portable data folder beside the program, then user-writable fallbacks."""
    portable = program_dir() / "data"
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return [
        portable,
        Path(base) / f"{APP_NAME}Data",
        Path(tempfile.gettempdir()) / f"{APP_NAME}Data",
    ]


def program_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resolve_data_dir() -> Path:
    for candidate in data_dir_candidates():
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / f".write_test_{os.getpid()}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return candidate
        except OSError:
            continue
    return Path(tempfile.gettempdir()) / f"{APP_NAME}Data"


def setup_logging(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(APP_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        handler = RotatingFileHandler(
            log_dir / "app.log", maxBytes=256_000, backupCount=1, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    return logger


def acquire_single_instance() -> bool:
    global _mutex_handle
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.CreateMutexW(None, False, "Local\\BatteryTrayHub.SingleInstance")
    if not handle:
        return True
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _mutex_handle = handle
    return True


def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    root = Path(__file__).resolve().parent.parent
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    return f'"{exe}" "{root / "battery_tray_hub.py"}"'


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, RUN_VALUE)
            return bool(value)
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, startup_command())
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def enable_dpi_awareness() -> bool:
    """Make the process per-monitor-v2 DPI aware before any window exists."""
    if os.name != "nt":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    try:
        set_context = user32.SetProcessDpiAwarenessContext
        set_context.argtypes = [ctypes.c_void_p]
        set_context.restype = ctypes.c_int
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 is (HANDLE)-4.
        if set_context(ctypes.c_void_p(-4)):
            return True
    except (AttributeError, OSError):
        pass
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        set_awareness = shcore.SetProcessDpiAwareness
        set_awareness.argtypes = [ctypes.c_int]
        set_awareness.restype = ctypes.c_long
        if set_awareness(2) == 0:  # PROCESS_PER_MONITOR_DPI_AWARE
            return True
    except (AttributeError, OSError):
        pass
    try:
        return bool(user32.SetProcessDPIAware())
    except (AttributeError, OSError):
        return False


def dpi_awareness_info() -> str:
    """Short startup diagnostic, written to app.log."""
    if os.name != "nt":
        return "n/a"
    awareness = "unknown"
    system_dpi = "unknown"
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        get_awareness = shcore.GetProcessDpiAwareness
        get_awareness.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        get_awareness.restype = ctypes.c_long
        value = ctypes.c_int()
        if get_awareness(None, ctypes.byref(value)) == 0:
            awareness = {0: "unaware", 1: "system", 2: "per-monitor"}.get(
                value.value, str(value.value)
            )
    except (AttributeError, OSError):
        pass
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        get_dpi = user32.GetDpiForSystem
        get_dpi.argtypes = []
        get_dpi.restype = ctypes.c_uint
        system_dpi = str(get_dpi())
    except (AttributeError, OSError):
        pass
    return f"awareness={awareness} system_dpi={system_dpi}"


def install_pystray_compat() -> None:
    """Make pystray tolerate hardened sessions that deny a UIPI message filter."""
    try:
        from pystray import _win32 as tray_win32
    except Exception:
        return
    win32_module = getattr(tray_win32, "win32", None)
    original = getattr(win32_module, "ChangeWindowMessageFilterEx", None)
    if original is None or getattr(original, "_bth_safe", False):
        return

    def safe(*args):
        try:
            return original(*args)
        except OSError:
            return True

    safe._bth_safe = True
    win32_module.ChangeWindowMessageFilterEx = safe

    # pystray ignores a failed NIM_ADD, leaving a headless process that still
    # owns the single-instance mutex.  Surface that failure to the caller.
    original_notify = getattr(win32_module, "Shell_NotifyIcon", None)
    if original_notify is None or getattr(original_notify, "_bth_checked", False):
        return
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    notify = shell32.Shell_NotifyIconW
    notify.argtypes = original_notify.argtypes
    notify.restype = original_notify.restype

    def checked_notify(code, data):
        result = notify(code, data)
        if code == win32_module.NIM_ADD and not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    checked_notify._bth_checked = True
    win32_module.Shell_NotifyIcon = checked_notify


class TrayApp:
    def __init__(
        self,
        data_dir: Path,
        logger: logging.Logger,
        providers: list[Provider] | None = None,
    ) -> None:
        # Querying SM_CXSMICON before the process is DPI-aware returns the
        # virtualised 16 px size on a 150 % display.  main() already does this
        # before any window exists; repeat here so direct TrayApp construction
        # (tests, embedders) also draws on the real physical pixel grid.
        enable_dpi_awareness()
        install_pystray_compat()
        # pystray serialises the PNG icon to a temporary ICO file. Keep that
        # temporary file next to our data for hardened Windows sessions.
        self.temp_dir = data_dir / "tmp"
        try:
            self.temp_dir.mkdir(parents=True, exist_ok=True)
            tempfile.tempdir = str(self.temp_dir)
        except OSError:
            logger.exception("cannot prepare icon temp directory")
        self.data_dir = data_dir
        self.logger = logger
        self.config_path = data_dir / "config.json"
        self.state_path = data_dir / "state.json"
        self.config: Config = load_config(self.config_path)
        persisted = load_persisted(self.state_path)
        self.providers = (
            list(providers)
            if providers is not None
            else default_providers(poll_seconds=self.config.poll_seconds)
        )
        for provider in self.providers:
            setter = getattr(provider, "set_poll_interval", None)
            if setter is None:
                continue
            try:
                setter(self.config.poll_seconds, time.time())
            except Exception:
                self.logger.exception(
                    "applying poll interval to provider %s failed",
                    getattr(provider, "id", "?"),
                )
        self.hub = DeviceHub(
            self.providers,
            self.config,
            persisted_alerts=persisted.alerts,
            logger=self.logger,
        )
        self.icon_cache = IconCache()
        self._last_icon_key: tuple[object, ...] | None = None
        self._last_title: str | None = None
        self._last_menu_signature: tuple[object, ...] | None = None
        self._autostart_enabled = is_autostart_enabled()
        self.tray_failed = False
        self._alert_signature = self._make_alert_signature(persisted.alerts)
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self._force_poll = False
        self._first_poll_done = False
        self._topology: tuple[object, ...] = ()
        self._next_topology_at = 0.0
        self.worker_thread: threading.Thread | None = None

        self.icon = pystray.Icon(
            APP_NAME,
            make_icon(None, None, size=get_system_icon_size()),
            APP_TITLE,
            menu=self._render_menu(),
        )
        self._last_menu_signature = menu_signature(self.hub, self._autostart_enabled)

    # ----- presentation ---------------------------------------------------
    def _actions(self) -> MenuActions:
        return MenuActions(
            toggle_pause=self._on_toggle_pause,
            set_rotation_enabled=self._on_set_rotation_enabled,
            set_rotation_seconds=self._on_set_rotation_seconds,
            set_pinned=self._on_set_pinned,
            refresh_device=self._on_refresh_device,
            remove_device=self._on_remove_device,
            rescan=self._on_rescan,
            set_poll_seconds=self._on_set_poll_seconds,
            toggle_show_unrecognized=self._on_toggle_show_unrecognized,
            toggle_show_unknown_usb_transport=(
                self._on_toggle_show_unknown_usb_transport
            ),
            toggle_autostart=self._on_toggle_autostart,
            quit=self._on_quit,
        )

    def _render_menu(self) -> pystray.Menu:
        return build_menu(
            self.hub,
            self._actions(),
            autostart_enabled=self._autostart_enabled,
        )

    def _sync_ui(self, *, force_menu: bool = False) -> None:
        try:
            pixels = get_system_icon_size()
            current = self.hub.current_device()
            if current is None:
                pinned_id = self.hub.scheduler.pinned_device
                pinned_device = self.hub.get_device(pinned_id) if pinned_id else None
                kind = pinned_device.kind if pinned_device is not None else None
                stale = True
                icon_key: tuple[object, ...] = (
                    pixels,
                    "pin-offline" if pinned_device is not None else "empty",
                    kind.value if kind is not None else None,
                )
                image = self.icon_cache.get(
                    None, None, kind, False, stale, size=pixels
                )
            else:
                stale = current.status is DeviceStatus.SLEEPING
                urgent = is_urgent(current)
                icon_key = (
                    pixels,
                    current.kind.value,
                    current.percent,
                    current.charging,
                    urgent,
                    stale,
                )
                image = self.icon_cache.get(
                    current.percent,
                    current.charging,
                    current.kind,
                    urgent,
                    stale,
                    size=pixels,
                )
            # Assigning icon.icon re-creates a HICON in pystray, so only do it
            # when the displayed device/percentage/state actually changed.
            if icon_key != self._last_icon_key:
                self.icon.icon = image
                self._last_icon_key = icon_key

            title = tooltip_text(self.hub)
            if title != self._last_title:
                self.icon.title = title
                self._last_title = title

            signature = menu_signature(self.hub, self._autostart_enabled)
            if force_menu or signature != self._last_menu_signature:
                self.icon.menu = self._render_menu()
                self._last_menu_signature = signature
        except Exception:
            self.logger.exception("UI update failed")

    # ----- persistence ----------------------------------------------------
    def _save_config(self) -> None:
        try:
            save_config(self.config_path, self.config)
        except OSError:
            self.logger.exception("saving config failed")

    @staticmethod
    def _make_alert_signature(alerts: dict[str, NotifyState]) -> tuple[object, ...]:
        return tuple(
            sorted(
                (device_id, state.notified_15, state.notified_10)
                for device_id, state in alerts.items()
            )
        )

    def _save_alerts(self) -> None:
        alerts = self.hub.alert_snapshot()
        signature = self._make_alert_signature(alerts)
        if signature == self._alert_signature:
            return
        try:
            save_persisted(self.state_path, PersistedState(alerts=alerts))
        except OSError:
            self.logger.exception("saving alert state failed")
        else:
            self._alert_signature = signature

    # ----- menu actions ---------------------------------------------------
    def _on_toggle_pause(self) -> None:
        paused = self.hub.toggle_rotation_paused(time.time())
        self._save_config()
        self.logger.info("rotation paused -> %s", paused)
        self.wake_event.set()

    def _on_set_rotation_enabled(self, enabled: bool) -> None:
        self.hub.set_rotation_enabled(bool(enabled), time.time())
        self._save_config()
        self.logger.info("rotation enabled -> %s", self.hub.config.rotation_enabled)
        self.wake_event.set()

    def _on_set_rotation_seconds(self, seconds: int) -> None:
        try:
            self.hub.set_rotation_seconds(seconds, time.time())
        except ValueError:
            return
        self._save_config()
        self.logger.info("rotation interval -> %ds", seconds)
        self.wake_event.set()

    def _on_set_pinned(self, device_id: str | None) -> None:
        if not self.hub.set_pinned(device_id, time.time()):
            return
        self._save_config()
        self.logger.info("pinned device -> %s", device_id)
        self.wake_event.set()

    def _on_refresh_device(self, device_id: str) -> None:
        self.logger.info("refresh requested for %s", device_id)
        self._force_poll = True
        self.wake_event.set()

    def _on_remove_device(self, device_id: str) -> None:
        if not self.hub.remove_offline_record(device_id, time.time()):
            return
        self.logger.info("offline history removed for %s", device_id)
        self._save_config()
        self.wake_event.set()

    def _on_rescan(self) -> None:
        self.logger.info("rescan requested")
        self._force_poll = True
        self.wake_event.set()

    def _on_set_poll_seconds(self, seconds: int) -> None:
        try:
            self.hub.set_poll_seconds(seconds)
        except ValueError:
            return
        self._save_config()
        self.logger.info("battery fallback poll interval -> %ds", seconds)
        self.wake_event.set()

    def _on_toggle_show_unrecognized(self) -> None:
        self.hub.config.show_unrecognized_hid = not bool(
            self.hub.config.show_unrecognized_hid
        )
        self._save_config()
        self.logger.info(
            "show unrecognized HID -> %s", self.hub.config.show_unrecognized_hid
        )
        self.wake_event.set()

    def _on_toggle_show_unknown_usb_transport(self) -> None:
        self.hub.config.show_unknown_usb_transport = not bool(
            self.hub.config.show_unknown_usb_transport
        )
        self._save_config()
        self.logger.info(
            "show unknown USB transport -> %s",
            self.hub.config.show_unknown_usb_transport,
        )
        self.wake_event.set()

    def _on_toggle_autostart(self) -> None:
        target = not self._autostart_enabled
        if set_autostart(target):
            self._autostart_enabled = is_autostart_enabled()
            self.logger.info("autostart -> %s", self._autostart_enabled)
            try:
                self.icon.notify(
                    f"已{'开启' if self._autostart_enabled else '关闭'}开机自启（当前用户）。",
                    APP_TITLE,
                )
            except Exception:
                self.logger.exception("autostart notification failed")
        else:
            self.logger.warning("changing autostart failed")
            try:
                self.icon.notify("修改开机自启失败，请查看日志。", APP_TITLE)
            except Exception:
                pass
        try:
            self.icon.menu = self._render_menu()
            self._last_menu_signature = menu_signature(self.hub, self._autostart_enabled)
        except Exception:
            self.logger.exception("autostart menu update failed")

    def _on_quit(self) -> None:
        self.logger.info("quit requested")
        self.stop_event.set()
        self.wake_event.set()
        self.icon.stop()

    # ----- worker ---------------------------------------------------------
    def _read_topology(self) -> tuple[object, ...]:
        parts: list[object] = []
        for index, provider in enumerate(self.providers):
            try:
                parts.append(provider.topology_signature())
            except Exception:
                parts.append(("error", getattr(provider, "id", f"provider-{index}")))
        return tuple(parts)

    def _poll_all(self, now: float | None = None, *, force: bool = False) -> None:
        now = time.time() if now is None else now
        started = time.monotonic()
        events = self.hub.poll_all(now, force=force)
        if not self._first_poll_done:
            self._first_poll_done = True
            if self.hub.release_missing_pin():
                self._save_config()
        self._save_alerts()
        self._topology = self._read_topology()
        self._next_topology_at = time.time() + TOPOLOGY_INTERVAL_SECONDS
        self.logger.info(
            "poll elapsed=%.2fs devices=%s current=%s",
            time.monotonic() - started,
            [
                f"{d.id}:{d.status.value}:{d.percent}:{d.charging}"
                for d in self.hub.snapshot()
            ],
            self.hub.scheduler.current_id,
        )
        self._sync_ui()
        for event in events:
            self._notify_event(event)

    def _notify_event(self, event: AlertEvent) -> None:
        self.logger.info("ALERT [%s] %s", event.title, event.message)
        try:
            self.icon.notify(event.message, event.title)
        except Exception:
            self.logger.exception("notify failed")

    def _worker(self) -> None:
        try:
            self._poll_all()
            while not self.stop_event.is_set():
                now = time.time()
                due = min(self.hub.next_due(now), self._next_topology_at)
                self.wake_event.wait(timeout=max(0.05, min(due - now, 60.0)))
                self.wake_event.clear()
                if self.stop_event.is_set():
                    break
                now = time.time()
                self.hub.expire(now)
                if self._force_poll:
                    self._force_poll = False
                    self._poll_all(now, force=True)
                elif now >= self.hub.next_poll_at:
                    self._poll_all(now)
                elif now >= self._next_topology_at:
                    current_topology = self._read_topology()
                    if current_topology != self._topology:
                        self.logger.info("device topology changed; refreshing")
                        self._poll_all(now)
                    else:
                        self._next_topology_at = now + TOPOLOGY_INTERVAL_SECONDS
                self.hub.tick_rotation(now)
                self._sync_ui()
        except Exception:
            self.logger.exception("worker crashed")

    def _setup(self, icon) -> None:
        self.logger.info(
            "tray started version=%s config=%s autostart=%s providers=%s",
            __version__,
            self.config,
            self._autostart_enabled,
            [p.info.id for p in self.providers],
        )
        try:
            # Required when a custom setup callback is passed to Icon.run().
            icon.visible = True
        except Exception:
            self.logger.exception("showing tray icon failed; exiting")
            self.tray_failed = True
            self.stop_event.set()
            self.wake_event.set()
            try:
                icon.stop()
            except Exception:
                self.logger.exception("stopping tray icon failed")
            return
        self.logger.info("tray icon registered")
        self.worker_thread = threading.Thread(
            target=self._worker, name="battery-hub-worker", daemon=True
        )
        self.worker_thread.start()

    def run(self) -> None:
        try:
            self.icon.run(setup=self._setup)
        except Exception:
            self.logger.exception("tray loop failed")
            os._exit(1)
        finally:
            self.stop_event.set()
            self.wake_event.set()
            if self.worker_thread is not None:
                self.worker_thread.join(timeout=6)
            for provider in self.providers:
                close = getattr(provider, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:
                        self.logger.exception(
                            "closing provider %s failed", getattr(provider, "id", "?")
                        )
            self.logger.info("tray stopped")


# ----- self-test -----------------------------------------------------------
def selftest_report_path() -> Path:
    work = program_dir() / "selftest_tmp"
    work.mkdir(parents=True, exist_ok=True)
    return work / f"{APP_NAME}_selftest.txt"


class _DemoProvider:
    id = "selftest-demo"
    info = ProviderInfo(id, "self-test demo provider")

    def poll(self, now: float) -> list[DeviceObservation]:
        return [
            DeviceObservation(
                id="demo:mouse",
                name="自检鼠标",
                kind=DeviceKind.MOUSE,
                percent=85,
                charging=False,
                transport="2.4G 接收器",
                present=True,
            ),
            DeviceObservation(
                id="demo:keyboard",
                name="自检键盘",
                kind=DeviceKind.KEYBOARD,
                percent=12,
                charging=None,
                transport="2.4G 接收器",
                present=True,
            ),
        ]

    def topology_signature(self) -> tuple[object, ...]:
        return (("demo",),)


def _walk_menu(menu: pystray.Menu) -> int:
    count = 0
    for item in menu.items:
        _ = str(item.text)
        _ = item.checked
        _ = item.enabled
        if item.submenu is not None:
            count += _walk_menu(item.submenu)
        count += 1
    return count


def run_selftest() -> int:
    work = selftest_report_path().parent
    tempfile.tempdir = str(work)
    lines: list[str] = []
    software_ok = True

    def add(text: str) -> None:
        lines.append(text)

    add(f"BatteryTrayHub self-test version={__version__}")
    add(f"python={sys.version.split()[0]} frozen={getattr(sys, 'frozen', False)}")
    try:
        add("imports: hid, pystray, PIL OK")
    except Exception as exc:
        software_ok = False
        add(f"imports FAILED: {exc!r}")

    try:
        enable_dpi_awareness()
        add(f"dpi: {dpi_awareness_info()}")
    except Exception as exc:
        add(f"dpi check failed: {exc!r}")

    try:
        pixels = get_system_icon_size()
        cache = IconCache()
        a = cache.get(85, False, DeviceKind.MOUSE, False, False, size=pixels)
        b = cache.get(85, False, DeviceKind.MOUSE, False, False, size=pixels)
        c = cache.get(9, None, DeviceKind.HEADSET, True, False, size=pixels)
        d = cache.get(None, None, None, False, False, size=pixels)
        assert a.size == (pixels, pixels) and a.mode == "RGBA"
        assert a is b and c.size == (pixels, pixels) and d.size == (pixels, pixels)
        assert cache.builds == 3
        add(
            f"icon render/cache: OK ({pixels}x{pixels} RGBA, native pixels, "
            "3 builds for 4 gets)"
        )
    except Exception as exc:
        software_ok = False
        add(f"icon render/cache FAILED: {exc!r}")

    try:
        hub = DeviceHub([_DemoProvider()], Config(poll_seconds=45))
        now = 1_800_000_000.0
        events = hub.poll_all(now)
        assert hub.current_device() is not None
        assert hub.current_device().id == "demo:keyboard"  # low battery jumps first
        assert hub.scheduler.active_ids == ("demo:keyboard", "demo:mouse")
        actions = MenuActions(
            toggle_pause=lambda: None,
            set_rotation_enabled=lambda enabled: None,
            set_rotation_seconds=lambda seconds: None,
            set_pinned=lambda device_id: None,
            refresh_device=lambda device_id: None,
            remove_device=lambda device_id: None,
            rescan=lambda: None,
            set_poll_seconds=lambda seconds: None,
            toggle_show_unrecognized=lambda: None,
            toggle_show_unknown_usb_transport=lambda: None,
            toggle_autostart=lambda: None,
            quit=lambda: None,
        )
        menu = build_menu(hub, actions, autostart_enabled=False)
        count = _walk_menu(menu)
        assert count > 15
        summary = tooltip_text(hub)
        assert "鼠标: 85%" in summary and "键盘: 12%" in summary
        assert [event.threshold for event in events] == [15]
        add(f"hub/scheduler/menu construction: OK ({count} menu items)")
        add(f"tooltip: {summary}")
    except Exception as exc:
        software_ok = False
        add(f"hub/scheduler/menu construction FAILED: {exc!r}")

    try:
        state = NotifyState()
        seen = []
        for level, charging in (
            (70, False),
            (15, False),
            (14, False),
            (10, False),
            (8, False),
            (16, False),
            (18, False),
            (15, False),
            (9, True),
            (9, False),
        ):
            state, registered_events = evaluate_alerts(level, charging, state)
            seen.append(",".join(str(event.threshold) for event in registered_events) or "-")
        expected = "- 15 - 10 - - - 15 - 10"
        got = " ".join(seen)
        if got != expected:
            raise AssertionError(f"alert trace {got!r} != {expected!r}")
        add("alert hysteresis: OK (" + got + ")")
    except Exception as exc:
        software_ok = False
        add(f"alert hysteresis FAILED: {exc!r}")

    try:
        root = work / f"cfgtest_{os.getpid()}"
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        try:
            cfg_path = root / "config.json"
            cfg = Config(
                poll_seconds=60,
                rotation_seconds=60,
                rotation_enabled=True,
                rotation_paused=True,
                pinned_device="demo:mouse",
            )
            save_config(cfg_path, cfg)
            assert load_config(cfg_path) == cfg
            assert load_config(root / "missing.json") == Config()
            (root / "bad.json").write_text(json.dumps({"poll_seconds": 7}), encoding="utf-8")
            assert load_config(root / "bad.json") == Config()
            (root / "legacy.json").write_text(
                json.dumps({"poll_seconds": 30, "sidebar_enabled": False}), encoding="utf-8"
            )
            assert load_config(root / "legacy.json") == Config(poll_seconds=30)
            # JSON round-trip of persisted alert state.
            (root / "state.json").write_text(
                json.dumps(
                    {"alerts": {"mouse:example": {"notified_15": True, "notified_10": False}}}
                ),
                encoding="utf-8",
            )
            loaded = load_persisted(root / "state.json")
            assert loaded.alerts["mouse:example"].notified_15 is True
            assert loaded.alerts["mouse:example"].notified_10 is False
            save_persisted(root / "state2.json", loaded)
            assert load_persisted(root / "state2.json") == loaded
        finally:
            shutil.rmtree(root, ignore_errors=True)
        add("config/state round-trip: OK")
    except Exception as exc:
        software_ok = False
        add(f"config/state FAILED: {exc!r}")

    try:
        providers = default_providers()
        add("providers: " + ", ".join(provider.info.id for provider in providers))
        now = time.time()
        for provider in providers:
            try:
                request_refresh = getattr(provider, "request_refresh", None)
                if request_refresh is not None:
                    request_refresh()
                readings = provider.poll(now)
            except Exception as exc:
                add(f"provider {provider.info.id}: hardware check failed to run: {exc!r}")
                continue
            for reading in readings:
                add(
                    f"provider {provider.info.id}: present={reading.present} "
                    f"percent={reading.percent} charging={reading.charging} "
                    f"transport={reading.transport!r} note={reading.note!r}"
                )
    except Exception as exc:
        add(f"hardware check failed to run: {exc!r}")

    add(f"SOFTWARE RESULT: {'PASS' if software_ok else 'FAIL'}")
    report = selftest_report_path()
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if sys.stdout is not None:
        try:
            print("\n".join(lines))
            print(f"report: {report}")
        except OSError:
            pass
    return 0 if software_ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=APP_NAME)
    parser.add_argument("--selftest", action="store_true", help="run checks without opening the tray UI")
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    args = parser.parse_args(argv)
    if args.version:
        print(__version__)
        return 0
    if args.selftest:
        return run_selftest()
    if os.name != "nt":
        return 2

    enable_dpi_awareness()
    data_dir = resolve_data_dir()
    logger = setup_logging(data_dir / "logs")
    logger.info("data_dir=%s", data_dir)
    logger.info("dpi: %s", dpi_awareness_info())
    if not acquire_single_instance():
        logger.info("another instance is already running; exiting")
        return 0
    try:
        logger.info("constructing tray app")
        app = TrayApp(data_dir, logger)
        logger.info("starting tray loop")
        app.run()
        return 1 if app.tray_failed else 0
    except Exception:
        logger.exception("fatal error")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
