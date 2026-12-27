# 外部 2.4G HID Profile

Hub 核心不内置任何厂商 2.4G 电量协议。这里只提供通用 HID 枚举、设备分组、延迟首读、轮询、句柄释放和 Profile 读写引擎；具体 VID/PID、报告格式和电量字节由本目录中的 JSON 规则描述。

把规则保存为 `profiles/<任意名称>.json`。启动时和右键「重新扫描设备 / 立即刷新」时加载；文件或规则解析失败只跳过该条并在日志记录，不会影响其他规则。可用环境变量 `BATTERY_HUB_PROFILES` 指向别的绝对目录。

## 最小模板

下面是一个可直接复制的占位模板，**不是任何真实设备的协议**；把值替换成从自己的 HID 抓包 / 厂商文档得到的参数即可。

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

## 字段契约

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | 否 | Profile 唯一标识，默认使用文件名 |
| `name` | 否 | Hub 展示名称，默认使用 `id` |
| `kind` | 否 | `mouse` / `keyboard` / `gamepad` / `headset` / `other` |
| `transport` | 否 | 连接方式元数据：`2.4g` / `wired` / `bluetooth`；只影响展示，不参与电量解析 |
| `vid` / `pid` | 是 | USB 十六进制或十进制整数 |
| `usagePage` / `usage` | 是 | 承载电量报告的目标 HID Usage（十六进制或十进制） |
| `reportId` | 是 | HID Report ID，`0` 表示没有 Report ID |
| `reportType` | 是 | `input` 或 `feature` |
| `offset` | 是 | 从 0 开始的字节偏移 |
| `mask` | 是 | 1–255；取 `report[offset] & mask` |
| `scale` | 是 | 大于 0；计算 `round((byte & mask) * scale)` |
| `min` / `max` | 否 | 合法百分比区间，默认 `0..100`；越界视为读取失败 |

计算出的值必须落在 `min..max`（且为 0–100）才会被接受。对于 Input Report，没有有效值或超时后输出 `Connected / BatteryPercent=null / StatusReason=Unsupported`；完全未匹配规则时输出 `Connected / null / NoProfile`。两种无电量情况在 UI 都显示「已连接（无电量协议）」。

`vid` / `pid` 与 `usagePage` / `usage` 必须在同一个子 HID 接口上同时匹配。父 USB 节点聚合出的所有子接口都会被保留并逐个检查；不要只按父节点 VID/PID 或另一个接口的 Usage 来判断。`query` 的 Usage 可以在同一物理接收器的另一子接口上（例如 Feature 查询与 Input 电量分属不同 Collection）。

同一物理接收器只生成一条记录，合并后的角色由全部子接口统一决定。角色相关的 Profile 请明确填写 `kind`（`mouse` / `keyboard` / `gamepad` / `headset`）；它只会挂到对应角色的记录上，错误角色的规则不会接管该接收器。未填写 `kind`（默认 `other`）的规则仍可匹配，但在有明确设备的接收器上建议显式填写角色。

连接方式按固定顺序判定：`bus_type=2` 或路径含 `BTHENUM` → 蓝牙 HID；Profile 显式 `"transport": "2.4g"` → 2.4G 接收器；产品名含 `2.4G` 或 `Wireless Receiver` → 2.4G 接收器；其余 USB HID 默认显示 USB 有线（菜单可选显示“USB HID（有线/接收器未知）”）。2.4G 接收器可能把产品名报告为 `Wired ...`，这时应在本机 Profile 中显式写 `transport` 覆盖。厂商规则请只放在本机被 `.gitignore` 排除的 `profiles/*.json` 中，不要提交到仓库或打进公开 Release。

## 可选字段

- `signature`：报告开头必须匹配的十六进制字节前缀，例如 `"06 56"`，用于区分电量报告和同一 Input 通道的其他通知。
- `reportLength`：Feature Report 读取的最大长度，默认 `64`。
- `query`：需要先发送查询再读报告时填写。`usagePage` / `usage` 默认沿用顶层值；`reportType` 为 `feature` 或 `output`；`reportId` 默认 `0`；`data` 是完整十六进制帧（包括厂商需要的校验字节）。

```json
"signature": "06 56",
"query": {
  "usagePage": "0xFF01",
  "usage": "0x0001",
  "reportType": "feature",
  "reportId": 0,
  "data": "AA BB CC"
}
```

仅支持明文 Input / Feature Report 的字节提取。加密包、需要动态校验、需要厂商驱动或本地服务的数据不在 HID 规则引擎范围内；可改用 `bridges/` 的外部桥接 Provider，或提交自己的外部 Profile 规则包。规则引擎不发送写设置、灯效或固件命令。
