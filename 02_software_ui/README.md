# 42Box 智能储物柜软件 MVP

这是一个先在笔记本上运行、再接入 ESP32 或硬件适配器的智能储物柜软件。

## 当前目标

- 用中文自然语言查询门状态和物品位置
- 把“查询”和“控制”分开
- 查询门状态时不移动柜门
- 明确要求打开时才发送开门控制
- 只有确认完成存入或取出后才更新库存
- 通过适配层接入真实硬件；没有硬件时使用模拟柜门
- 阶段一目标：任务计时与完成确认、存取记忆、库存/有效期提醒、门状态提醒
- 阶段二目标：PIN/临时取物码和经实体验证的摄像头/取物传感器接入

> **实现状态说明：**阶段一功能现已接入本机模拟模式和现有页面。模拟状态只验证应用流程，不证明实体柜的锁、电控、计时器或传感器能力。真实 PIN/临时码与柜体摄像头仍属于阶段二。

## 运行方式与依赖

需要 Python 3.10 或更新版本。**四格模拟演示只依赖 Python 标准库，无需先安装 requirements**；运行后打开浏览器访问 `http://127.0.0.1:8000/`。

```powershell
python --version
python backend.py
```

如需隔离 Python 环境，可在项目目录运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe backend.py
```

可选依赖按用途安装：

- 串口连接 ESP32：`python -m pip install -r requirements.txt`（仅安装 pyserial；还需配置 `HARDWARE_MODE=serial`、实际串口端口和波特率）。
- 本机麦克风听写、摄像头抓拍/识别：`python -m pip install -r requirements-media.txt`。本地听写还需要可用的 Whisper 模型目录，并通过 `WHISPER_MODEL_ROOT` 指定；视觉 API 另需本机环境变量 `MAP_API_KEY`。

PowerShell 如果不允许激活脚本，可以直接用 `.venv\Scripts\python.exe backend.py`，不需要执行 Activate.ps1。不要把 API Key 写入源代码或提交到 Git。

## 测试句子

- `3号门开着吗？`：只查询，动作次数不变
- `把3号门打开`：只有 3 号格没有进行中的任务，或该格任务已到时并标记完成，才尝试开门；任务锁定未完成时会拦截
- `我的钥匙在哪？`：查询库存，不开门
- `我拿走了钥匙`：先在界面点击“确认取出”，库存才减少；开门本身不代表取走
- `帮我把水放进2号格`：先执行存入意图，再确认存入，库存才增加

## 阶段一：任务锁柜、记忆与提醒（本机模拟）

在“专注任务锁柜（模拟）”填写任务名称、已有物品所在格和等待分钟数，再点“开始任务锁定”。计时结束后点“标记任务完成”，再点“任务完成，申请开门”。未完成任务的普通“开门”操作也会被后端拦截。完成任务只授予申请资格，不自动开门，也不扣库存。只有用户随后点柜格卡片的“确认取出”，并确认正确物品和数量，才记录取出、更新库存；任务锁定期间，确认取出接口也会拦截未就绪或门未开的操作。

页面提供可检索的存取记忆（物品、格号、时间、操作、结果和来源），柜格卡片中的“设置提醒”可配置低库存值、有效期和提前提醒天数。每格当前只管理一种物品和一个有效期日期；不同到期日的同名库存批次需要后续扩展。库存归零后仍保留上次登记的物品名，以便继续提示补充。门状态区显示门长开、状态未知或与最近控制目标不一致的提醒。记忆查询只读，提醒不操作柜门；实体串口状态仅在收到当前适配器认可的有效 STATUS 后显示，协议仍待真实设备联调确认。

**模拟体验：**运行 Python 后端并打开页面，在目标格点“确认存入”登记“手机”或“零食”。为快速验收可把等待时间设为 1 分钟；试着直接开门应被拦截。计时结束后点“标记任务完成”及“任务完成，申请开门”，核对门开了但库存仍在。随后点“确认取出”，再在“存取记忆”点“查询存取记录”。等待时间允许设为 0，便于反复体验成功路径；这仅是软件模拟，不能防止实体柜被外力打开。

## 阶段二：PIN、临时码与真实传感器

家庭成员 PIN 和临时取物码属于阶段二。阶段一文档不代表已有真实身份鉴权；权限规则未确定前，不应把软件侧演示码描述为硬件验证。真实摄像头和能够判断物品确实移出的传感器也属于后续接入。当前硬件适配代码没有物品取出检测能力；若没有经验证的重量、光电或其他取物传感器/协议，必须使用用户点击“确认取出”作为记录触发，不能声称自动检测取物。

## 硬件适配

业务层不直接依赖 ESP32。硬件适配层负责把以下操作转换成对方硬件协议：

- 查询门状态
- 打开指定门
- 读取门磁反馈
- 查询或控制指示灯

主软件当前的 `pinea-7byte-v1` 串口适配器按个人实验程序的 7 字节协议工作：`FE EF 类型 格号 门 灯 CRC8`，CRC-8 多项式 `0x07`；类型 `01` 控制、`02` 查询、`81` ACK、`82` STATUS；`FF` 表示保持。控制后校验 ACK，再查询 STATUS；门磁状态只有收到有效 STATUS 后才作为实体状态。串口模式示例：`HARDWARE_MODE=serial`、`SERIAL_PORT=COM3`、`SERIAL_BAUD=115200`（请按实际设备修改）。队友提供的 ESP-IDF 6.1.0 工程目前只返回 `AA` 控制应答，没有实现 `02/81/82` 或门磁，不能直接套用此适配器；详见 `../03_serial_protocol/ESP32_IDF61_PROTOCOL_REVIEW.md`。

仓库 `edge_pineacam_brain/uart_bridge.py` 目前另有 8 字节命令格式 `FE EF 04 格号 门 灯色 闪烁 求和校验`，它没有查询、ACK 或 STATUS 收发；它与 7 字节协议不能混用。现在已经检查到一份 ESP-IDF 6.1.0 工程：它使用 7 字节格式但应答类型为 `AA`，同样没有 STATUS/门磁。源码检查不等于实体联调，仍需烧录到目标板后记录真实串口回包，并由固件负责人确认是否补充门磁状态。

串口联调时依次检查每个柜格的查询、开门、关门。页面“柜格状态”下方显示协议版本、端口、波特率、发送帧、接收帧、ACK 是否有效、STATUS 是否有效、门磁状态和错误原因；串口超时、CRC/类型/格号校验失败或门磁字段无效时，门状态必须回到“未知”。“串口模式”仅代表选择了串口适配器；只有看到有效 STATUS 回包才能说明本次通信收到格式有效的状态，仍不等于固件协议已最终验收。

已在软件中加入 ESP-IDF 6.1 控制专用适配器，但必须显式选择，不能误用旧协议：

```powershell
$env:HARDWARE_MODE = "serial"
$env:SERIAL_PROTOCOL = "esp32-idf61-control-aa-v1"
$env:SERIAL_PORT = "COM3"
$env:SERIAL_BAUD = "115200"
python backend.py
```

这个模式只在用户明确要求开门或关门时发送 `FE EF 01 ...` 控制帧，并校验 `FE EF AA ...` 回包；查询操作不发送控制帧。因为当前固件没有 STATUS/门磁，页面会把门状态显示为“未知”，并把“收到 AA 应答”和“实际门状态”分开显示。它不能证明门已到位，也不能检测物品是否取走。要显示实际开/关状态，仍需固件增加门磁和 STATUS 回包后再联调。

## 松果实验台 API 兼容

软件可通过 `POST /api/pineacam/config` 在运行时配置兼容 Chat Completions 的模型服务：`{"enabled":true,"base_url":"https://服务商/v1","model":"模型名","api_key":"密钥"}`。模型只负责将自然语言解析为实验台约定的 `action=query|open|close|clarify` 和 `box=1..4|null`；响应会严格校验，格式异常或调用失败时不发送柜门指令。`GET /api/pineacam/config` 只报告密钥是否已设置，绝不回显密钥。也可用 `PINEACAM_API_ENABLED=1`、`PINEACAM_BASE_URL`、`PINEACAM_MODEL`、`PINEACAM_API_KEY` 环境变量启动时配置。

兼容数据接口：`GET /api/inventory` 返回按格号索引的 `box_id/occupied/item/category/desc/updated_at` 库存记录；`GET /api/pineacam/status` 返回门状态码 `0=关、1=开、255=未知`，同时提供 `open` 布尔字段（未知时为 `null`）。本机兼容库存文件为 `data/locker_memory.json`。这些路由和字段是本项目定义的兼容格式，不是松果 CAM 官方设备 API，也尚未与 CPM Harness 的工具调用完成联调。


参考[松果 CAM 开发文档](https://github.com/TheNight-Watch/pineacam-docs)和 [MAP 官方平台](https://platform.modelbest.cn/console/docs/)，板端 CPM Harness 可配置自定义 HTTP 或 Streamable HTTP MCP 工具；MAP 模型 API 兼容 OpenAI Chat Completions，使用个人 API Key 的 Bearer 鉴权。官方指南给出的 API 主机为 `https://api.modelbest.cn`，Chat Completions 路径为 `/v1/chat/completions`；本项目配置 `base_url` 时填写 `https://api.modelbest.cn/v1`，并在 MAP 的 `GET /v1/models` 返回列表中确认模型 ID。
PowerShell 启动时配置文本语义模型的示例（将模型名称替换为你的 MAP 账号在 `/v1/models` 中实际返回的 ID）：

