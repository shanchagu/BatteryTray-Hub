# BatteryTray Hub

一个托盘图标，统一显示鼠标、键盘和蓝牙耳机的电量，并为以后接入手柄预留了 Provider 接口。

**BatteryTray Hub v1.5.1** 内置统一的自动电量层：经典蓝牙 HFP、2.4G 接收器 HID、飞智 Xbox 模式手柄与可选 BLE GATT 都由同一个聚合器归并。旧版的鼠标、键盘、耳机型号 Provider 仍保留作协议参考和回滚，但不再重复注册。

> **2.4G 私有协议说明：** 2.4G 鼠标、键盘和手柄使用厂商私有电量协议，没有统一标准；未内置的型号需要自行添加对应的只读电量协议后才能读取，不保证自动支持。

原来的 `MouseBatteryTray`（鼠标）和 `KeyboardBatteryTray`（键盘）已并入本工具；它们的独立版仅保留作回滚、单独使用和协议参考，新安装无需再单独下载。

![托盘图标预览](docs/tray-icons-preview.png)

## 功能

- **唯一托盘入口，默认只盯最需要关注的设备**：
  - 平时只显示电量最低、且未在充电的设备；低电量会一直留在图标上。
  - 如果所有候选都在充电，才在充电设备里选电量最低的；同电量按发现顺序稳定选择，不闪。
  - 只有 1 台可接入设备时固定显示；没有可显示设备时显示 `--`。
  - 需要看全部设备时，可在菜单「显示模式」里切到「轮播全部设备」，轮播间隔可选 **15 秒 / 30 秒 / 60 秒 / 5 分钟（默认 30 秒）**。
- **自动发现与去重（v1.5.0）**：
  - 经典蓝牙按归一化 MAC 合并蓝牙主节点、A2DP / Hands-Free 节点和音频 Endpoint；HFP 电量只从实际携带 `DEVPKEY_Bluetooth_Battery` 的 Hands-Free AG 节点读取。
  - 2.4G 接收器按 PnP ContainerId / 完整 USB 实例路径分组，VID + PID + 实例路径作为稳定键；**两个同型号接收器插在不同 USB 口时仍各占一条记录**，同一接收器的多个 HID 集合不会重复出卡。
  - 同一 MAC 同时命中 HFP 缓存与 BLE 主动上报时只保留一条，BLE（High 置信度）优先；BLE 不可用时自动回退到 HFP（Medium）。
  - 只有当前连接且存在可用通道的设备才挂载；之前出现过、后来断开的设备保留名称和 `LastUpdatedUtc` 并置离线。
- **极简数字 + 底部状态条**：
  - 不再有顶部圆标、背景圆盘或外圈环；透明底上只有大号粗体数字和底部 2 px（24×24 下）进度条。
  - 设备身份用**正常状态条颜色**：蓝色＝鼠标、紫色＝键盘、青色＝耳机、橙色＝手柄、灰蓝＝其他。
  - ≤15%：数字和状态条**一起变琥珀黄**；≤10%：数字和状态条**一起变红**。
  - 充电中：状态条变亮蓝色（高亮，不做闪烁；闪烁需要持续重绘 HICON，违背图标缓存原则）。
  - 休眠保留旧读数：数字和状态条一起变灰。没有读数时显示灰色 `--`，只保留空轨道。
  - 状态条从左向右按百分比填充，剩余部分是暗轨道，一眼能扫出大概比例。
  - 不补前导零：9% 显示 `9`、85% 显示 `85`；`100%` 是唯一三位例外，会缩字适配而不是截断。
- **原生像素绘制，不再大图缩小**：
  - 启动托盘前启用 per-monitor-v2 DPI 感知，并通过 `GetSystemMetrics(SM_CXSMICON)` / `SM_CYSMICON` 取真实小图标物理像素；本机 150% 缩放下是 **24×24**，100% 是 16×16，200% 是 32×32。
  - 图标直接在 `16 / 24 / 32 ...` 像素网格上按整数坐标绘制数字和状态条，没有 128→24 的缩放，也没有预乘下采样。
  - 数字专用字体为 **Bahnschrift Bold Condensed**（DIN 风格，Windows 10 1709+ / 11 自带；可变字重 700、字宽 75%），按实际字形取最大字号；系统没有该字体时依次退到 Segoe UI Bold / Arial Bold。
  - 数字与状态条之间固定留 **2 个原生像素**；24×24 下状态条高 2 px，数字目标墨迹高度为 17 px。
