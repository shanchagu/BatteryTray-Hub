"""All user-visible tray text and the pystray menu renderer."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

import pystray

from .models import Device, DeviceStatus, is_rotatable, is_urgent
from .scheduler import ROTATION_CHOICES
from .state import POLL_CHOICES


def fmt_time(epoch: float | None) -> str:
    return time.strftime("%H:%M", time.localtime(epoch)) if epoch else "--:--"


def charging_text(charging: bool | None) -> str:
    if charging is True:
        return "充电中"
    if charging is False:
        return "未充电"
    return "充电状态未知"


def status_text(device: Device) -> str:
    if device.status is DeviceStatus.ONLINE:
        return "在线"
    if device.status is DeviceStatus.SLEEPING:
        return "休眠"
    return "离线"


def device_menu_title(device: Device) -> str:
    """One concise, top-level branch per recognized device."""
    label = device.kind.label
    percent = f"{device.percent}%" if device.percent is not None else "电量未知"
    if device.status is DeviceStatus.ONLINE:
        parts = [label, percent]
        if is_urgent(device):
            parts.append("低电")
        if device.charging is True:
            parts.append("充电中")
        if device.transport:
            parts.append(device.transport)
        return "  ·  ".join(parts)
    if device.status is DeviceStatus.SLEEPING:
        if device.percent is not None:
            return f"{label}  ·  休眠  ·  上次 {percent}"
        return f"{label}  ·  休眠  ·  等待电量"
    if device.percent is not None:
        return f"{label}  ·  离线  ·  上次 {percent}"
    return f"{label}  ·  离线"


def device_detail_lines(device: Device) -> list[str]:
    if device.status is DeviceStatus.SLEEPING and device.last_seen:
        status = f"休眠（最后在线 {fmt_time(device.last_seen)}）"
    elif device.status is DeviceStatus.OFFLINE and device.last_seen:
        status = f"离线（最后在线 {fmt_time(device.last_seen)}）"
    else:
        status = status_text(device)
    lines = [
        f"设备：{device.name}",
        f"状态：{status}",
        f"电量：{f'{device.percent}%' if device.percent is not None else '未知'}",
        f"连接：{device.transport or '未知'}",
        f"充电：{charging_text(device.charging)}",
        f"更新：{fmt_time(device.updated_at) if device.updated_at else '尚无电量读数'}",
    ]
    if device.note:
        lines.append(f"提示：{device.note}")
    return lines


def tooltip_text(hub: object) -> str:
    """Short hover summary (Windows tray tooltips are capped at 127 chars)."""
    current = hub.current_device()  # type: ignore[attr-defined]
    active = hub.active_count()  # type: ignore[attr-defined]
    pinned = hub.scheduler.pinned_device  # type: ignore[attr-defined]
    paused = hub.config.rotation_paused  # type: ignore[attr-defined]

    if current is None:
        if pinned is not None:
            device = hub.get_device(pinned)  # type: ignore[attr-defined]
            label = device.kind.label if device else "设备"
            text = f"固定：{label}（当前离线）"
        elif active == 0:
            text = "当前：暂无在线设备"
        else:
            text = "当前：无读数设备"
    else:
        label = current.kind.label
        percent = f"{current.percent}%" if current.percent is not None else "--"
        marker = ""
        if current.status is DeviceStatus.SLEEPING:
            marker = "（休眠，上次读数）"
        elif current.charging is True:
            marker = "（充电中）"
        elif is_urgent(current):
            marker = "（低电）"
        prefix = "固定" if pinned is not None else "当前"
        text = f"{prefix}：{label} {percent}{marker}"
    text += f"｜共 {active} 台已接入"
    if paused:
        text += "｜轮播已暂停"
    return text[:127]


def menu_summary(devices: list[Device], active_count: int) -> str:
    if not devices:
        return "尚未识别到设备"
    if active_count == 0:
        return f"已识别 {len(devices)} 台 · 暂无在线设备"
    return f"已识别 {len(devices)} 台 · 已接入 {active_count} 台"


def menu_signature(hub: object, autostart_enabled: bool) -> tuple[object, ...]:
    """Only rebuild the native menu when this signature changes."""
    devices = hub.snapshot()  # type: ignore[attr-defined]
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
        )
        for d in devices
    )
    return (
        device_sig,
        hub.active_count(),  # type: ignore[attr-defined]
        hub.scheduler.pinned_device,  # type: ignore[attr-defined]
        config.rotation_paused,
        config.rotation_seconds,
        config.poll_minutes,
        autostart_enabled,
    )


@dataclass(frozen=True)
class MenuActions:
    """UI-side callbacks; menu.py never touches the registry or worker events."""

    toggle_pause: Callable[[], None]
    set_rotation_seconds: Callable[[int], None]
    set_pinned: Callable[[str | None], None]
    refresh_device: Callable[[str], None]
    rescan: Callable[[], None]
    set_poll_minutes: Callable[[int], None]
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
    devices: list[Device] = hub.snapshot()  # type: ignore[attr-defined]
    config = hub.config  # type: ignore[attr-defined]
    pinned = hub.scheduler.pinned_device  # type: ignore[attr-defined]
    active_count = hub.active_count()  # type: ignore[attr-defined]

    root: list[pystray.MenuItem] = [
        pystray.MenuItem(menu_summary(devices, active_count), None, enabled=False)
    ]

    for device in devices:
        title = device_menu_title(device)
        if device.status is DeviceStatus.OFFLINE:
            # Native Windows menus only expose "grey" through disabled items;
            # the bottom "重新扫描设备" action is how offline entries come back.
            root.append(pystray.MenuItem(title, None, enabled=False))
            continue

        detail_items: list[pystray.MenuItem] = [
            pystray.MenuItem(line, None, enabled=False)
            for line in device_detail_lines(device)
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
    root.append(
        pystray.MenuItem(
            "暂停轮播",
            _action(actions.toggle_pause),
            checked=_checked(bool(config.rotation_paused)),
        )
    )
    root.append(
        pystray.MenuItem(
            "轮播间隔",
            pystray.Menu(
                *[
                    pystray.MenuItem(
                        f"{seconds} 秒",
                        _action(actions.set_rotation_seconds, seconds),
                        checked=_checked(config.rotation_seconds == seconds),
                        radio=True,
                    )
                    for seconds in ROTATION_CHOICES
                ]
            ),
        )
    )
    pin_items = [
        pystray.MenuItem(
            "自动轮播",
            _action(actions.set_pinned, None),
            checked=_checked(pinned is None),
            radio=True,
        )
    ]
    for device in devices:
        pin_items.append(
            pystray.MenuItem(
                device_menu_title(device),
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
                        f"{minutes} 分钟",
                        _action(actions.set_poll_minutes, minutes),
                        checked=_checked(config.poll_minutes == minutes),
                        radio=True,
                    )
                    for minutes in POLL_CHOICES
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
            "开机自启（当前用户）",
            _action(actions.toggle_autostart),
            checked=_checked(autostart_enabled),
        )
    )
    root.append(pystray.Menu.SEPARATOR)
    root.append(pystray.MenuItem("退出", _action(actions.quit)))
    return pystray.Menu(*root)