```powershell
$env:PINEACAM_API_ENABLED="1"
$env:PINEACAM_BASE_URL="https://api.modelbest.cn/v1"
$env:PINEACAM_MODEL="MiniCPM5-1B"
$env:MAP_API_KEY="你的 MAP API Key"
python backend.py
```

启动时配置语义模型可使用 `PINEACAM_API_ENABLED=1`、`PINEACAM_BASE_URL`、`PINEACAM_MODEL` 和 `MAP_API_KEY`；未设置专用 `PINEACAM_API_KEY` 时会读取 `MAP_API_KEY`。视觉模型同样支持 `MAP_BASE_URL` 和 `MAP_API_KEY`；为兼容旧配置，视觉模块仍接受 `OPENBMB_BASE_URL`、`OPENBMB_API_KEY`。密钥只放在本机环境变量或配置界面，不要提交到仓库。

## 盒端与手机管理接口

项目提供独立的受令牌保护 HTTP 服务，接口契约见 [盒端与手机管理接口文档](BOX_PHONE_API.md)。主 Web 服务默认绑定 `127.0.0.1:8000`；设置 `AGENT_API_TOKEN` 后才会启动 Agent/管理接口，默认绑定 `127.0.0.1:8134`。同一份后端数据供模拟柜、串口适配器和后续手机客户端读取，不另建库存副本。