- **Tooltip 列出全部设备明细**：
  - 例如 `鼠标: 85% | 键盘: 91% | 耳机: 9%`。
  - 休眠显示 `键盘: 91%（休眠）`，充电显示 `鼠标: 85%（充电中）`，离线显示 `手柄: 离线`。
  - Windows 托盘 `szTip` 上限 127 字符；短种类名使 5–6 台设备仍能完整显示，极端数量才会截断。
- **可选的轮播 / 暂停 / 固定**：
  - 默认模式：最低电量优先，单纯停留但不会自动切换。
  - 开启「轮播全部设备」后：只轮播当前已接入、且成功读到过电量的设备；新出现的低电量设备（≤15% 且不在充电）会立即插队，停留 `min(2 × 轮播间隔, 60 秒)`——普通档位是两倍间隔，5 分钟档位最多占屏 60 秒；同时按电量从低到高排在队首。
  - 低电抢占不会覆盖「固定显示」：固定某台设备后，即使另一台掉到 ≤15% 也不会被抢走；此时仍会通过数字/状态条变色、Tooltip 和低电通知提示。
  - 任意设备子菜单仍可「固定显示该设备」；轮播模式下可「暂停轮播」，恢复后先完整显示当前设备一个间隔再切换。
- **休眠与离线**：
  - 休眠时保留上次读数，图标灰色数字和状态条、菜单和 Tooltip 同步标注；超过 10 分钟仍无新电量就转为离线，移出候选。
  - 离线设备继续留在右键菜单中、置灰显示，底部「重新扫描设备」可立即重试；重新连上并读到电量后自动恢复。
  - 离线超过阈值后不会永久占着图标；不会再出现幽灵条目。
- **低电通知**：沿用旧工具的 15% / 10% 两档，各提醒一次，回充或恢复到 17% 以上才重新触发；充电中不提醒。
- **缓存图标**：只在「显示的设备 / 电量、充电或在线状态变化」时更新 `icon.icon`；相同图标（包括切换回之前那台设备）从 LRU 缓存复用，定时轮询、暂停、无变化时不会反复创建 HICON。缓存键还包含原生尺寸，DPI 变化会重绘。
- **HFP 蓝牙耳机**：读取 Windows 设置界面已经在用的那一个缓存，不另开蓝牙连接、不主动发 HFP 查询；Windows 显示 70% 时这里同步显示 70%。未连接的配对设备不会在启动时凭空出现，已有条目断开后不会拿旧缓存冒充当前电量。
- **HFP 不可用**：连接仍在但 Hands-Free AG 节点缺失、被禁用或属性缺失时，统一记录为“在线、电量未知”，界面显示 `--` 并给出 `HFP 不可用 / --`，不会回退到旧百分比。
- **2.4G HID**：自动枚举 HID 集合，用内置协议处理器匹配 VID/PID 与 UsagePage/Usage；纯键盘 Boot 集合不会误匹配。支持现有双飞燕 `1956:3031` / `1956:3065` 与凌豹 / Compx `3554:FA09` 的只读 Feature / Output 查询并解析 Input Report。
- **飞智 Xbox 模式手柄（v1.5.1）**：飞智 Direwolf 4 等在 2.4G 下会伪装成 `045E:028E` Xbox 360 手柄，HID 集合没有电量输出协议，也没有标准电量字段。Hub 会根据产品串和 `FLYDIGI_*` 实例识别并显示为在线手柄；电量从飞智空间站后台服务的只读命名管道 `\\.\pipe\fcs.sock` 获取。**没有安装/运行飞智空间站时，手柄仍会出现，但电量为 `--`，并提示缺少该服务**，不会把“有线供电”误报成百分比。
- **句柄被占用**：`ERROR_ACCESS_DENIED` 会写入日志，设备降级为“仅在线状态”，界面显示未知电量；校验数据到达后自动恢复。HID 句柄每次查询后都在 `finally` 中关闭，拔掉接收器即释放状态，不保留跨轮询句柄。
- **可选 BLE GATT**：默认不安装 BLE 依赖，也不主动连接任何设备；设置 `BATTERY_HUB_BLE=1` 并安装 `requirements-ble.txt` 后，才对广播 Battery Service `0x180F` 的设备临时连接并读取 `0x2A19`。
- **自动刷新节奏**：兜底轮询可选 **30 / 45 / 60 秒**；低电、休眠或离线设备使用 30 秒；设备接入后延迟 2 秒首读，避免握手未完成导致空读。应用每 2 秒检查一次拓扑签名，插拔 / 连接变化会触发立即刷新。
- **开机自启**：当前用户级 `HKCU\...\Run`，默认关闭，菜单内可勾选。

## 图标设计

