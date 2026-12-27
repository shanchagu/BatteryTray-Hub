# 鼠标电量托盘（MouseBatteryTray）v1.3.0（已并入 BatteryTray Hub）

> [!IMPORTANT]
> **本工具已并入 [BatteryTray Hub（当前 v1.4.0）](../tray-hub/README.md)。** 新用户请直接使用 Hub：一个托盘同时管理鼠标、键盘和蓝牙耳机，并为以后接入手柄预留了接口。Hub 的鼠标电量读取已内置本工具的协议与适配逻辑（`devices/tray-hub/providers/mouse.py`）；本目录仅保留为旧版独立工具、回滚入口和协议参考。旧版独立安装包仍可在 [v1.4.0 Release](https://github.com/shanchagu/OVO/releases/tag/v1.4.0) 找到，新安装不再推荐单独使用它。

不启动 Bloody「无线鼠标电竞助手」，也能在 Windows 任务栏托盘直接看到无线鼠标电量。托盘图标是**透明底的大号白色数字**（接近系统自带数字的观感），底部有一条约 2px 的状态色条；没有底色块，也没有额外文字。

![托盘图标状态预览](docs/tray-icons-preview.png)

<sub>从左到右：正常 70%（绿色条）、偏低 15%（橙色条）、告急 9%（红色条）、充电中 70%（蓝色条）、休眠 / 未连接（灰色 `--`，无彩色填充）、100%（绿色条）。这是由实际渲染函数放大的预览。</sub>

当前设备：**双飞燕 RM65 Ultra 轻量化**。2.4G 接收器为 `VID 0x1956 / PID 0x3031`，USB 有线/充电节点为 `VID 0x1956 / PID 0x3065`（Windows 产品串 `Wired Gaming Mouse`，制造商 `PIXART`）。两种节点都使用社区逆向的 `FF02:0001 / FF01:0001` 电量协议（该协议也在 Bloody R72/R73/R76/R77 系列上验证过）。**v1.3.0 起两个节点都会被识别，插线时优先读取有线节点。**

## 安装与运行

- 从 [Releases](https://github.com/shanchagu/OVO/releases) 下载 `MouseBatteryTray-v1.3.0-win64.zip`，解压到任意普通文件夹（桌面、`%LOCALAPPDATA%\Programs` 等），双击 `MouseBatteryTray.exe` 即可。
- 不需要官方驱动，单独运行即可工作。
- 开机自启**默认没有开启**。需要的话，托盘图标右键 → 勾选「开机自启（当前用户）」。

## 托盘图标与右键菜单

- 左键单击托盘图标：立即刷新一次（立即探测当前通道，不必等插拔监听）。
- 右键菜单：
  - 顶部两行：当前电量 / 充电状态 / 型号 / 通道（`2.4G 接收器` 或 `USB 有线`）/ 最后更新时间。
  - **立即刷新**、**刷新间隔**（10 / 15 / 30 / 60 分钟，默认 30 分钟）。
  - **低电（≤20%）时自动改为每 5 分钟**（固定策略）。
  - **开机自启（当前用户）**：只写当前用户的 `HKCU\...\Run`，不需要管理员权限。
  - **退出**。
- 状态通过底部细色条表达：>15% 绿色；11–15% 橙色；≤10% 红色；充电中蓝色；休眠、未连接或完全找不到受支持节点时没有彩色填充，数字显示灰色 `--`。数字本身保持白色（未知时为灰色），不抢系统自带数字的观感。
- 如果展开后看不到托盘图标，点任务栏右下角 `^` 展开隐藏图标，或在「设置 → 个性化 → 任务栏 → 其他系统托盘图标」里把 MouseBatteryTray 设为显示。

### 有线 / 充电通道（v1.3.0）

本机插上能传输数据的 USB 线后，HID 树发生的是**节点替换**，不是原来的接收器改名：

- `1956:3031` 2.4G 接收器：7 个 HID 集合全部消失（`hid.enumerate` 返回 0）。
- `1956:3065` USB 有线鼠标：出现 7 个 HID 集合，其中包含和接收器同名的 `FF00:0001`、`FF01:0001`、`FF02:0001` 厂商集合。
- 另一只 A4Tech 鼠标 `09DA:72FB` 始终作为独立设备存在，只有标准按键/厂商页 `FF33`，没有 `FF01/FF02`，不属于本工具支持的通道。

v1.3.0 的匹配与回退规则：

1. **通道白名单**：`1956:3031`（2.4G 接收器）和 `1956:3065`（USB 有线）都纳入枚举；不再只查 `3031`。
2. **优先当前活跃通道**：只要 `3065` 存在，就只查询 `3065` 的命令/输入集合，不再轮询 `3031` 接收器。插线时 `3031` 本来也已被 Windows 移除。
3. **有线使用同一套 0x80 / 0xFF 协议**：本机 `3065` 对状态查询返回 `06 56 <percent> <charging>`；实测 `06 56 55 01` 为 85% 充电中，随后随充电升到 90%、95%。
4. **有线节点存在但不响应协议时的回退**：如果 `3065` 只有标准 HID 集合、或查询一直没有电量帧，不再报「未找到接收器」，而是在右键菜单/托盘提示显示 **“USB 有线连接中（充电中）”**，并保留 `state.json` 里的上次电量（菜单第二行和提示里显示“上次 65%”之类），同时暂停接收器轮询。这个分支只影响文案和读取，不会写坏 `state.json` 的成功读数。
5. **插拔自动切换**：后台每 2 秒做一次轻量 HID 拓扑指纹检查（只看支持节点的路径），发现新插入、拔出或实例变化就立刻唤醒轮询；拔线切回 2.4G 后无需等 30/60 分钟的下一次定时查询。菜单行还会显示当前通道，方便一眼区分两套节点。
6. **查询失败不误报找不到节点**：设备打开失败会保留“设备访问失败”原因；只有两个受支持节点都不存在时才显示“未找到接收器或 USB 有线鼠标”。

### 4K / 高缩放下的右键菜单（v1.2.1 修复）

之前去掉侧边栏功能时，也把程序的 DPI 感知声明一起删掉了。这样进程会被 Windows 当成 DPI-unaware，150% 缩放屏幕上的原生右键菜单会被系统整体位图放大，所以在 2160p 屏幕上看起来发糊。

现在 `app/main.py` 会在创建任何窗口之前调用 `enable_dpi_awareness()`（依次尝试 `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)`、`SetProcessDpiAwareness(2)`、`SetProcessDPIAware()` 兜底），让 Windows 按当前显示器 DPI 原生绘制菜单和字体，不再拉伸位图。启动日志会记录：

```
dpi: awareness=per-monitor system_dpi=144
```

本机在 150% 缩放下实测：调用前 `awareness=unaware system_dpi=96`，调用后 `awareness=per-monitor system_dpi=144`。

### 电量查询频率

| 场景 | 查询频率 |
|---|---|
| 正常电量（>20%） | 启动时一次，之后按菜单设定，默认每 30 分钟 |
| 电量 ≤20% | 自动缩短为每 5 分钟（即使菜单设的是 30 分钟） |
| 休眠 / 未接上 / 找不到受支持节点 | 最多每 10 分钟重试一次（不会连续刷接口） |
| 插线 / 拔线 / 节点实例变化 | 2 秒内发现并立即查询当前通道 |
| 手动左键 | 立即查询；如果双击触发两次，两次都会是同一个读数的无害查询 |

鼠标自身休眠时可能不回答，图标和托盘提示会保留上次读数，下一次定时查询或手动刷新时自动恢复。插线读取的是当前活跃的 `3065` 节点；只要它存在，接收器不会被轮询。

### 低电提醒

- 只在**未充电**且电量首次降到 **15% 或以下**时提醒一次，降到 **10% 或以下**时再提醒一次。
- 不会每次轮询都弹；两个阈值只各提醒一次。
- 电量回升到 17% 以上，或充电时超过 15%，才会重新进入下一轮提醒状态。
- 提醒状态写在 `data\state.json`，重启程序不会重复弹。
- 充电时底部色条变蓝、托盘提示显示「充电中」，不弹低电提醒。
- 提醒走 Windows 通知区气泡/通知；如果开启了「专注助手/请勿打扰」，通知可能被系统收起。

本工具不会改鼠标设置、灯光或固件，只发送只读电量查询（状态查询和型号查询）。

## 本机验证记录（2026-12-27）

- **v1.2.2 的插线表现**：16:28:34 还读到 `06 56 41 00 ...` = 65%（2.4G 接收器，未充电）；16:31:03 / 16:31:05 / 16:31:12 连续三次 `connected=False note='未找到接收器'`，`state.json` 仍保留 65%。当时的白名单只有 `1956:3031`，所以插线替换出的 `1956:3065` 被整个过滤掉。
- **插线后的 HID 枚举（16:35）**：`hid.enumerate(0x1956, 0x3031)` = 0 个集合；`hid.enumerate(0x1956, 0x3065)` = 7 个集合，`FF01:0001` 和 `FF02:0001` 齐全，产品串为 `Wired Gaming Mouse`。`09DA:72FB` 是另一只鼠标，6 个集合，不含 `FF01/FF02`。
- **有线协议实测**：向 `3065` 的 `FF02:0001` 发送只读 `0x80` 状态查询，`FF01:0001` 依次收到 `06 56 55 01 ...`（85%、充电中）、`06 87 ...`、`06 81 ...`、`06 58 01 ...`（DOCK active）；后续升到 90%、95%，`charging=True` 始终一致。接收器那套 `FF02/FF01` 协议在有线节点上确实可用，因此启用“已有线优先”的分支，而不是仅显示充电占位。
- **2.4G 正常模式（插线前）**：`1956:3031` 有 7 个 HID 集合，`FF02:0001`（写）与 `FF01:0001`（读）齐全；电量帧 `06 56 46 00 00 00 00 00` = 70%，`charging=False`；与官方软件截图一致。
- **型号查询**：接收器回复 `model_id=0x01`、`rf_connected=True`、固件 `0107`。`0x80` 回复里的 `0x01` 只是共享平台 ID，不能唯一区分零售型号；Windows 产品串也只是 `Wired Gaming Mouse`，制造商为 `PIXART`。有线节点回复 `model_id=0x00`（无有效型号信息），v1.3.0 不会用 0 覆盖已保存的显示名。
- **v1.3.0 行为**：20 项单元测试通过（通道优先级、有线无响应回退、不误报接收器、拓扑签名变化、插拔监听唤醒、状态机/配置/文案检查）；源码与安装版 `--selftest` 均 `SOFTWARE RESULT: PASS`，安装版实测 `battery: PASS channel=USB 有线 percent=95 charging=True`，启动日志 `tray started version=1.3.0`、`poll channel='USB 有线' percent=95 charging=True`。
- **真实拔线复测（16:46，用户现场操作）**：16:46:10 仍为 `channel='USB 有线' percent=100 charging=True`；16:46:13 日志出现 `HID topology changed: <有线 3065> -> ()`（有线节点消失）；16:46:17 出现 `() -> <接收器 3031>`；16:46:18 自动完成 `poll channel='2.4G 接收器' percent=100 charging=False ... raw=06 56 64 00 ...`。即拔线后没有等待 60 分钟的定时查询，监听线程自动完成“有线 → 接收器”的切换，用户确认“可以正常刷新了”。插线时接收器从设备树消失、拔线后重新出现，两个方向均已实测。
- **DPI 诊断**：调用前 `awareness=unaware system_dpi=96`，调用 `enable_dpi_awareness()` 后 `awareness=per-monitor system_dpi=144`。
- **测试时官方「无线鼠标电竞助手」没有在运行**，仍能读到数据。

## 数据与文件

程序旁（或程序目录不可写时的回退位置）有一个 `data` 目录：

- `data\config.json`：刷新间隔 `poll_minutes`；没有该文件时默认 30 分钟。旧版多出来的配置键会被忽略。
- `data\state.json`：最近一次成功读到的 `last_percent` / `last_charging` / `last_ok_epoch`、型号 ID，以及是否已提醒过 15/10。插线但协议没有电量回复时，成功读数继续保留在这里，供“上次 xx%”显示；通道名不写入状态文件。
- `data\logs\app.log`：运行日志，最多保留约 256 KB × 2。v1.3.0 的每行 `poll` 会带 `channel='USB 有线'` 或 `channel='2.4G 接收器'`，并记录 `HID topology changed: ...` 的插拔事件。
- `data\tmp`：pystray 生成临时图标文件的目录。本机系统临时目录在普通启动方式下不可用，所以固定放到这里。

## 自检

```powershell
& "$env:LOCALAPPDATA\Programs\MouseBatteryTray\MouseBatteryTray.exe" --selftest
```

窗口版 exe 没有控制台输出，自检结果写到：

`%LOCALAPPDATA%\Programs\MouseBatteryTray\selftest_tmp\MouseBatteryTray_selftest.txt`

退出码 0 表示软件自检通过；自检会打印当前枚举到的节点（`hid channels ...`）和拓扑签名。`battery: UNAVAILABLE` 表示当时鼠标没应答（休眠/未连接），不是软件失败。若托盘正在运行，自检的硬件查询可能和定时轮询短暂重叠；正常情况下会显示当前通道。

## 卸载

1. 托盘图标右键 → 取消「开机自启（当前用户）」（如果勾过）→ 退出。
2. 删除整个程序文件夹（例如 `%LOCALAPPDATA%\Programs\MouseBatteryTray`）即可；配置、状态、日志都在里面。

## 限制

- 只支持 `1956:3031` 2.4G 接收器和 `1956:3065` USB 有线节点（本机是双飞燕 RM65 Ultra 轻量化的两种模式；该协议也在 Bloody R72/R73/R76/R77 系列上验证过）。其他 PID（例如另一只 A4Tech 鼠标 `09DA:72FB`）不会被读取，会显示找不到受支持节点；需要另外确认协议后再加白名单。
- 有些多模固件插线后只暴露标准 HID 或独立充电端点，不响应接收器那套 `0xFF` 查询。本机 `3065` 实测是响应的；若以后某个固件不响应，v1.3.0 会显示“USB 有线连接中（充电中）”并保留上次电量，但不会从该端点算出真实充电百分比。
- 不会在鼠标休眠时主动唤醒鼠标；只按上述频率尝试查询。
- 没有做签名，首次运行可能触发 SmartScreen 提示；本机已从本地安装目录运行，不需要联网。
- 便携文件夹移动位置后，已勾选的开机自启会失效，需要在新位置重新勾选一次。
- 官方软件可以同时保留（需要改键/DPI 时用）；本工具不依赖它，但只读电量，不替代官方配置功能。

## 开发与重新构建

```powershell
# 在 devices/mouse-tray/ 目录下
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe mouse_battery_tray.py --selftest
powershell -ExecutionPolicy Bypass -File build.ps1
```

- 入口：`mouse_battery_tray.py`；核心代码在 `app\`：
  - `battery.py`：两个 HID 通道的枚举/优先级、有线回退、HID 读取与拓扑签名；
  - `state.py`：提醒 / 轮询 / 配置；
  - `icons.py`：托盘图标（透明底大数字 + 底部状态色条）；
  - `main.py`：托盘、菜单、插拔监听线程（`hid-watch`）、进程联动、**DPI 感知声明**。
- 协议探针：`tools\probe_battery.py`（打印两个 PID 的全部 HID 路径与接口属性，再对当前活跃通道打印原始帧）；`tools\make_assets.py` 生成应用图标和托盘预览图。
- 测试：`tests\test_battery.py`（8 项通道/回退测试）、`tests\test_state.py`（6 项状态/配置测试）、`tests\test_ui_copy.py`（4 项文案区分测试）、`tests\test_watcher.py`（2 项插拔监听测试）。`test_state.py` 与自检里的临时目录改为显式创建，避免受限 Windows 会话里 Python `mkdtemp` 的 0o700 目录不可写。
- 输出为 PyInstaller **onedir**（`dist\MouseBatteryTray\`，约 35 MB）；没有做单文件版，因为单文件版每次启动要解压到系统临时目录，本机已确认这条路径不稳定。分发走 Releases 附件 `MouseBatteryTray-v1.3.0-win64.zip`，解压到普通文件夹再运行；`dist/` 只在本机生成，已被 `.gitignore` 排除。
## 协议来源与致谢

- [Wireless-Device-Battery-Monitor PR #4559](https://github.com/krisgfx9/Wireless-Device-Battery-Monitor/pull/4559)：Bloody R72/R73/R76/R77 系列 `FF02:0001` / `FF01:0001` 只读电量协议；PR 说明在 Bloody R72 Ultra + `1956:3031` + Windows 11 上实测与官方软件一致。
- [myfinder-device-battery PR #1994](https://github.com/wushuai0802/myfinder-device-battery/pull/1994)：另一份基于 USBPcap 抓包、与官方软件对照的协议说明。

本项目仅发送只读状态查询，协议说明来自社区公开资料。