当前接口包括：`/agent/command`（本地规则解析的盒端文字命令）、`/agent/status`（最近状态快照）、`/agent/inventory`（库存/存取事件）、`/agent/history`（存取记忆）、`/agent/item`（物品资料）、`/agent/reminders`（库存与有效期设置）、`/agent/photos`（本机抓拍记录与图片、暂停和删除）。接口字段、请求示例、状态码及网络边界见 [接口文档](BOX_PHONE_API.md)。全部请求使用 `Authorization: Bearer <AGENT_API_TOKEN>`；`/agent/command` 强制离线规则，不调用 MAP API。

这是一组供盒端 Agent 和手机端调用的接口，不等于已经部署到松果 CAM。`frontend/` 是由本目录 `backend.py` 同源提供的手机适配网页，调用本机 `/api/*`；`android-app/` 是原生 Android 客户端，调用带 Bearer 鉴权的 `/agent/*` 管理接口。两种 UI 最终都读取同一个后端库存、门状态、存取记录和 `habit_memory.json`，不创建第二套库存。跨网络访问应使用受控的 HTTPS/VPN 通道；不要直接把 8134 端口映射到公网。库存 `out` 上报必须明确带 `confirmed_by_user=true`；这只记录受信任调用方声明的用户确认，不等于柜内传感器自动检测。确认成功后尝试创建本机抓拍记录；自动取物传感器仍未接入。

### 不同网络的接入方式