| 区域 | 作用 | 规则 |
| --- | --- | --- |
| 大号数字 | 电量百分比 | Bahnschrift Bold Condensed；白色正常，≤15% 琥珀黄、≤10% 红、休眠灰；不补前导零 |
| 底部状态条 | 设备身份 + 电量比例 + 状态 | 正常：鼠标蓝 `#3B82F6` / 键盘紫 `#A855F7` / 耳机青 `#14B8A6` / 手柄橙 `#F97316`；≤15% 与数字一起变琥珀黄 `#FBBF24`；≤10% 一起变红 `#F87171`；充电亮蓝 `#38BDF8`；休眠灰 `#6B7280` |
| 空白 | 背景 | 透明，没有顶部圆标、没有背景圆盘、没有外圈环 |

- 状态条高度：`max(2, round(pixels × 0.10))`；24×24 下是 2 px，与数字之间固定留 2 px。
- 数字区域：最大宽度 `pixels − 2`，目标高度 `min(pixels − bar_h − 2, round(pixels × 0.70))`。
- 24×24 的典型墨迹：`85` 用 24 px 字号、墨迹 20×17 px；`9` 用 24 px 字号、墨迹 9×17 px；`100` 降到 20 px 字号、墨迹 21×14 px。数字字体均按实际字形拟合，不用固定 pt 值。

正常状态示例如下（24×24 原生像素放大 4 倍显示，未做平滑处理）：

- 鼠标 85%：白色数字 + 蓝色填充条
- 键盘 91%：白色数字 + 紫色填充条
- 耳机 76%：白色数字 + 青色填充条
- 手柄 88%：白色数字 + 橙色填充条
- 手柄 15%：琥珀黄数字 + 琥珀黄条
- 耳机 9%：红色数字 + 红色条
- 鼠标 70%：充电中，白色数字 + 亮蓝条
- 键盘 91%（休眠）：灰色数字 + 灰色条
- 无读数：灰色 `--` + 空轨道

## 布局与字体验证

24×24 下：状态条高 2 px、与数字间隔 2 px；数字可用区域高度 20 px，最大宽度 22 px。`85` 的墨迹是 20×17 px，左右各留 2 px、上方留 3 px、距状态条 2 px；`9` 是 9×17 px；`100` 是 21×14 px。

![Bahnschrift 与 Segoe UI Bold 对比](docs/tray-font-compare.png)

上图为同一套 24×24 参数、相同放大方式的字体验证：Bahnschrift Bold Condensed 的 `85` 用 24 px 字号、墨迹 20×17 px；静态 `segoeuib.ttf` 因字面更宽只能降到 19 px 字号、墨迹 22×13 px，`100` 更是降到 13 px 字号、墨迹 22×10 px。两条渲染都没有明显可变轴 hinting 崩坏；保留 Bahnschrift Bold Condensed，以换取小尺寸下更高的数字可读性。

## 右键菜单

```text
已识别 2 台 · 已接入 2 台
鼠标  ·  85%  ·  2.4G 接收器            ▸ 详情 / 固定显示 / 立即刷新
键盘  ·  休眠  ·  上次 91%              ▸ 详情 / 固定显示 / 立即刷新
手柄  ·  离线                            （灰显，不可点击）
────────────────────────
显示模式                              ▸ 最低电量优先 / 轮播全部设备
暂停轮播                                （仅轮播模式可用）
轮播间隔                              ▸ 15 秒 / 30 秒 / 60 秒 / 5 分钟（仅轮播模式可用）
固定显示                              ▸ 自动选择 / 鼠标 / 键盘 / 离线设备（灰显）
电量刷新间隔                          ▸ 30 / 45 / 60 秒
────────────────────────
重新扫描设备
开机自启（当前用户）
────────────────────────
退出
```

设备子菜单里会列出：设备名、在线状态和最后在线时间、电量、连接方式、充电状态、最后更新时间、休眠 / 离线原因。

## 统一设备电量（v1.5.0）

`tray_hub/battery/` 是新的设备层：通道提供器只负责发现和读取，`BatteryAggregator` 负责把同一物理设备的记录归并成一条。当前实测环境是 **Sony WH-CH520 + 双飞燕 `1956:3031` 接收器 + Compx `3554:FA09` 接收器**：WH-CH520 读到 70%，双飞燕鼠标读到 80%，键盘接收器存在但键盘休眠时显示离线；三台设备各有一条记录，没有按 PnP 节点重复。

### 通道一：经典蓝牙 HFP

