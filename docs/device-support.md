# 设备支持与非内置边界

| 通道 / 设备 | 版本 | 电量来源 | 是否内置厂商协议 | 无数据 / 降级行为 |
| --- | --- | --- | --- | --- |
| BatteryTray Hub | v2.0.2 | HFP、可选 BLE、通用 HID 规则引擎 | **否（2.4G 私有协议全部外置）** | 无匹配 Profile 或读取失败时显示「已连接（无电量协议）」；未识别 HID 默认隐藏 |
| 经典蓝牙耳机（WH-CH520 实测） | v1.4.0 起 | Windows HFP 缓存 `DEVPKEY_Bluetooth_Battery` | 是（HFP 属于 Windows 标准缓存） | 断开即离线；属性缺失时在线显示「已连接（无电量协议）」 |
| BLE GATT 外设 | v1.5.0 起，默认关闭 | 可选 `bleak` 读取 `0x180F` / `0x2A19` | 是（GATT 标准服务） | 不再广播 / 读取失败 → 离线；默认包不启用 |
| 2.4G 鼠标、键盘、手柄 | v2.0.0 起外置 | 外部 `profiles/*.json` 规则 | **否** | 未匹配 → `Connected / null / NoProfile`；匹配但读取失败 / 越界 / 拒绝访问 → `Unsupported` |

## 2.4G HID 引擎的职责

- 枚举 HID 集合，按 PnP ContainerId / 完整 USB 实例路径分组；同接收器的多个集合只出卡一次，同型号不同接收器不会串台。
- 同一 ContainerId **或**同一父 USB 复合节点下的多个 Collection 会合并为一个物理组；主列表默认隐藏无 Profile 且无法推断为鼠标 / 键盘 / 耳机 / 手柄的节点，可用菜单「显示未识别设备」查看。菜单统计直接按最终渲染列表计「已识别」和已连接数量。
- 按外部 Profile 打开目标 Usage，执行 Feature / Output 查询，读取 Input / Feature Report，应用 Report ID、签名、offset、mask、scale、合法区间。
- 延迟 2 秒首读、已匹配设备 45 秒兜底、拔掉清空当前值、短生命周期句柄在 `finally` 中释放。
- 不包含任何厂商 VID/PID、报告布局、校验算法或解析分支。
- 列表去重与持久化使用 LogicalKey：2.4G 优先有效序列号，否则 VID+PID+DeviceRole；完整 USB 实例路径只作 SessionKey。换口时同 LogicalKey 的新在线会话接管旧离线记录；只有同 LogicalKey 的多个会话同时在线才并存。离线历史默认 24 小时 TTL，并可从右键菜单手动移除。

## 外部 Profile

规则文件放在程序旁 `profiles/`（或 `BATTERY_HUB_PROFILES`），JSON 对象或对象数组。启动和手动刷新时加载；单文件 / 单规则解析失败只跳过该项。字段与模板见 [profiles/README.md](../devices/tray-hub/profiles/README.md)。

最小模板（全部是占位值）：

```json
{
  "id": "my-2g-mouse",
  "name": "我的 2.4G 鼠标",
  "kind": "mouse",
  "vid": "0x1234",
  "pid": "0x5678",
  "usagePage": "0xFF00",
  "usage": "0x0001",
  "reportId": 0,
  "reportType": "input",
  "offset": 2,
  "mask": 255,
  "scale": 1,
  "min": 0,
  "max": 100
}
```

只支持明文 Feature / Input Report 的字节提取。加密包、动态挑战、需要厂商驱动或本地服务的数据，使用 [外部桥接 Provider](../devices/tray-hub/bridges/README.md)，不在 HID 规则引擎支持范围内。

## 状态契约

| 情况 | `ConnectionState` | `BatteryPercent` | `StatusReason` | UI |
| --- | --- | --- | --- | --- |
| 读到合法电量 | `Connected` | 0–100 | `Ok` | 正常电量 |
| 未匹配 Profile | `Connected` | `null` | `NoProfile` | 已连接（无电量协议） |
| Profile 读取失败 / 越界 / 拒绝访问 | `Connected` | `null` | `Unsupported` | 已连接（无电量协议），详情显示原因 |
| 拔出 / 断开 | `Disconnected` | `null` | `Disconnected` | 离线 |

默认显示「已连接（无电量协议）」是设计内的边界，不是 Bug。旧版内置的 2.4G 厂商适配和独立鼠标 / 键盘托盘源码已从当前仓库移除；历史安装包仍可从旧 Releases 获取，仅作回滚。
