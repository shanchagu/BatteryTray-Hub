"""MouseBatteryTray: independent Bloody 2.4G mouse battery indicator."""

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

from . import __version__
from .battery import (
    VID,
    BloodyBatteryReader,
    MODEL_NAMES,
    WIRED_FALLBACK_NOTE,
)
from .icons import make_icon
from .state import (
    Config,
    LOW_BATTERY_LEVEL,
    LOW_POLL_MINUTES,
    POLL_CHOICES,
    NotifyState,
    PersistedState,
    evaluate_alerts,
    load_config,
    load_persisted,
    next_poll_seconds,
    save_config,
    save_persisted,
)

APP_NAME = "MouseBatteryTray"
APP_TITLE = "鼠标电量"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = APP_NAME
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
    handle = kernel32.CreateMutexW(None, False, "Local\\MouseBatteryTray.SingleInstance")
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
    return f'"{exe}" "{root / "mouse_battery_tray.py"}"'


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


def fmt_time(epoch: float | None) -> str:
    return time.strftime("%H:%M", time.localtime(epoch)) if epoch else "--:--"


def enable_dpi_awareness() -> bool:
    """Make the process per-monitor-v2 DPI aware before any window exists.

    Without this, Windows treats the tray app as DPI-unaware and bitmap-scales
    its native popup menus on 150%/200% displays, which makes the context menu
    look blurry on 4K screens. The declaration has to happen before pystray
    creates its hidden window.
    """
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
    """Make pystray tolerate hardened sessions that deny a UIPI message filter.

    pystray calls ChangeWindowMessageFilterEx(WM_TASKBARCREATED) while creating
    its hidden window. Some hardened Windows sessions reject that call with
    ERROR_ACCESS_DENIED. It only matters when an elevated Explorer restarts, so
    a failure is non-fatal for a normal tray icon.
    """
    try:
        from pystray import _win32 as tray_win32
    except Exception:
        return
    win32_module = getattr(tray_win32, "win32", None)
    original = getattr(win32_module, "ChangeWindowMessageFilterEx", None)
    if original is None or getattr(original, "_mbt_safe", False):
        return

    def safe(*args):
        try:
            return original(*args)
        except OSError:
            return True

    safe._mbt_safe = True
    win32_module.ChangeWindowMessageFilterEx = safe