- 读取 Windows 已缓存的 **HFP（Hands-Free Profile）** 电量：`Hands-Free AG` 节点的 `DEVPKEY_Bluetooth_Battery`（`{104EA319-6EE2-4701-BD47-8DDBF425BBE5}` 属性 2）。不建立蓝牙连接、不发 HFP 命令、不主动唤醒耳机。
- `WindowsBluetoothHfpReader` 枚举 PnP 节点和 `BluetoothFindFirstDevice` 的连接状态。先按 InstanceId / 接口路径正则提取 12 位 MAC；没有地址的音频 Endpoint 用相同 ContainerId 归到已有 MAC。**不按 FriendlyName 猜设备**。
- 每个 MAC 选择蓝牙主节点作为 `primary_node_id`，把实际带属性的 HFP AG 节点作为 `source_node_id`。同一 MAC 的多个 HFP 节点只输出一条；如果第一个节点没有属性，会继续查同组的其他 HFP 节点。
- 只有 `fConnected=True` 且类别为音频（Class of Device 主类 `0x04`，或有音频服务 / Endpoint 节点）的设备才会在本次运行首次挂载。手机（主类 `0x02`）即使暴露 AG 服务节点也不会被误列为耳机。配对但未连接的设备不会在启动时凭空出现。
- 断开后立即把 `BatteryPercent` 清空、`IsConnected=False`，保留名称和 `LastUpdatedUtc`；重新连接会再延迟首读。Hands-Free 节点消失 / 被禁用或属性缺失时，设备保持“在线、电量未知”，界面显示 `--` 与 `HFP 不可用 / --`，旧百分比会在 Hub 中被清除，不再回退。
- HFP 不提供充电位，耳机仍显示「充电状态未知」；低电通知照常参与。