CAM 和电脑不必连同一个 Wi-Fi。按接入范围选择：

1. **开发用 Tailscale 私有网络**：Windows 电脑和 CAM 都加入同一 tailnet，服务监听电脑的 Tailscale IP。它能跨不同 Wi-Fi/宽带工作，但需要 CAM 固件允许安装并运行 Tailscale；这点尚未在目标 CAM 上验证。
2. **临时公网 HTTPS 隧道**：适合先验证 CAM 能否从另一张网调用电脑上的 Agent 接口。隧道只转发到 `127.0.0.1:8134`，主 Web 页面仍只在本机；电脑、软件和隧道进程必须保持运行。临时隧道地址会变化，只用于联调，不当作稳定生产入口。
3. **长期云端 API／中继**：CAM 和电脑分别主动连到云端 HTTPS 服务，云端保存事件并协调电脑同步。这样无需 CAM 加入私有 VPN，也不依赖家庭路由器入站端口；本项目尚未实现云端服务、电脑端同步客户端或离线队列。

不要把电脑的 `8134` 端口直接做路由器端口转发。公网调用必须使用 HTTPS 和 Bearer 请求头；不要把令牌写在 URL 中。CPM Harness 自定义 HTTP 工具支持 `headers` 字段，示例如下（将配置合并进 `/root/o5_config.json`，不要覆盖原有完整配置）：

```json
{
  "tools": {
    "custom": {
      "http": [
        {
          "name": "locker_command",
          "description": "将用户关于储物柜的原句交给本机离线规则处理，并朗读 reply。查询只查询；仅明确的开/关门命令可能控制柜门；不得把查询改写为操作。",
          "url": "https://<隧道域名>/agent/command",
          "headers": {"Authorization": "Bearer <本机令牌>"},
          "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 1000}},
            "required": ["text"]
          },
          "foreground": true,
          "background": false
        },
        {
          "name": "locker_inventory_read",
          "description": "只查询储物柜库存，不控制柜门。可选指定 1-4 号格。",
          "url": "https://<隧道域名>/agent/inventory/read",
          "headers": {"Authorization": "Bearer <临时令牌>"},
          "parameters": {
            "type": "object",
            "properties": {"box": {"type": "integer", "minimum": 1, "maximum": 4}}
          },
          "foreground": true,
          "background": false
        },
        {
          "name": "locker_inventory_update",
          "description": "上报已确认的存取变化；out 表示 Agent 报告取出，不代表柜内传感器已验证。",
          "url": "https://<隧道域名>/agent/inventory",
          "headers": {"Authorization": "Bearer <临时令牌>"},
          "parameters": {
            "type": "object",
            "properties": {
              "event_id": {"type": "string", "minLength": 1, "maxLength": 128},
              "box": {"type": "integer", "minimum": 1, "maximum": 4},
              "status": {"type": "string", "enum": ["in", "out"]},
              "name": {"type": "string"},
              "quantity": {"type": "integer", "minimum": 1},
              "time": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}$"}
            },
            "required": ["box", "status", "name", "quantity", "time"]
          },
          "foreground": true,
          "background": false
        }
      ]
    }
  }
}
```

先在隔离数据目录运行模拟后端，再从另一个网络访问。PowerShell 示例：

```powershell
cd 02_software_ui
$env:HOST = "127.0.0.1"
$env:PORT = "8133"
$env:AGENT_HOST = "127.0.0.1"
$env:AGENT_PORT = "8134"
$env:HARDWARE_MODE = "sim"
$env:LOCKER_DATA_DIR = "$env:TEMP\locker-agent-demo-data"
$env:AGENT_API_TOKEN = [guid]::NewGuid().ToString("N")
python backend.py
```

再开一个 PowerShell 窗口启动已安装的隧道客户端：

```powershell
cloudflared tunnel --url http://127.0.0.1:8134
```

把命令输出的临时 HTTPS 域名填入 CAM 配置；使用本次生成的 Bearer 令牌。先只查询库存，再用带唯一 `event_id` 的“演示物品”事件验证上报和重试。演示结束后停止两个进程并更换令牌。隧道公开期间，任何拿到域名的人都能尝试访问，所以令牌必须是临时随机值；不得复用 MAP Key、真实账号密码或提交到 GitHub。

