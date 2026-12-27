# 外部桥接 Provider

用于对接本机已有工具 / 服务（例如厂商后台服务、本地 SDK 或另一个采集进程）。桥接与内置 HFP、HID Profile 引擎并列注册，核心不导入任何厂商库。

将 `*.py` 模块放到程序旁的 `bridges/` 目录（或设置 `BATTERY_HUB_BRIDGES`）。模块必须导出 `create_provider()` 或 `create_source()`，返回一个实现以下契约的对象：

```python
from tray_hub.battery.models import BatteryTransport


class MyBridge:
    id = "my-local-service"
    transport = BatteryTransport.Dongle24G

    def poll(self, now, *, force=False):
        # 返回 UnifiedDeviceBattery 列表；只读查询本地服务
        return []

    def topology_signature(self):
        return (("my-local-service",),)

    def next_due(self, now):
        return None

    def close(self):
        pass


def create_provider():
    return MyBridge()
```

桥接记录应使用 `BatteryConnectionState` / `BatteryStatusReason` 表达连接与降级状态。若一个桥接要覆盖同一个物理 HID 设备的兜底记录，请返回相同的 `device_key`，聚合器会按置信度与时间合并，不产生重复卡片。

每个模块独立加载；导入失败、缺少工厂函数或契约不完整只会跳过该模块并写日志，不影响其他桥接和内置通道。发布包默认不包含任何厂商桥接实现。
