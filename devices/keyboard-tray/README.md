# 键盘电量托盘（KeyboardBatteryTray）v1.0.0（已并入 BatteryTray Hub）

> [!IMPORTANT]
> **本工具已并入 [BatteryTray Hub（当前 v1.4.0）](../tray-hub/README.md)。** 新用户请直接使用 Hub：一个托盘同时管理鼠标、键盘和蓝牙耳机，并为以后接入手柄预留了接口。Hub 的键盘电量读取已内置本工具的 BY 协议与适配逻辑（`devices/tray-hub/providers/keyboard.py`）；本目录仅保留为旧版独立工具、回滚入口和协议参考。旧版独立安装包仍可在 [v1.4.0 Release](https://github.com/shanchagu/OVO/releases/tag/v1.4.0) 找到，新安装不再推荐单独使用它。

不启动官方键盘驱动/控制软件，也能在 Windows 任务栏托盘直接看到 2.4G 无线键盘电量。托盘图标是**透明底的大号白色数字**，底部有一条约 2px 的状态色条。

![托盘图标状态预览](docs/tray-icons-preview.png)

当前设备：**凌豹 2.4G 无线键盘**（内核/固件与狼蛛 AULA 同源）。2.4G 接收器为 Compx **`VID 0x3554 / PID 0xFA09`**（Windows 产品串 `2.4G Wireless Receiver`，制造商 `Compx`）。同一接收器也被狼蛛（AULA F75/F87/F99 等）、迈从（MCHOSE）、新盟、LEOBOG、RK 等品牌的多款键盘共用，因此本工具按 **VID/PID + HID 集合** 识别，不猜品牌、不写死型号。

## 安装与运行

- 从 [Releases](https://github.com/shanchagu/OVO/releases) 下载 `KeyboardBatteryTray-v1.0.0-win64.zip`，解压到任意普通文件夹（桌面、`%LOCALAPPDATA%\Programs` 等），双击 `KeyboardBatteryTray.exe` 即可。
- 不需要官方驱动，单独运行即可工作。
- 开机自启**默认没有开启**。需要的话，托盘图标右键 → 勾选「开机自启（当前用户）」。
- 仓库中本工具的源码位于 `devices/keyboard-tray/`，与鼠标电量托盘 `devices/mouse-tray/` 同级；`requirements.txt` 与 `build.ps1` 都在本目录内，独立于鼠标工具。

## 实测状态（2026-12-27）

- **BY 电量通道实测可用**：键盘唤醒后发送只读帧 `13 4A 01 00 … 5E`，接收器回复 `13 4A 01 00 02 5B 01 … BC`，解析为 **91%**（标准答案：byte[5]=0x5B=91）。
- 键盘休眠时接收器不回包（不是 0%）；按任意键唤醒后下一次查询即可恢复。休眠期间托盘保留并显示“上次 91%”。
- 该接收器还有一个 Feature Report `0x06` 的备用读数（本机读数为 100%），但社区（myfinder-device-battery #224）后续用耗电对照确认**该字段不会随电量变化、不可靠**，并已停用。本工具**不使用**这个字段，避免显示虚假的 100%。

## 托盘图标与右键菜单

- 左键单击托盘图标：立即刷新一次。
- 右键菜单：
  - 顶部两行：
    - 第一行：`键盘电量：91%（充电状态未知）`；休眠时显示 `键盘电量：键盘休眠或未响应，按任意键唤醒后会更新`。
    - 第二行：型号名 `凌豹 2.4G 无线键盘（3554:FA09）` + 通道 `2.4G 接收器` + 最后更新时间；没有当前读数时显示 `上次 91% · HH:MM`。
  - **立即刷新**、**刷新间隔**（10 / 15 / 30 / 60 分钟，默认 30 分钟）。
  - **低电（≤20%）时自动改为每 5 分钟**。
  - **键盘休眠时每 2 分钟自动重试**（固定策略，比鼠标版更勤快，方便唤醒后尽快恢复显示）。
  - **开机自启（当前用户）**：只写当前用户的 `HKCU\...\Run`，不需要管理员权限。
  - **退出**。
- 状态通过底部细色条表达：>15% 绿色；11–15% 橙色；≤10% 红色；休眠/未找到接收器时没有彩色填充，数字显示灰色 `--`。数字本身保持白色（未知时为灰色）。
- 如果展开后看不到托盘图标，点任务栏右下角 `^` 展开隐藏图标，或在「设置 → 个性化 → 任务栏 → 其他系统托盘图标」里把 KeyboardBatteryTray 设为显示。

### 关于“充电状态未知”

当前 VID/PID 的 BY 回包里没有已证实的充电标志（旗舰型号如迈从 G87 有独立 flags 语义，但本机凌豹/狼蛛同源固件的 flags 未证实，不做猜测）。所以：

- 菜单/提示中充电状态显示 **“充电状态未知”**；
- 低电提醒只看电量阈值，充电（若未来确认）时是否抑制提醒的逻辑已保留但当前不会触发；
- 不会把 91% 之类显示成“未充电”或“充电中”。

> 如果键盘固件/官方软件能提供可靠的充电状态，欢迎后续补充协议再开启。

### 电量查询频率

| 场景 | 查询频率 |
|---|---|
| 正常电量（>20%） | 启动时一次，之后按菜单设定，默认每 30 分钟 |
| 电量 ≤20% | 自动缩短为每 5 分钟（即使菜单设的是 30 分钟） |
| 休眠 / 未响应 / 找不到接收器 | 最多每 2 分钟重试一次（不会连续刷接口） |
| 接收器插拔或实例变化 | 2 秒内发现并立即查询 |
| 手动左键 / 菜单「立即刷新」 | 立即查询 |

键盘自身休眠时不回包，图标和提示会保留上次读数，下一次定时查询或手动刷新时自动恢复。**不会在键盘休眠时主动唤醒键盘**，只发送只读电量查询。

### 低电提醒

- 只在电量首次降到 **15% 或以下**时提醒一次，降到 **10% 或以下**时再提醒一次。
- 不会每次轮询都弹；两个阈值只各提醒一次。
- 电量回升到 17% 以上后才会重新进入下一轮提醒状态。
- 提醒状态写在 `data\state.json`，重启程序不会重复弹。
- 提醒走 Windows 通知区气泡/通知；如果开启了「专注助手/请勿打扰」，通知可能被系统收起。

本工具不会改键盘设置、灯光或固件，只发送只读电量查询。**没有**使用不可靠的 Feature 06 读数，也没有发送任何配置/灯效/配对命令。

## 协议说明

- 接收器厂商集合：`usage_page 0xFF02 / usage 0x0002`，Report ID `0x13`，19 字节负载（含 ID 共 20 字节），中断 IN/OUT 各 19 字节。
- 只读查询帧：`13 4A 01 00` + 15 个 `00` + 校验和 `5E`（校验和 = 前 19 字节字节和 & 0xFF）。
- 回复帧：`13 4A 01 00 <meta> <percent> <flags> ... <校验和>`；`percent` = 第 6 个字节（index 5），合法范围 1–100；0 视为休眠/不可达；回显请求、坏校验、错误命令都会被忽略。
- 本机回复示例：`13 4a 01 00 02 5b 01 00 00 00 00 00 00 00 00 00 00 00 00 bc` → 91%。
- 协议来源：
  - [myfinder-device-battery / engine/by_keyboard.py](https://github.com/wushuai0802/myfinder-device-battery/blob/main/engine/by_keyboard.py)（20 字节 BY 帧格式）
  - [myfinder-device-battery / engine/providers/mchose_by_keyboard.py](https://github.com/wushuai0802/myfinder-device-battery/blob/main/engine/providers/mchose_by_keyboard.py)（3554:FA09 通用 4A 读法）
  - [myfinder-device-battery #224](https://github.com/wushuai0802/myfinder-device-battery/issues/224)（Feature 06 字段不可靠的结论）
  - [deviceBridge PR #1](https://github.com/zjyg1993/deviceBridge/pull/1)（AULA F75 / Compx 接收器 0x13 帧）

## 数据与文件

程序旁（或程序目录不可写时的回退位置）有一个 `data` 目录：

- `data\config.json`：刷新间隔 `poll_minutes`；没有该文件时默认 30 分钟。
- `data\state.json`：最近一次成功读到的 `last_percent` / `last_charging` / `last_ok_epoch`，以及是否已提醒过 15/10。休眠但接收器还在时，成功读数继续保留在这里，供“上次 xx%”显示。
- `data\logs\app.log`：运行日志，最多保留约 256 KB × 2。每行 `poll` 带通道、百分比、充电状态、原始帧十六进制与耗时。
- `data\tmp`：pystray 生成临时图标文件的目录。

## 自检

```powershell
& "$env:LOCALAPPDATA\Programs\KeyboardBatteryTray\KeyboardBatteryTray.exe" --selftest
```

窗口版 exe 没有控制台输出，自检结果写到：

`%LOCALAPPDATA%\Programs\KeyboardBatteryTray\selftest_tmp\KeyboardBatteryTray_selftest.txt`

退出码 0 表示软件自检通过；自检会打印当前枚举到的集合和拓扑签名。`battery: PASS` 表示当时读到了电量；`battery: UNAVAILABLE` 表示当时键盘休眠/未响应（不是软件失败）。

## 限制

- 只支持 `3554:FA09`（Compx 2.4G Wireless Receiver）的 BY 电量通道；同 VID/PID 但暴露不同报告格式（例如只有 Feature 06 的固件）会被拒绝，不会读取不可靠字段。其他接收器（如迈从 41E4:2001）不在此版本支持范围。
- 实测品牌为凌豹，内核与狼蛛同源；按键休眠时无法读数，这是键盘省电行为，不是工具故障。
- 充电状态未知；没有充电标志的可靠协议依据。
- 不会在键盘休眠时主动唤醒键盘；只按上述频率尝试查询。
- 没有做代码签名，首次运行可能触发 SmartScreen 提示；本机安装复制运行，不需要联网。
- 便携文件夹移动位置后，已勾选的开机自启会失效，需要在新位置重新勾选一次。

## 开发与重新构建

```powershell
# 在 devices/keyboard-tray/ 目录下
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe keyboard_battery_tray.py --selftest
powershell -ExecutionPolicy Bypass -File build.ps1
```

- 入口：`keyboard_battery_tray.py`；核心代码在 `app\`：
  - `battery.py`：3554:FA09 FF02:0002 BY 通道的发现、报告描述符校验、查询与回包解析、拓扑签名；
  - `state.py`：提醒 / 轮询 / 配置；
  - `icons.py`：托盘图标（透明底大数字 + 底部状态色条）与键盘应用图标；
  - `main.py`：托盘、菜单、休眠/唤醒后的轮询、接收器插拔监听、**DPI 感知声明**。
- 协议探针：`tools\probe_battery.py`（枚举接收器全部集合、摘要描述符、打印原始帧）；`tools\make_assets.py` 生成应用图标和托盘预览图。
- 测试：`tests\test_battery.py`（16 项协议/通道/回退测试）、`tests\test_state.py`（8 项状态/配置测试）、`tests\test_ui_copy.py`（4 项文案测试）、`tests\test_watcher.py`（2 项接收器插拔监听测试），共 30 项。
- 输出为 PyInstaller **onedir**（`dist\KeyboardBatteryTray\`）；没有做单文件版（单文件版每次启动解压到系统临时目录，本机该路径不稳定）。

## 致谢

- [myfinder-device-battery](https://github.com/wushuai0802/myfinder-device-battery)：BY 帧格式与 Feature 06 不可靠的实测结论。
- [deviceBridge PR #1](https://github.com/zjyg1993/deviceBridge/pull/1)：AULA F75 / Compx `3554:FA09` 的 `0x13` 报告协议说明。
- 上一版“鼠标电量托盘（MouseBatteryTray）”项目：托盘界面、菜单、提醒与自检骨架均复用了它。