串口连接是另一条链路：本机软件通过 USB/COM 与 ESP32 通信。Agent 库存接口联通不代表实体柜门已经连接；真实柜门仍需核对目标 ESP32 固件与串口协议。

## 音频和视觉

网页通过后端提供两个媒体入口：

- 点击“开始录音”后，Python 服务访问本机麦克风；再次点击“结束并听写”后，使用本地 faster-whisper 转成中文文字，文字会回填到命令输入框，核对后再执行。
- 点击“摄像头识别物品”后，服务抓拍摄像头画面并返回识别结果。默认 `VISION_MODE=mock`，用于没有摄像头或 API 时演示；设置 `VISION_MODE=api` 并配置 MAP Chat Completions 接口后，才调用真实视觉模型。

基础文字模式安装 `requirements.txt` 即可。启用音频和视觉扩展时，再安装：

```powershell
pip install -r requirements-media.txt
```

原实验环境已经缓存了 Whisper 模型。默认模型目录是 `D:\HackFlows\04-模型\whisper`，也可以通过 `WHISPER_MODEL_ROOT` 修改。

启用真实视觉 API 的示例：

```powershell
$env:VISION_MODE="api"
$env:MAP_API_KEY="你的 MAP API Key"
$env:MAP_BASE_URL="https://api.modelbest.cn/v1"
$env:VISION_MODEL="MiniCPM-V-4.7-1B"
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


## 出门模式与场景模式（盒端规则）

- 场景规则（场景名称、触发说法、物品清单及使用记录）由后端保存到 `LOCKER_DATA_DIR/habit_memory.json`；默认目录为项目 `data/`。重启后仍可读取。配置读写可使用网页 `/api/habits` 或受 Bearer Token 保护的 `GET/POST /agent/habits`。
- 场景识别只查询库存，不动作。`POST /api/habits/match` 或 `/agent/command`（例如“我要出门”）返回 `routine`、`suggestions` 和服务端签发的 `plan_id`。建议状态区分已找到（`found`）、缺货（`missing`）、未登记位置（`unregistered_location`）和位置歧义（`ambiguous_location`）。物品名称需规范化后完全一致且位置唯一、库存大于 0，才会进入开门计划；近似名称会要求核对，不会猜。
- 用户必须在页面明确确认后，客户端才可提交 `POST /api/habits/open` 或受保护的 `POST /agent/habits/open`，并提供 `confirmed_by_user: true`、唯一 `event_id` 和此前返回的 `plan_id`。计划仅在后端进程内保存，有效期 5 分钟；绑定场景 revision 与完整库存快照，场景编辑或库存/位置变化都会使其失效。服务重启后计划丢失，须重新识别场景。
- 开门响应逐格返回 `opened`、`already_open`、`blocked`、`mismatch` 或 `unknown` 及实际门磁/设备信息。相同 `event_id` 重试幂等，不重复发开门命令。开门不扣库存、不创建取出记录、不触发抓拍；只有物品实际取出后由用户确认，才走现有确认取出流程。
- 查询、否定、疑问、含糊语句及取消都不能开门。模拟模式可用于软件流程演示；串口仍是候选 `pinea-7byte-v1`，须待 ESP32 固件负责人确认协议与串口参数，再进行实机联调。后端 API 能访问不等于盒端麦克风、语音识别或语音播报已在松果 CAM 上联调。


## 本地取物照片与 30 天清理

程序只在用户通过柜格卡片的“确认取出”完成确认后尝试拍摄一张原始照片；查询门状态、查询库存、开门、关门、任务完成和申请开门均不拍照。每条记录关联照片记录编号、存取操作编号、物品、数量、格号、取出时间、操作来源和抓拍状态。照片默认保存在运行后端电脑的 `data/face_records/`，不上传云端；不做人脸检测、身份识别或身份模板，只保存普通照片及操作关联记录。

照片成功保存后从拍摄时间起保留 30 天；失败或暂停的记录从创建时间起保留 30 天。程序启动时及运行期间每分钟都会清理到期照片和记录。页面“取物照片记录”区域提供“启用确认取出时本机拍照”开关和逐条“立即删除”按钮。暂停期间确认取出仍更新库存和存取记忆，并留下“已暂停、没有拍照”的关联记录。摄像头不可用时库存照常更新，抓拍状态显示失败。

当前没有经过验证的柜内取物传感器，模拟流程以用户点击“确认取出”为触发；外部 Agent 的 `out` 上报会明确标记为未验证，不触发本机摄像头，也不能作为已实现自动检测的证明。照片记录本身不证明物品确实取走。


## 出门模式手动验收

1. 在项目目录运行 `python backend.py`，浏览器打开 `http://127.0.0.1:8000/`。若 8000 端口已被其他服务占用，可在 PowerShell 先运行 `$env:PORT=8001`，再运行 `python backend.py` 并打开 `http://127.0.0.1:8001/`。
2. 展开“出门模式与清单”，点击“填入开车去公司示例”，再点“保存习惯清单”。场景名、触发说法和物品清单会保存在盒端 `data/habit_memory.json`。
3. 在“柜格”区域确认 3 号格有“钥匙”；用 2 号格的“确认存入”登记“公司卡”。
4. 在指令框输入“我要出门”并点击执行。弹窗应显示“钥匙”在 3 号格、“公司卡”在 2 号格；这一步动作计数不变，任何门都不应打开。
5. 点击“确认打开清单对应柜门”。逐格结果应显示 2、3 号格门磁已打开；库存仍分别保持原数量。相同请求重放不会重复开门。
6. 仅在实际取出物品后点对应格子的“确认取出”；库存、存取历史和启用时的取物照片才会更新。
7. 重启后再输入“我要出门”，已保存的场景仍应可用。删除场景后再说触发语，应不再命中。

