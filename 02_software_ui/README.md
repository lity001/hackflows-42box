# AI 智能储物柜软件 MVP

这是一个先在笔记本上运行、再接入 ESP32 或硬件适配器的智能储物柜软件。

## 当前目标

- 用中文自然语言查询门状态和物品位置
- 把“查询”和“控制”分开
- 查询门状态时不移动柜门
- 明确要求打开时才发送开门控制
- 只有确认完成存入或取出后才更新库存
- 通过适配层接入真实硬件；没有硬件时使用模拟柜门

## 运行方式

在项目目录执行：

```powershell
python -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
python backend.py
```

然后打开浏览器访问 `http://127.0.0.1:8000/`。

## 测试句子

- `3号门开着吗？`：只查询，动作次数不变
- `把3号门打开`：打开 3 号门，动作次数加 1
- `我的钥匙在哪？`：查询库存，不开门
- `我拿走了钥匙`：先在界面点击确认取出，库存才减少
- `帮我把水放进2号格`：先执行存入意图，再确认存入，库存才增加

## 硬件适配

业务层不直接依赖 ESP32。硬件适配层负责把以下操作转换成对方硬件协议：

- 查询门状态
- 打开指定门
- 读取门磁反馈
- 查询或控制指示灯

主软件当前按个人实验程序 `04_personal_pc_environment/pinea_cam_door_lab/cabinet.py` 的 7 字节协议实现，协议模块位于 `protocol.py`：`FE EF 类型 格号 门 灯 CRC8`，CRC-8 多项式 `0x07`；类型 `01` 控制、`02` 查询、`81` ACK、`82` STATUS；`FF` 表示保持。控制后校验 ACK，再查询 STATUS；门磁状态只有收到有效 STATUS 后才作为实体状态。串口模式示例：`HARDWARE_MODE=serial`、`SERIAL_PORT=COM3`、`SERIAL_BAUD=115200`（请按实际设备修改）。

仓库 `edge_pineacam_brain/uart_bridge.py` 目前另有 8 字节命令格式 `FE EF 04 格号 门 灯色 闪烁 求和校验`，它没有查询、ACK 或 STATUS 收发。两种格式长度、字段和校验均不同，不能混用。个人实验程序中的虚拟板只能证明软件模拟回包逻辑，不能证明实体 ESP32 固件采用 7 字节协议。连接实体柜前，需用 ESP32 固件/硬件实测确认帧格式、串口参数、门磁状态字段，以及 ACK 是否只代表收到了命令。

串口联调时依次检查每个柜格的查询、开门、关门；记录固件版本、端口、波特率、发送帧、完整回包和 CRC 结果。查询不得驱动柜门，超时或无效回包不得更新实体状态。

## 音频和视觉

网页通过后端提供两个媒体入口：

- 点击“开始录音”后，Python 服务访问本机麦克风；再次点击“结束并听写”后，使用本地 faster-whisper 转成中文文字，文字会回填到命令输入框，核对后再执行。
- 点击“摄像头识别物品”后，服务抓拍摄像头画面并返回识别结果。默认 `VISION_MODE=mock`，用于没有摄像头或 API 时演示；设置 `VISION_MODE=api` 并配置 MiniCPM-V 兼容接口后，才调用真实视觉模型。

基础文字模式安装 `requirements.txt` 即可。启用音频和视觉扩展时，再安装：

```powershell
pip install -r requirements-media.txt
```

原实验环境已经缓存了 Whisper 模型。默认模型目录是 `D:\HackFlows\04-模型\whisper`，也可以通过 `WHISPER_MODEL_ROOT` 修改。

启用真实视觉 API 的示例：

```powershell
$env:VISION_MODE="api"
$env:OPENBMB_API_KEY="你的密钥"
$env:OPENBMB_BASE_URL="https://api.openbmb.cn/v1"
$env:VISION_MODEL="MiniCPM-V"
python backend.py
```

音频、视觉和硬件都采用可选适配层；没有安装扩展依赖时，文字和模拟门模式仍然可以启动。

在这台电脑上使用已经配置好 Whisper 的实验环境运行音频功能：

```powershell
D:\HackFlows\05-Python环境\Scripts\python.exe backend.py
```

如果使用普通 Python 运行，文字和模拟视觉可以正常使用；录音听写需要先在该 Python 环境安装 `requirements-media.txt`。


## 食品热量与 3D 建模扩展位

- “食品热量估算”可保存食品名称、每 100 克热量和参数来源，并按输入克数计算估算值。数据保存在本机软件状态文件中；数值需要由用户依据食品包装或可靠资料填写。摄像头识别出的名称会带入食品名称栏，仍需人工核对。
- “储物柜 3D 建模预留区”提供独立的 WebGL/Three.js 容器挂载点 `#cabinet-3d-stage`，当前展示的是布局预览，尚未加载真实 3D 模型。后续可在此接入柜体模型、格口高亮和柜门动作动画。
