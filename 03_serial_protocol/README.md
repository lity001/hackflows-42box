# 串口协议说明

## 当前候选协议（旧实验台适配器）

当前主软件的 `pinea-7byte-v1` 适配器来自个人实验程序 `04_personal_pc_environment/pinea_cam_door_lab/cabinet.py`：帧格式为 `FE EF 类型 格号 门 灯 CRC8`，CRC-8 多项式 `0x07`；`01` 控制、`02` 查询、`81` ACK、`82` STATUS。控制后校验 ACK，再查询 STATUS；只有收到有效 STATUS 才能把门状态作为已确认状态。

## 已检查的 ESP-IDF 6.1 固件

队友提供的 `my_esp32_project` 已从源码和构建产物完成只读检查。结论见 [ESP32_IDF61_PROTOCOL_REVIEW.md](ESP32_IDF61_PROTOCOL_REVIEW.md)。该工程显示为 ESP-IDF `6.1.0`、目标 `esp32`，UART2 使用 TX=GPIO4、RX=GPIO5、115200 8N1。

这份固件仍然是 7 字节 `FE EF ... CRC8`，但它只实现 `01` 控制和 `AA` 应答：

```text
请求：FE EF 01 <格号> <动作> <灯> <CRC>
应答：FE EF AA <格号> <动作> <灯> <CRC>
```

源码没有实现 `02` 查询、`81` ACK、`82` STATUS，也没有发现门磁输入或物品取出传感器。因此它和当前 `pinea-7byte-v1` 适配器不能直接混用。`AA` 只能说明固件处理了控制帧，不能证明舵机到位、柜门实际状态或物品已经取走。

## 其他旧协议

仓库 `edge_pineacam_brain/uart_bridge.py` 另有一种 8 字节命令格式，使用加和校验，且代码没有回包读取。它与两个 7 字节协议都不可互换。

## 联调状态

当前没有烧录日志、串口回包日志和逐格实体测试结果，所以真实 ESP32 联调仍未完成。比赛演示继续使用模拟硬件。软件已加入“控制成功但状态未知”的专用适配器，但只有固件负责人确认采用它，或补充 STATUS/门磁后，才可以安排实体联调。
