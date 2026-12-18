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

## 松果实验台 API 兼容

软件可通过 `POST /api/pineacam/config` 在运行时配置兼容 Chat Completions 的模型服务：`{"enabled":true,"base_url":"https://服务商/v1","model":"模型名","api_key":"密钥"}`。模型只负责将自然语言解析为实验台约定的 `action=query|open|close|clarify` 和 `box=1..4|null`；响应会严格校验，格式异常或调用失败时不发送柜门指令。`GET /api/pineacam/config` 只报告密钥是否已设置，绝不回显密钥。也可用 `PINEACAM_API_ENABLED=1`、`PINEACAM_BASE_URL`、`PINEACAM_MODEL`、`PINEACAM_API_KEY` 环境变量启动时配置。

兼容数据接口：`GET /api/inventory` 返回按格号索引的 `box_id/occupied/item/category/desc/updated_at` 库存记录；`GET /api/pineacam/status` 返回门状态码 `0=关、1=开、255=未知`，同时提供 `open` 布尔字段（未知时为 `null`）。本机兼容库存文件为 `data/locker_memory.json`。这些字段按项目中提供的松果个人实验资料实现，尚未获得松果正式服务的线上 API 文档或设备固件协议确认。

实体硬件仍须按前述固件实测确认。个人实验台的 7 字节 UART 只作为待验证的适配方案；仓库另有 8 字节桥接协议，两者不可混用。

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

- 食品支持输入 EAN/UPC 条码或商品 QR 链接，后端查询 Open Food Facts 产品 API，回填商品名、类别、包装信息和已有的每 100 克热量；资料未收录时可依据包装标签录入。食品数据库返回的资料须与实物包装核对。
- 视觉模式可让 AI 粗估散装食品类别、份量克数和每 100 克热量，再显示一个估算区间。单张照片没有比例尺时无法精准测重；此区间只作参考，演示模式使用模拟识别结果。
- 食品结果用 CSS 透视球体显示份量示意；储物柜区域用透视柜体和可点击格门展示四格开关状态。`#cabinet-3d-stage` 是后续 Three.js/WebGL 接入位，目前还没有加载真实柜体网格模型。


## 个人习惯与语音场景提醒

- 在“我的习惯与出行场景”中配置唤醒名字、场景触发说法和物品清单，例如唤醒名“松果”，场景“开车去公司”，物品“车钥匙、公司卡”。保存内容和场景使用次数存在当前浏览器的 localStorage，不会同步到其它电脑或浏览器。
- 点击“启动唤醒监听”并授予麦克风权限后，浏览器语音识别会持续监听本次页面会话。说“小松果”会弹出最近常用场景清单；直接说“我要开车去公司”也会按触发说法匹配。若浏览器不支持 Web Speech API，可使用现有录音听写按钮；唤醒监听需要浏览器支持及麦克风权限。
- 浏览器供应商可能处理语音识别音频。只有点击清单中的“打开 N 号格”才会发送开门命令；场景提醒不会自动开门，也不会凭空把“公司卡”等物品标成已存入。


## 本地取物抓拍与 30 天清理

- 启用后，当软件确认打开一个库存非空的柜格时，会使用后端所在电脑的摄像头抓拍一帧，在内存中做人脸检测，只把检测到的人脸裁剪照片保存到 `02_software_ui/data/face_records/`；使用 `models/face_detection_yunet_2026may.onnx` 和 OpenCV YuNet，不调用云端人脸识别，也不生成身份模板。模型许可证随文件保存在 `models/LICENSE-YUNET.txt`。
- 图片及事件记录按 30 天到期清理；记录区也提供立即删除按钮。没有检测到人脸时只留一条状态记录，不保存照片。摄像头不可用、未安装 `opencv-python` 或未检测到脸时，界面会显示失败/未检测状态，不会伪报成功。
- 设置默认开启，可在“取物抓拍记录”区域关闭，也可用 `FACE_CAPTURE_ENABLED=0` 禁用；摄像头编号可用 `CAMERA_INDEX` 设置。请先告知会被摄像头拍摄的人员，并确保设备只在合适的私密场所使用。模拟模式会在软件发出开门动作时触发；串口模式还会按 `DOOR_POLL_INTERVAL_SECONDS`（默认 1 秒）轮询有库存格的门磁，发现关到开的变化时抓拍，因此可覆盖手动拉门。此自动监测要求实体固件真实支持当前实验协议的查询/STATUS 回包；该硬件能力尚待实测。抓拍是门被打开的存取事件记录，不能单独证明物品已被取走或确认拍摄者身份。