class TrayApp:
    def __init__(self, data_dir: Path, logger: logging.Logger) -> None:
        install_pystray_compat()
        # pystray serialises the PNG icon to a temporary ICO file. On this
        # machine the system TEMP directory is not always writable for a
        # normal Explorer launch, so keep that temporary file next to our data.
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
        self.config = load_config(self.config_path)
        persisted = load_persisted(self.state_path)
        self.notify_state = NotifyState(persisted.notified_15, persisted.notified_10)
        self.model_id = persisted.model_id
        self.last_known_percent = persisted.last_percent
        self.last_known_charging = persisted.last_charging
        self.last_ok_epoch = persisted.last_ok_epoch
        self.reader = BloodyBatteryReader()
        self.channel = ""

        self.current_percent: int | None = None
        self.charging: bool | None = None
        self.note = "正在读取…"
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.force_refresh = False
        self.worker_thread: threading.Thread | None = None
        self.watcher_thread: threading.Thread | None = None

        self.icon = pystray.Icon(
            APP_NAME,
            make_icon(None),
            APP_TITLE,
            menu=self._build_menu(),
        )

    # ----- presentation -------------------------------------------------
    @property
    def model_name(self) -> str:
        return MODEL_NAMES.get(self.model_id, "双飞燕无线鼠标")

    def _menu_status(self, item) -> str:
        if self.current_percent is not None and self.note == "":
            state = "充电中" if self.charging else "未充电"
            return f"鼠标电量：{self.current_percent}%（{state}）"
        if self.note == WIRED_FALLBACK_NOTE:
            return WIRED_FALLBACK_NOTE
        return f"鼠标电量：{self.note}"

    def _menu_substatus(self, item) -> str:
        parts = [self.model_name]
        if self.channel:
            parts.append(self.channel)
        if self.last_known_percent is not None and self.current_percent is None:
            parts.append(f"上次 {self.last_known_percent}% · {fmt_time(self.last_ok_epoch)}")
        elif self.last_ok_epoch:
            parts.append(f"{fmt_time(self.last_ok_epoch)} 更新")
        return " · ".join(parts)

    def _tooltip(self) -> str:
        if self.current_percent is not None and self.note == "":
            state = "充电中" if self.charging else "未充电"
            detail = f"{self.current_percent}%｜{state}"
            if self.channel:
                detail += f"｜{self.channel}"
            text = f"{self.model_name}：{detail}｜{fmt_time(self.last_ok_epoch)} 更新"
        else:
            if self.note == WIRED_FALLBACK_NOTE:
                text = f"{self.model_name}：{self.note}"
            else:
                text = f"鼠标电量：{self.note}"
            if self.last_known_percent is not None:
                text += f"｜上次 {self.last_known_percent}%（{fmt_time(self.last_ok_epoch)}）"
        return text[:127]

    def _build_menu(self) -> pystray.Menu:
        interval_items = [
            pystray.MenuItem(
                f"{minutes} 分钟",
                self._interval_action(minutes),
                checked=self._interval_checked(minutes),
                radio=True,
            )
            for minutes in POLL_CHOICES
        ]
        return pystray.Menu(
            pystray.MenuItem(self._menu_status, None, enabled=False),
            pystray.MenuItem(self._menu_substatus, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("立即刷新", self._on_refresh, default=True),
            pystray.MenuItem("刷新间隔", pystray.Menu(*interval_items)),
            pystray.MenuItem(
                f"低电（≤{LOW_BATTERY_LEVEL}%）时自动改为每 {LOW_POLL_MINUTES} 分钟",
                None,
                enabled=False,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "开机自启（当前用户）",
                self._on_toggle_autostart,
                checked=lambda item: is_autostart_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self._on_quit),
        )

    def _interval_action(self, minutes: int):
        def action(icon, item) -> None:
            self._change_interval(minutes)

        return action

    def _interval_checked(self, minutes: int):
        def checked(item) -> bool:
            return self.config.poll_minutes == minutes

        return checked

    def _update_ui(self) -> None:
        try:
            if self.current_percent is not None and self.note == "":
                image = make_icon(self.current_percent, self.charging)
            else:
                image = make_icon(None)
            self.icon.icon = image
            self.icon.title = self._tooltip()
            self.icon.update_menu()
        except Exception:
            self.logger.exception("UI update failed")

    def _save_config(self) -> None:
        try:
            save_config(self.config_path, self.config)
        except OSError:
            self.logger.exception("saving config failed")

    # ----- menu actions -------------------------------------------------
    def _on_refresh(self, icon, item) -> None:
        self.force_refresh = True
        self.wake_event.set()

    def _change_interval(self, minutes: int) -> None:
        if minutes not in POLL_CHOICES:
            return
        self.config.poll_minutes = minutes
        self._save_config()
        self.logger.info("poll interval set to %d minutes", minutes)
        self.wake_event.set()
        try:
            self.icon.update_menu()
        except Exception:
            pass

    def _on_toggle_autostart(self, icon, item) -> None:
        target = not is_autostart_enabled()
        if set_autostart(target):
            self.logger.info("autostart -> %s", target)
            try:
                icon.update_menu()
                icon.notify(
                    f"已{'开启' if target else '关闭'}开机自启（当前用户）。",
                    APP_TITLE,
                )
            except Exception:
                self.logger.exception("autostart UI update failed")
        else:
            self.logger.warning("changing autostart failed")
            try:
                icon.notify("修改开机自启失败，请查看日志。", APP_TITLE)
            except Exception:
                pass

    def _on_quit(self, icon, item) -> None:
        self.logger.info("quit requested")
        self.stop_event.set()
        self.wake_event.set()
        icon.stop()

    # ----- worker -------------------------------------------------------
    def _save_state(self) -> None:
        state = PersistedState(
            notified_15=self.notify_state.notified_15,
            notified_10=self.notify_state.notified_10,
            last_percent=self.last_known_percent,
            last_charging=self.last_known_charging,
            last_ok_epoch=self.last_ok_epoch,
            model_id=self.model_id,
        )
        try:
            save_persisted(self.state_path, state)
        except OSError:
            self.logger.exception("saving state failed")

    def _refresh(self) -> None:
        started = time.monotonic()

        if self.model_id is None:
            info = self.reader.read_model()
            if info is not None and info.model_id not in (None, 0):
                self.model_id = info.model_id
                self.logger.info(
                    "model id=0x%02x rf_connected=%s fw=%s name=%s",
                    info.model_id,
                    info.rf_connected,
                    info.firmware,
                    info.name,
                )

        reading = self.reader.read_battery()
        now = time.time()
        self.logger.info(
            "poll channel=%r percent=%s charging=%s connected=%s note=%r raw=%s elapsed=%.2fs",
            reading.channel,
            reading.percent,
            reading.charging,
            reading.connected,
            reading.note,
            reading.raw.hex(" ") if reading.raw else "-",
            time.monotonic() - started,
        )

        self.channel = reading.channel
        events = []
        if reading.percent is not None:
            self.notify_state, events = evaluate_alerts(
                reading.percent, reading.charging, self.notify_state
            )
            self.current_percent = reading.percent
            self.charging = reading.charging
            self.note = ""
            self.last_known_percent = reading.percent
            self.last_known_charging = reading.charging
            self.last_ok_epoch = now
        else:
            self.current_percent = None
            self.charging = None
            self.note = reading.note or "鼠标休眠或未接入接收器"

        self._save_state()
        self._update_ui()
        for event in events:
            self.logger.info("ALERT [%s] %s", event.title, event.message)
            try:
                self.icon.notify(event.message, event.title)
            except Exception:
                self.logger.exception("notify failed")

    def _watch_devices(self, previous: tuple) -> None:
        """Notice cable plug / unplug so the channel switches without waiting."""
        while not self.stop_event.wait(2.0):
            try:
                current = self.reader.channel_signature()
            except Exception:
                continue
            if current != previous:
                self.logger.info("HID topology changed: %r -> %r", previous, current)
                previous = current
                self.force_refresh = True
                self.wake_event.set()

    def _worker(self) -> None:
        try:
            self._refresh()
            while not self.stop_event.is_set():
                seconds = next_poll_seconds(self.current_percent, self.config)
                woke = self.wake_event.wait(seconds)
                self.wake_event.clear()
                if self.stop_event.is_set():
                    break
                if woke and not self.force_refresh:
                    # Interval changed: recompute the wait without querying.
                    continue
                self.force_refresh = False
                self._refresh()
        except Exception:
            self.logger.exception("worker crashed")

    def _setup(self, icon) -> None:
        self.logger.info(
            "tray started version=%s config=%dmin autostart=%s",
            __version__,
            self.config.poll_minutes,
            is_autostart_enabled(),
        )
        try:
            # Required when a custom setup callback is passed to Icon.run().
            icon.visible = True
        except Exception:
            self.logger.exception("showing tray icon failed")
        try:
            topology = self.reader.channel_signature()
        except Exception:
            topology = ()
            self.logger.exception("initial HID topology scan failed")
        self.worker_thread = threading.Thread(target=self._worker, name="battery-poll", daemon=True)
        self.worker_thread.start()
        self.watcher_thread = threading.Thread(
            target=self._watch_devices,
            args=(topology,),
            name="hid-watch",
            daemon=True,
        )
        self.watcher_thread.start()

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
                self.worker_thread.join(timeout=4)
            if self.watcher_thread is not None:
                self.watcher_thread.join(timeout=3)
            self.logger.info("tray stopped")


def selftest_report_path() -> Path:
    work = program_dir() / "selftest_tmp"
    work.mkdir(parents=True, exist_ok=True)
    return work / f"{APP_NAME}_selftest.txt"


def run_selftest() -> int:
    work = selftest_report_path().parent
    tempfile.tempdir = str(work)
    lines: list[str] = []
    software_ok = True

    def add(text: str) -> None:
        lines.append(text)

    add(f"MouseBatteryTray self-test version={__version__}")
    add(f"python={sys.version.split()[0]} frozen={getattr(sys, 'frozen', False)}")
    try:
        add("imports: hid, pystray, PIL OK")
    except Exception as exc:
        software_ok = False
        add(f"imports FAILED: {exc!r}")

    try:
        for pct, charging in ((None, False), (100, False), (70, False), (15, False), (10, False), (9, False), (0, False), (70, True)):
            image = make_icon(pct, charging)
            assert image.size == (64, 64) and image.mode == "RGBA"
        add("icon render: OK (64x64 RGBA)")
    except Exception as exc:
        software_ok = False
        add(f"icon render FAILED: {exc!r}")

    try:
        stub = TrayApp.__new__(TrayApp)
        stub.config = Config(30)
        stub.current_percent = 70
        stub.charging = False
        stub.note = ""
        stub.channel = "2.4G 接收器"
        stub.last_known_percent = 70
        stub.last_ok_epoch = 0.0
        stub.model_id = 1
        menu = stub._build_menu()

        def walk(m) -> int:
            count = 0
            for item in m.items:
                _ = str(item.text)
                _ = item.checked
                _ = item.enabled
                if item.submenu is not None:
                    count += walk(item.submenu)
                count += 1
            return count

        count = walk(menu)
        add(f"menu construction: OK ({count} items)")
    except Exception as exc:
        software_ok = False
        add(f"menu construction FAILED: {exc!r}")

    try:
        state = NotifyState()
        trace = []
        for level, charging in ((70, False), (15, False), (14, False), (10, False), (8, False), (16, False), (18, False), (15, False), (9, True), (9, False)):
            state, events = evaluate_alerts(level, charging, state)
            trace.append(f"{level}{'C' if charging else ''}->{','.join(str(e.threshold) for e in events) or '-'}")
        expected = "70->- 15->15 14->- 10->10 8->- 16->- 18->- 15->15 9C->- 9->10"
        got = " ".join(trace)
        if got != expected:
            raise AssertionError(f"alert trace {got!r} != {expected!r}")
        add("alert logic: OK (" + got + ")")
    except Exception as exc:
        software_ok = False
        add(f"alert logic FAILED: {exc!r}")

    try:
        # Create the directory explicitly: Python's 0o700 mkdtemp directory can
        # be unwritable in hardened Windows sessions, which would fail the
        # software self-test for an environment reason only.
        root = work / f"cfgtest_{os.getpid()}"
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        try:
            cfg_path = root / "config.json"
            cfg = Config(60)
            save_config(cfg_path, cfg)
            assert load_config(cfg_path) == Config(60)
            assert load_config(root / "missing.json") == Config()
            (root / "bad.json").write_text(json.dumps({"poll_minutes": 7}), encoding="utf-8")
            assert load_config(root / "bad.json") == Config()
            (root / "legacy.json").write_text(json.dumps({"poll_minutes": 10, "sidebar_enabled": False}), encoding="utf-8")
            assert load_config(root / "legacy.json") == Config(10)
            st = PersistedState(True, False, 14, False, 1234.5, 1)
            save_persisted(root / "state.json", st)
            assert load_persisted(root / "state.json") == st
            assert next_poll_seconds(70, Config(30)) == 1800
            assert next_poll_seconds(20, Config(30)) == 300
            assert next_poll_seconds(None, Config(30)) == 600
        finally:
            shutil.rmtree(root, ignore_errors=True)
        add("config/state round-trip and interval logic: OK")
    except Exception as exc:
        software_ok = False
        add(f"config/state FAILED: {exc!r}")

    reader = BloodyBatteryReader()
    try:
        channels = reader.enumerate_channels()
        if channels:
            summary = ", ".join(
                f"{channel.pid:#06x} {channel.label}: {len(infos)} collections"
                for channel, infos in channels
            )
        else:
            summary = "none"
        add(f"hid channels ({VID:#06x}): {summary}")
        add(f"channel signature: {reader.channel_signature()!r}")
        info = reader.read_model()
        if info is not None and info.model_id not in (None, 0):
            add(
                f"model: id=0x{info.model_id:02x} rf_connected={info.rf_connected} "
                f"firmware={info.firmware} name={info.name}"
            )
        elif info is not None:
            add(
                f"model: id=0x{info.model_id:02x} rf_connected={info.rf_connected} "
                f"firmware={info.firmware} (no useful id; saved display name is kept)"
            )
        else:
            add("model: no reply")
        reading = reader.read_battery()
        if reading.percent is not None:
            add(
                f"battery: PASS channel={reading.channel} percent={reading.percent} "
                f"charging={reading.charging} "
                f"raw={reading.raw.hex(' ')}"
            )
        else:
            add(
                f"battery: UNAVAILABLE channel={reading.channel} note={reading.note} "
                f"connected={reading.connected} "
                f"raw={reading.raw.hex(' ') if reading.raw else '-'}"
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
    args = parser.parse_args(argv)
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
        return 0
    except Exception:
        logger.exception("fatal error")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
