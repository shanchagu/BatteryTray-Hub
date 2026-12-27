"""All user-visible tray text and the pystray menu renderer."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

import pystray

from .models import Device, DeviceStatus, is_connected, is_rotatable, is_urgent
from .scheduler import ROTATION_CHOICES, ROTATION_LABELS
from .state import POLL_CHOICES

NO_BATTERY_PROTOCOL_TEXT = "已连接（无电量协议）"
NO_BATTERY_PROTOCOL_REASONS = {"NoProfile", "Unsupported"}
USB_WIRED_TEXT = "USB 有线"
USB_UNKNOWN_TEXT = "USB HID（有线/接收器未知）"


def has_no_battery_protocol(device: Device) -> bool:
    return (
        device.status is DeviceStatus.ONLINE
        and device.percent is None
        and device.status_reason in NO_BATTERY_PROTOCOL_REASONS
    )


def visible_devices(hub: object) -> list[Device]:
    devices: list[Device] = hub.snapshot()  # type: ignore[attr-defined]
    if getattr(hub.config, "show_unrecognized_hid", False):  # type: ignore[attr-defined]
        return devices
    return [device for device in devices if device.recognized]


def fmt_time(epoch: float | None) -> str:
    return time.strftime("%H:%M", time.localtime(epoch)) if epoch else "--:--"


def charging_text(charging: bool | None) -> str:
    if charging is True:
        return "充电中"
    if charging is False:
        return "未充电"
    return "充电状态未知"


def poll_interval_label(seconds: int) -> str:
    if seconds <= 60:
        return f"{seconds} 秒"
    if seconds % 3600 == 0:
        return f"{seconds // 3600} 小时"
    return f"{seconds // 60} 分钟"


def status_text(device: Device) -> str:
    if device.status is DeviceStatus.ONLINE:
        return "在线"
    if device.status is DeviceStatus.SLEEPING:
        return "休眠"
    return "离线"


def transport_text(
    device: Device, show_unknown_usb_transport: bool = False
) -> str:
    if (
        show_unknown_usb_transport
        and device.transport == USB_WIRED_TEXT
    ):
        return USB_UNKNOWN_TEXT
    return device.transport or "未知"


def device_menu_title(
    device: Device, show_unknown_usb_transport: bool = False
) -> str:
    """One concise, top-level branch per recognized device."""
    label = device.kind.label
    percent = f"{device.percent}%" if device.percent is not None else "电量未知"
    if device.status is DeviceStatus.ONLINE:
        if has_no_battery_protocol(device):
            return f"{label}  ·  {NO_BATTERY_PROTOCOL_TEXT}"
        parts = [label, percent]
        if is_urgent(device):
            parts.append("低电")
        if device.charging is True:
            parts.append("充电中")
        if device.transport:
            parts.append(
                transport_text(device, show_unknown_usb_transport)
            )
        return "  ·  ".join(parts)
    if device.status is DeviceStatus.SLEEPING:
        if device.percent is not None:
            return f"{label}  ·  休眠  ·  上次 {percent}"
        return f"{label}  ·  休眠  ·  等待电量"
    if device.percent is not None:
        return f"{label}  ·  离线  ·  上次 {percent}"
    return f"{label}  ·  离线"


def device_detail_lines(
    device: Device, show_unknown_usb_transport: bool = False
) -> list[str]:
    if has_no_battery_protocol(device):
        status = NO_BATTERY_PROTOCOL_TEXT
    elif device.status is DeviceStatus.SLEEPING and device.last_seen:
        status = f"休眠（最后在线 {fmt_time(device.last_seen)}）"
    elif device.status is DeviceStatus.OFFLINE and device.last_seen:
        status = f"离线（最后在线 {fmt_time(device.last_seen)}）"
    else:
        status = status_text(device)
    lines = [
        f"设备：{device.name}",
        f"状态：{status}",
        f"电量：{f'{device.percent}%' if device.percent is not None else '未知'}",
        f"连接：{transport_text(device, show_unknown_usb_transport)}",
        f"充电：{charging_text(device.charging)}",
        f"更新：{fmt_time(device.updated_at) if device.updated_at else '尚无电量读数'}",
    ]
    if device.note:
        lines.append(f"提示：{device.note}")
    return lines


def tooltip_text(hub: object) -> str:
    """Full per-device hover detail, e.g. ``鼠标: 85% | 键盘: 91% | 耳机: 9%``.

    The Windows tray tooltip is capped at 127 characters.  The compact kind
    labels keep five or six devices inside that limit; only a pathological
    number of devices can hit the final truncation.
    """
    devices: list[Device] = visible_devices(hub)
    if not devices:
        return "暂无设备"
    parts: list[str] = []
    for device in devices:
        if device.status is DeviceStatus.OFFLINE:
            detail = "离线"
        elif device.status is DeviceStatus.SLEEPING:
            detail = "休眠" if device.percent is None else f"{device.percent}%（休眠）"
        else:
            if has_no_battery_protocol(device):
                detail = NO_BATTERY_PROTOCOL_TEXT
            else:
                detail = f"{device.percent}%" if device.percent is not None else "--"
            if device.charging is True:
                detail += "（充电中）"
        parts.append(f"{device.kind.label}: {detail}")
    return " | ".join(parts)[:127]


def menu_summary(devices: list[Device], connected_count: int) -> str:
    if not devices:
        return "尚未识别到设备"
    if connected_count == 0:
        return f"已识别 {len(devices)} 台 · 暂无在线设备"
    return f"已识别 {len(devices)} 台 · 已接入 {connected_count} 台"


def menu_signature(hub: object, autostart_enabled: bool) -> tuple[object, ...]:
    """Only rebuild the native menu when this signature changes."""
    devices = visible_devices(hub)
    config = hub.config  # type: ignore[attr-defined]
    device_sig = tuple(
        (
            d.id,
            d.name,
            d.kind.value,
            d.status.value,
            d.percent,
            d.charging,
            d.transport,
            d.updated_at,
            d.last_seen,
            d.note,
            d.status_reason,
            d.recognized,
        )
        for d in devices
    )
    return (
        device_sig,
        sum(1 for device in devices if is_connected(device)),
        hub.scheduler.pinned_device,  # type: ignore[attr-defined]
        config.rotation_paused,
        config.rotation_enabled,
        config.rotation_seconds,
        config.poll_seconds,
        config.show_unrecognized_hid,
        config.show_unknown_usb_transport,
        autostart_enabled,
    )


@dataclass(frozen=True)
class MenuActions:
    """UI-side callbacks; menu.py never touches the registry or worker events."""

    toggle_pause: Callable[[], None]
    set_rotation_enabled: Callable[[bool], None]
    set_rotation_seconds: Callable[[int], None]
    set_pinned: Callable[[str | None], None]
    refresh_device: Callable[[str], None]
    remove_device: Callable[[str], None]
    rescan: Callable[[], None]
    set_poll_seconds: Callable[[int], None]
    toggle_show_unrecognized: Callable[[], None]
    toggle_show_unknown_usb_transport: Callable[[], None]
    toggle_autostart: Callable[[], None]
    quit: Callable[[], None]


def _action(callback: Callable[..., None], *args: object) -> Callable[[object, object], None]:
    def run(icon: object, item: object) -> None:
        callback(*args)

    return run


def _checked(value: bool) -> Callable[[object], bool]:
    """pystray requires a callable, not a plain bool, for checked=..."""

    def check(item: object) -> bool:
        return value

    return check


def build_menu(
    hub: object,
    actions: MenuActions,
    *,
    autostart_enabled: bool,
) -> pystray.Menu:
    """Build one complete menu snapshot.  Reassign it when state changes."""
    devices: list[Device] = visible_devices(hub)
    config = hub.config  # type: ignore[attr-defined]
    pinned = hub.scheduler.pinned_device  # type: ignore[attr-defined]
    connected_count = sum(1 for device in devices if is_connected(device))

    root: list[pystray.MenuItem] = [
        pystray.MenuItem(menu_summary(devices, connected_count), None, enabled=False)
    ]

    for device in devices:
        title = device_menu_title(
            device, bool(config.show_unknown_usb_transport)
        )
        if device.status is DeviceStatus.OFFLINE:
            offline_items = [
                pystray.MenuItem(line, None, enabled=False)
                for line in device_detail_lines(
                    device, bool(config.show_unknown_usb_transport)
                )
            ]
            offline_items.append(pystray.Menu.SEPARATOR)
            offline_items.append(
                pystray.MenuItem(
                    "移除离线记录",
                    _action(actions.remove_device, device.id),
                )
            )
            root.append(pystray.MenuItem(title, pystray.Menu(*offline_items)))
            continue

        detail_items: list[pystray.MenuItem] = [
            pystray.MenuItem(line, None, enabled=False)
            for line in device_detail_lines(
                device, bool(config.show_unknown_usb_transport)
            )
        ]
        detail_items.append(pystray.Menu.SEPARATOR)
        rotatable = is_rotatable(device)
        detail_items.append(
            pystray.MenuItem(
                "固定显示该设备",
                _action(actions.set_pinned, device.id),
                checked=_checked(pinned == device.id),
                enabled=rotatable,
            )
        )
        detail_items.append(
            pystray.MenuItem(
                "立即刷新",
                _action(actions.refresh_device, device.id),
            )
        )
        root.append(pystray.MenuItem(title, pystray.Menu(*detail_items)))

    root.append(pystray.Menu.SEPARATOR)
    rotation_enabled = bool(config.rotation_enabled)
    root.append(
        pystray.MenuItem(
            "显示模式",
            pystray.Menu(
                pystray.MenuItem(
                    "最低电量优先",
                    _action(actions.set_rotation_enabled, False),
                    checked=_checked(not rotation_enabled),
                    radio=True,
                ),
                pystray.MenuItem(
                    "轮播全部设备",
                    _action(actions.set_rotation_enabled, True),
                    checked=_checked(rotation_enabled),
                    radio=True,
                ),
            ),
        )
    )
    root.append(
        pystray.MenuItem(
            "暂停轮播",
            _action(actions.toggle_pause),
            checked=_checked(bool(config.rotation_paused)),
            enabled=rotation_enabled,
        )
    )
    root.append(
        pystray.MenuItem(
            "轮播间隔",
            pystray.Menu(
                *[
                    pystray.MenuItem(
                        ROTATION_LABELS[seconds],
                        _action(actions.set_rotation_seconds, seconds),
                        checked=_checked(config.rotation_seconds == seconds),
                        radio=True,
                    )
                    for seconds in ROTATION_CHOICES
                ]
            ),
            enabled=rotation_enabled,
        )
    )
    pin_items = [
        pystray.MenuItem(
            "自动选择",
            _action(actions.set_pinned, None),
            checked=_checked(pinned is None),
            radio=True,
        )
    ]
    for device in devices:
        pin_items.append(
            pystray.MenuItem(
                device_menu_title(
                    device, bool(config.show_unknown_usb_transport)
                ),
                _action(actions.set_pinned, device.id),
                checked=_checked(pinned == device.id),
                enabled=is_rotatable(device) or pinned == device.id,
                radio=True,
            )
        )
    root.append(pystray.MenuItem("固定显示", pystray.Menu(*pin_items)))
    root.append(
        pystray.MenuItem(
            "电量刷新间隔",
            pystray.Menu(
                *[
                    pystray.MenuItem(
                        poll_interval_label(seconds),
                        _action(actions.set_poll_seconds, seconds),
                        checked=_checked(config.poll_seconds == seconds),
                        radio=True,
                    )
                    for seconds in POLL_CHOICES
                ]
            ),
        )
    )
    root.append(pystray.Menu.SEPARATOR)
    root.append(
        pystray.MenuItem(
            "重新扫描设备",
            _action(actions.rescan),
            default=True,
        )
    )
    root.append(
        pystray.MenuItem(
            "显示未识别设备",
            _action(actions.toggle_show_unrecognized),
            checked=_checked(bool(config.show_unrecognized_hid)),
        )
    )
    root.append(
        pystray.MenuItem(
            "显示 USB 未知连接",
            _action(actions.toggle_show_unknown_usb_transport),
            checked=_checked(bool(config.show_unknown_usb_transport)),
        )
    )
    root.append(
        pystray.MenuItem(
            "开机自启（当前用户）",
            _action(actions.toggle_autostart),
            checked=_checked(autostart_enabled),
        )
    )
    root.append(pystray.Menu.SEPARATOR)
    root.append(pystray.MenuItem("退出", _action(actions.quit)))
    return pystray.Menu(*root)