本轮自动验收：`python -m unittest discover -s tests -v` 共 17 项通过；另以隔离数据目录运行 HTTP 模拟服务，验证网页、否定语句无动作、场景查询、未确认拒绝、确认后仅开匹配格、库存不变、Bearer Agent 场景接口及重复事件幂等。以上均为软件模拟结果，未连接真实 ESP32。

## Android APK 交付准备

当前仓库已加入原生 Android 管理端工程：`android-app/`。它连接受 Bearer Token 保护的盒端 `8134/agent/*` 接口，手机不直接控制 ESP32。工程构建说明和安装步骤见 [`android-app/README.md`](android-app/README.md)。

本机没有 Android SDK 时，可在 GitHub Actions 运行 `Build Android debug APK` 并下载 `smart-locker-debug-apk` artifact。当前是 Debug 管理端初版；签名私钥、服务器令牌不能提交到 GitHub，跨网络使用仍需要 HTTPS 或私有 VPN。真实松果 CAM、ESP32、门磁和摄像头还要现场联调。

## Android 手机管理端（方案 2）

原生 Android 工程位于 `android-app/`，手机作为管理端连接盒端 `8134/agent/*` 接口，携带 `AGENT_API_TOKEN`；手机不直接连接 ESP32，日常语音仍由盒端完成。工程说明见 [`android-app/README.md`](android-app/README.md)。

当前电脑若未安装 Android SDK，可在 GitHub Actions 运行 `Build Android debug APK`，下载 `smart-locker-debug-apk` artifact。APK 当前是管理端初版，真实松果 CAM、ESP32、门磁和摄像头仍需现场联调。

已上传的 Debug APK：[`app-debug.apk`](https://github.com/lity001/hackflows-smart-ai-locker/releases/tag/v0.1.2-42box)。该版本按参考图重做手机首页，并使用用户提供的右侧 42 / 42BOX 标志作为 APK 应用图标。安装前请先启动盒端后端，并在 App 的“设置”中填写盒端地址和 `AGENT_API_TOKEN`。

## 42Box 旧版 App 接口兼容

当前主项目已增加 42BOX_LEGACY_API.md 中的 8765 兼容接口，适配你提供的旧版 pp-debug.apk.1 和 HackFlows_old.zip。兼容层复用当前库存、历史和照片逻辑；存取不会自动开门，明确的开门请求才会进入串口队列。手机 App 名称为 42Box。