协议依据：[Microsoft Bluetooth Accessory Guidelines](https://learn.microsoft.com/en-us/windows-hardware/design/accessory-guidelines/bluetooth-accessory-guidelines/microsoft_bluetooth_accessory_guidelines_version_1.0.pdf) 中 HFP 电量上报一节；属性键、主节点和 HFP AG 节点由本机实测确认。

### 通道二：BLE GATT（可选）

- 默认构建**不安装、不启用** BLE 依赖，避免无谓的主动连接和包体膨胀。
- 安装可选依赖并开启后：

  ```powershell
  .venv\Scripts\python.exe -m pip install -r requirements-ble.txt
  $env:BATTERY_HUB_BLE = "1"
  ```

- `BleBatteryProvider` 只处理广播里带 Battery Service `0x180F` 的设备，短暂连接后读取 Battery Level 特征 `0x2A19`。读成功映射为 High 置信度；同一 MAC 同时有 HFP 与 BLE 时由聚合器优先采用 BLE，BLE 失败则自动回退到 HFP。
- 当前 BLE 后端是 `bleak` 的主动读取，不是常驻通知订阅；它会临时占用设备连接。没有安装 `bleak` 时设置环境变量只会写一条警告，不影响 HFP / 2.4G 主路径。

### 通道三：2.4G 接收器 HID

- `Hid24GBatteryProvider` 用 `hid.enumerate()` 枚举 HID 集合，再由 Windows PnP 把每个集合对应到复合 USB 实例。**同一个接收器的命令 / 输入 / 键盘 Boot 集合只在组内配对，绝不按 VID/PID 全局取第一个。**
- `DeviceKey` 形如 `hid24g:<VID>:<PID>:<USB 实例路径>`，包含完整端口拓扑；`source_node_id` 是完整 HID DevicePath。两个同型号接收器插在不同口上键不同，因此不会合并；拔掉其中一个只让它离线。
- 协议处理器按 VID/PID 与 UsagePage/Usage 匹配：
  - 双飞燕 `1956:3031`：`FF02:0001` 写 Feature 状态查询，`FF01:0001` 读 `06 56 <percent> <charging>` 等 Input Report；`1956:3065` 有线节点缺协议集合时作为在线上报。
  - Compx / 凌豹 `3554:FA09`：校验 BY 布局后向 `FF02:0002` 发送 20 字节 `0x13` 查询，再解析 Input Report；`0` 视为休眠 / 未响应，不报 0%。
  - 飞智 Xbox 模式 `045E:028E`：仅当产品串含 `Flydigi` / `Direwolf`，或 USB 实例含 `FLYDIGI_*` 时匹配；不会接管普通 Xbox 360 手柄。详细通道见下一节。
  - 纯键盘 Boot 集合、厂商未提供电量协议的 HID 设备不会挂载。新协议在 `DEFAULT_HANDLERS` 里追加一个处理器即可，不需要改聚合器或菜单。
- 每次查询在 `finally` 中关闭全部句柄，轮询之间不保留句柄，因此拔插不会泄漏。`ERROR_ACCESS_DENIED` 会写日志并把设备降级为“在线、电量未知”，后续轮询继续尝试恢复。
- 设备接入或重新插入后先等 **2 秒**再首读；查询超时 / 键盘休眠记为离线，不把上次电量当作当前值。接入错误与读值变化日志都包含 `DeviceKey` 和完整 `SourceNodeId`。

### 飞智 Xbox 模式手柄（v1.5.1）

- **为什么不是普通 HID 电量**：Direwolf 4 的 2.4G 接收器把设备伪装成 `045E:028E` Xbox 360 手柄；HID 描述符只有标准按键 / 摇杆输入，没有任何 Output Report 或 Feature Report，`hidapi.write()` 会直接返回失败。厂商的 15 字节 `A5 10` 查询只能通过其特权驱动 / 后台服务完成，第三方用户态 HID 读不到。
- **Hub 的定位**：按上述身份规则把它识别为“手柄”；没有飞智空间站时仍然显示在线、电量未知 `--`，并提示“未检测到飞智空间站后台服务”。这样不会再出现整个手柄消失、看起来像“没搜到”的情况。
- **电量来源**：飞智空间站后台服务 `SpaceStationService.exe` 的命名管道 `\\.\pipe\fcs.sock`。`tray_hub/battery/flydigi.py` 每次采样临时连接，只发送 `GetConnectedDevices`（cmd `4097`），读取设备列表里的 `battery` 档位；不发送 `Init`、配置或写入命令，连接用完立即关闭。
- **精度**：服务只给档位（Direwolf 4 为 0–5），按 20% 步进换算；`0` 档可能表示休眠 / 未充电，按“电量未知”处理，不报 0%。置信度标为 Medium。连接方式为有线时显示充电中，2.4G / 蓝牙时显示未充电。
- **前提与冲突**：本机必须安装并运行飞智空间站后台服务；只开 Hub 不会安装厂商服务。若空间站 App 独占管道，Hub 会提示先退出 App（后台服务仍可运行），下一轮自动重试。纯蓝牙模式则仍由 Windows 蓝牙电量通道处理，与这个 2.4G 通道互不影响。
- 协议参考：[wutong233/flydigi-battery](https://github.com/wutong233/flydigi-battery)、[xzy-nine/device-battery-lib](https://github.com/xzy-nine/device-battery-lib)；Direwolf 4 的 XInput 旧协议背景见 [Fangkainakecong/flydigi_direwolf_4_for_linux](https://github.com/Fangkainakecong/flydigi_direwolf_4_for_linux)。

### 调度与仲裁

- 每个通道内部同时负责三层节奏：拓扑变化后延迟首读、支持 USB 插入 / 连接变化触发立即刷新、已连接设备每 **30–60 秒**兜底读取，默认 45 秒。Hub 会读取 Provider 的 `next_due()` 并按更早的时间唤醒。
- 稳定键：经典蓝牙与 BLE 共用 `bluetooth:<归一化 MAC>`；2.4G 用 `hid24g:<VID>:<PID>:<USB 实例路径>`。蓝牙记录对外仍沿用 `headset:<MAC>` 的 Hub ID，以保留旧的固定显示和提醒状态；2.4G 使用新的 `battery:hid24g:...` ID。
- 右侧菜单「电量刷新间隔」现在表示兜底轮询，可选 30 / 45 / 60 秒；旧配置里的 `poll_minutes` 不再按分钟解释，升级后使用 45 秒默认值。
- 设备连接但暂时没有可用读数时，`UnifiedDeviceBattery.IsConnected=True`、`BatteryPercent=None`；Hub 显示在线、`--` 与原因，并且不参与轮播和低电告警。彻底断开或 HID 查询失效时为离线。

诊断探针：`tools/probe_unified_battery.py` 打印聚合后的统一记录及 `primary_node_id` / `source_node_id`；`tools/probe_flydigi_service.py` 直接打印 `fcs.sock` 返回的设备与档位（未安装服务时给出明确原因）；旧的 `tools/probe_bluetooth_battery.py` 仍可用于对照 Windows HFP 原始节点。

## 安装与使用

从 [Releases](https://github.com/shanchagu/OVO/releases/download/v1.8.0/BatteryTrayHub-v1.5.1-win64.zip) 下载 `BatteryTrayHub-v1.5.1-win64.zip`，解压后运行 `BatteryTrayHub.exe`，托盘即出现一个图标。

旧版 `MouseBatteryTray` / `KeyboardBatteryTray` 仍保留在仓库里，方便回滚。**Hub 不会自动关闭旧程序**；要只留下一个图标，请先在旧托盘菜单里退出旧版，并取消旧版的开机自启，再运行 Hub 并勾选 Hub 的开机自启。

运行时数据默认写在程序旁的 `data/`（不可写时退到 `%LOCALAPPDATA%\BatteryTrayHubData`），里面有 `config.json`、`state.json` 和 `logs/app.log`。首次启动或旧配置升级后，`rotation_enabled` 默认是 `false`，即最低电量优先；旧的 3 / 4 / 5 秒轮播配置会回落到新的默认 30 秒。电量兜底间隔从 `poll_minutes` 改为 `poll_seconds`（默认 45 秒），旧分钟值不会被误当成秒。

## 仓库位置

```text
devices/tray-hub/
├── battery_tray_hub.py        # 入口脚本
├── build.ps1                  # PyInstaller 打包
├── requirements.txt
├── requirements-ble.txt       # 可选 BLE（bleak）；默认不安装
├── tray_hub/
│   ├── models.py              # Device / DeviceObservation / 状态判定
│   ├── scheduler.py           # 最低电量优先、轮播、暂停、固定、低电插队（纯逻辑）
│   ├── hub.py                 # 轮询总管、状态机、设置、提醒
│   ├── state.py               # 配置、持久化、低电阈值与刷新间隔
│   ├── menu.py                # 菜单和全设备 Tooltip 渲染
│   ├── icons.py               # 原生像素数字+状态条、Bahnschrift 字体与 LRU 缓存
│   ├── app.py                 # 托盘循环、单实例、自启、自检
│   └── battery/
│       ├── models.py          # UnifiedDeviceBattery / BatteryTransport / Confidence
│       ├── aggregator.py      # 同键归并、BLE/HFP 冲突裁决、异常隔离
│       ├── provider.py        # 对旧 Hub 的 Provider 适配、可选 BLE 注册
│       ├── bluetooth_hfp.py   # PnP/HFP 自动发现与缓存读取
│       ├── hid_24g.py         # HID 枚举、协议处理器、接收器隔离
│       ├── flydigi.py         # 飞智空间站 fcs.sock 只读客户端（Xbox 模式手柄）
│       ├── ble.py             # 可选 GATT 0x180F / 0x2A19 通道
│       └── windows_pnp.py     # SetupAPI/ConfigManager 只读拓扑
├── providers/
│   ├── base.py                # Hub 的 Provider 协议
│   ├── mouse.py               # 旧版鼠标协议（保留作参考）
│   ├── keyboard.py            # 旧版键盘协议（保留作参考）
│   ├── headset.py             # 旧版 HFP 采集器（保留作回滚对照）
│   └── __init__.py            # 默认只注册 unified 门面
├── tests/                     # 199 项单元、协议、拓扑、去重与图标测试
├── tools/make_assets.py、probe_bluetooth_battery.py、probe_unified_battery.py、probe_flydigi_service.py、probe_pnp_topology.py
├── assets/app_icon.ico
└── docs/tray-icons-preview.png、tray-font-compare.png
```

## 统一数据模型

Provider 只返回最简的 `DeviceObservation`：

```python
DeviceObservation(
    id, name, kind, percent, charging, transport, present, note, online_only
)
```

Hub 把它整理成 UI 使用的 `Device`：

```python
Device(
    id, name, kind, percent, charging, transport, updated_at,
    status, last_seen, note
)
```

- `id`：稳定且全局唯一的设备 ID，建议带 Provider 前缀，例如 `mouse:a4tech-1956`。
- `kind`：`mouse / keyboard / headset / gamepad / other`，决定正常状态条颜色和中文称呼。
- `percent / charging`：最近一次成功读到的电量与充电状态；`charging=None` 表示协议无法判断。
- `transport`：`2.4G 接收器 / USB 有线 / 蓝牙` 等，仅用于显示。
- `updated_at`：最近一次成功读到电量的时间。
- `last_seen`：最近一次确认设备在线的电量读数时间；设备休眠时**不会**被刷新，否则幽灵条目永远不会过期。
- `status`：`online / sleeping / offline`。
  - `online`：本次轮询拿到了电量，或被统一层确认为“在线但电量未知”（`percent=None, online_only=True`，界面显示 `--` 并清掉旧值）；
  - `sleeping`：采集器能看到接收器 / 设备，但本次没拿到电量，保留上次读数；
  - `offline`：设备 / 接收器不存在，或休眠超过 10 分钟，或采集器异常。

默认显示选择规则：所有「已接入且至少读到过一次电量」的设备里，优先选未充电的；这些设备中取 `percent` 最小的。若全部充电，则在充电设备中取最小。`charging=True` 不参与 `low` 告急排序；`sleeping` 的旧读数仍可被选中，但它用灰色数字和灰色条标记为陈旧的最后读数。

统一层的记录定义在 `tray_hub/battery/models.py`：

```python
UnifiedDeviceBattery(
    device_key, display_name, transport, battery_percent, confidence,
    is_connected, last_updated_utc, source_node_id, device_kind,
    charging, note, primary_node_id, adapter_id
)
```

- `transport`：`BluetoothHfp / BluetoothBle / Dongle24G`，表示当前生效通道。
- `confidence`：BLE 主动读取 / HID 协议为 `High`，Windows HFP 缓存为 `Medium`，无当前读数时为 `Low`。冲突时先比较是否有当前百分比，再按置信度、时间排序。
- `is_connected`：设备当前是否连接；连接但没有可用读数时百分比为 `None`。适配到旧 Hub 时会标记 `online_only`，不会显示旧值。
- `last_updated_utc`：最近一次成功电量/心跳时间，断开后保留；`source_node_id`：实际提供数据的 HFP PnP InstanceId、BLE 特征来源，或完整 HID DevicePath。
- `primary_node_id`：蓝牙展示 / 状态主节点；2.4G 为空。`adapter_id`：从经典蓝牙实例路径提取的本机适配器标识。

## 加一个新 Provider

以手柄为例，在 `providers/gamepad.py` 里写一个类，不需要改菜单、调度或托盘代码：

```python
from providers.base import ProviderInfo
from tray_hub.models import DeviceKind, DeviceObservation


class GamepadProvider:
    id = "gamepad"
    info = ProviderInfo(id, "无线手柄")

    def poll(self, now: float) -> list[DeviceObservation]:
        # 只做只读查询；把接收器 / 设备枚举结果转成 Observation。
        return [
            DeviceObservation(
                id="gamepad:aa-bb-cc-dd",
                name="我的手柄",
                kind=DeviceKind.GAMEPAD,
                percent=88,
                charging=None,
                transport="2.4G 接收器",
                present=True,
                note="",
            )
        ]

    def topology_signature(self) -> tuple[object, ...]:
        # 插拔 / 配对变化时返回不同的值即可，Hub 会立即重扫。
        return (("gamepad", "aa-bb-cc-dd"),)
```

新设备如果属于统一层的可自动发现来源（例如新的 HFP/BLE 设备），不需要新增 Provider；默认门面 `UnifiedBatteryProvider` 会处理。只有完全独立的设备协议族，才在 `providers/__init__.py` 的 `default_providers()` 里追加旧式 Provider：

```python
return [UnifiedBatteryProvider(), GamepadProvider()]
```

2.4G HID 新协议优先在 `tray_hub/battery/hid_24g.py` 实现 `HidProtocolHandler`（`match / source_path / read`），加入 `DEFAULT_HANDLERS`；这样会自动获得按接收器路径分组、延迟首读、45 秒兜底、断开清理和日志。不要改旧 `MouseProvider` / `KeyboardProvider` 来注册新通道，它们不再由默认入口实例化。

要点：

- 一个 Provider 可以返回多台设备；`id` 必须稳定，否则固定显示和提醒状态会对不上。统一层中设备 ID 由 `device_key` 推导；经典蓝牙 / BLE 共用 `headset:<MAC>`，2.4G 使用 `battery:hid24g:...`。
- 新 `kind` 需要扩展 `DeviceKind` 与 `icons.py` 的状态条配色表；现有 `DeviceKind` 已包含耳机和手柄。
- 设备休眠时返回 `present=True, percent=None`，不要报 0%；
- 接收器拔掉时返回 `present=False`；
- 不要主动唤醒设备或写任何固件 / 灯效设置，只发只读电量查询；
- `poll(now)` 要自己处理后端异常并尽量返回结果；Hub 会隔离抛出的异常，但那次轮询会把该 Provider 的设备标为离线。

## 开发与构建

```powershell
cd devices/tray-hub
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe battery_tray_hub.py --selftest
battery_tray_hub.py --version
powershell -ExecutionPolicy Bypass -File build.ps1
```

`build.ps1` 会把图标和预览重新生成到 `assets/`、`docs/`，产物在 `dist/BatteryTrayHub/BatteryTrayHub.exe`。所有 `dist/ build/ .venv/ data/ selftest_tmp/ __pycache__/` 都被 `.gitignore` 排除。

## 当前支持矩阵

| 设备 | 接收器 / 接口 | 电量协议 | 充电状态 | 休眠行为 |
| --- | --- | --- | --- | --- |
| 双飞燕鼠标 | `1956:3031` 2.4G；`1956:3065` USB 有线 | `FF02:0001` 写 + `FF01:0001` 读，`06 56 <percent> <charging>` | 有 | 接收器存在但鼠标休眠 / 超时 → 离线、当前值清空；接入 / 重新插入延迟 2 秒首读 |
| 凌豹 / Compx 键盘 | `3554:FA09` 2.4G | `FF02:0002` 报告 `0x13`、命令 `0x4A`（只读 BY） | 未知（无已证实充电位） | 0% 视为未响应 → 离线，不报 0%；接入 / 重新插入延迟 2 秒首读 |
| 蓝牙耳机（WH-CH520 实测） | Windows Classic Bluetooth，音频主类 + `Hands-Free AG` 节点 | HFP 电量缓存 `DEVPKEY_Bluetooth_Battery`；只读，不发 HFP 查询 | 未知 | 断开即离线，不采用残留缓存；属性缺失 / HFP 节点消失时在线显示 `--`；接入延迟 2 秒首读 |
| 飞智 Direwolf 4 等（Xbox 模式） | `045E:028E` 2.4G 接收器；USB 实例 / 产品串含 Flydigi | 飞智空间站后台服务 `fcs.sock` 的只读设备列表，0–5 档 / 20% 步进 | 有线推断为充电中，2.4G / 蓝牙未充电 | 服务不可用 / 管道被占用时在线显示 `--`；0 档视为未知；不直接写 HID |
| BLE 外设（可选） | GATT Battery Service `0x180F` / Level `0x2A19` | 主动读取，High 置信度；需 `bleak` 与 `BATTERY_HUB_BLE=1` | 未知 | 不再广播或读取失败 → 离线；默认构建不启用 |

协议来源和设备限制见 [设备支持矩阵](../../docs/device-support.md) 与旧工具 README。

## 已知边界

- 设备身份只靠状态条颜色；低电时状态条按告警色覆盖、充电时按亮蓝色覆盖，这是有意让状态优先于设备色。菜单和 Tooltip 始终显示设备名称。
- 充电中若同时低于 15%，数字仍按低电显示琥珀黄/红，状态条则显示亮蓝充电色；这样能同时看出「在充」和「偏低」。
- 不做闪烁动画：亮蓝色高亮已能表达充电，并避免为动画持续重绘 HICON。
- Windows 原生托盘菜单没有逐项自定义颜色的能力；菜单里的「标灰」是用禁用项实现的，离线设备因此不能再从该行点「立即刷新」，请用底部「重新扫描设备」。
- 键盘的 BY 协议不提供已证实的充电位，所以键盘只显示「充电状态未知」，不会出现充电条；充电中也不会触发低电提醒。
- 蓝牙耳机只读取 Windows HFP 缓存，充电状态未知，数值更新上限取决于 Windows 何时收到耳机电量。`DEVPKEY_Bluetooth_Battery` 在断开后可能继续保留旧值，因此 Provider 会把未连接的已知耳机判为离线。连接中属性长期保持同一值时，Windows 没有暴露“缓存写入时间”，Hub 无法区分真实稳定电量与停止更新的缓存；HFP 节点消失、属性缺失和断开则能立即识别。
- BLE 通道是可选主动读取，不是常驻 Notification；只处理广播里明确带 `0x180F` 的设备，部分不在广播中列出 Battery Service 的 BLE 设备不会被发现。默认包不包含 `bleak`，因此发布包开箱只启用 HFP 与 2.4G HID。
- 2.4G HID 仍是协议处理器模式，不是“任意无线接收器魔法识别”：只有已实现处理器且匹配 VID/PID + Usage 的接收器会挂载；未知厂商需要补只读协议。当前附带双飞燕与 Compx 两款。
- 飞智 Direwolf 4 的 2.4G XInput 模式只有标准 Xbox 手柄 HID 输入，HID 渠道读不到电量；发布包不会自动安装厂商服务。未安装 / 未运行飞智空间站时，手柄会显示“在线、电量未知”，安装后无需重启 Hub 即可在下一轮恢复为档位百分比（20% 步进）。空间站 App 独占 `fcs.sock` 时也只会降级为未知，不会误报。
- Tooltip 受 Windows `szTip` 的 127 字符限制；设备极多时末尾会被截断，这是系统限制。
- `100%` 会以三位数字显示并自动缩小字号；其余电量直接显示整数（如 `9`、`85`）。
- 统一层中的双飞燕鼠标默认显示「双飞燕无线鼠标」，不再调用旧独立工具的型号查询；协议和电量读取不变。旧 `MouseProvider` 的型号名映射仍保留作参考。
- 只有 Windows 支持托盘运行；其他系统可以运行纯逻辑单元测试，`main()` 会直接返回 2。

## 许可

MIT，见仓库根目录 [LICENSE](../../LICENSE)。
