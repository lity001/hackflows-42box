# 串口协议说明

当前主软件适配的是个人实验程序 `04_personal_pc_environment/pinea_cam_door_lab/cabinet.py` 定义的 7 字节协议。帧格式为 `FE EF 类型 格号 门 灯 CRC8`，CRC-8 多项式 `0x07`。`01` 控制、`02` 查询、`81` ACK、`82` STATUS；查询后必须读取状态，控制后必须校验 ACK 并再次查询门磁。详细实现见 `../02_software_ui/protocol.py`。

`edge_pineacam_brain/uart_bridge.py` 现有实现是另一种 8 字节命令格式，使用加和校验，且代码没有回包读取。它与 7 字节协议不可互换。仓库现有 Python 模拟程序并不能证明实体 ESP32 固件采用哪一种协议。实体联调前需对照固件确认帧格式、串口端口和参数、ACK 语义、STATUS 门磁字段，再统一软硬件实现。
