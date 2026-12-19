# 盒端与手机管理接口（HTTP v1）

本文描述 `02_software_ui/backend.py` 中的受保护 `/agent/*` 接口，供盒端语音 Agent 和后续手机管理客户端调用。接口共用现有本机状态与存储；没有另建一套库存服务。机器可读版本见 [OpenAPI 3.1 文件](openapi.json)，可供 AI 编程工具导入或生成客户端。

## 实现边界

- **代码与文档状态：**本文依据当前项目工作区描述接口。模拟模式可用于软件流程验证；文档本身不表示相关流程已经验收通过。请部署与文档版本一致的后端后再联调。

- `backend.py` 是当前项目的权威状态服务：库存、存取历史、任务、门状态和抓拍记录保存在运行后端的电脑/设备数据目录。
- Agent 接口只有在启动时设置 `AGENT_API_TOKEN` 后才会启动，默认监听 `127.0.0.1:8134`。每个 `/agent/*` 请求都必须带 `Authorization: Bearer <token>`。
- `/agent/command` 强制使用本地规则解析，不调用 MAP 文本模型；它只解决收到文本后的指令分流。它不负责从盒端麦克风录音、唤醒词识别或语音播报。
- 项目尚未在松果 CAM 上部署或联调。松果 Harness 的 HTTP 工具需要由设备侧配置调用本接口；运行 Python 后端的主机必须能访问 ESP32 串口和本机摄像头，当前没有证据证明目标盒子的运行环境满足这些条件。
- `hardware_mode=sim` 是模拟柜。`hardware_mode=serial` 只说明选了串口适配器；已检查到一份 ESP-IDF 6.1.0 工程使用 `AA` 控制应答但没有 STATUS/门磁，因此当前接口仍不能据此宣称实体联调完成。协议差异见 `../03_serial_protocol/ESP32_IDF61_PROTOCOL_REVIEW.md`。
- `out` 库存上报必须携带 `confirmed_by_user: true`；这是受信任调用方对“用户已明确确认取出”的声明，不是传感器证据。没有确认时接口返回 `409`，库存不变。确认后的取出会沿用本地取物照片记录流程；若摄像头不可用，库存仍更新，照片记录会显示失败。当前没有已验证的自动取物传感器。
- `frontend/` 已有手机适配的管理网页，但它仍通过主 Web 端口 `/api/*` 工作；该端口默认只监听 loopback，也没有 Bearer 鉴权。它不是原生 App，也尚未改为调用本文件的受保护 `/agent/*` 管理接口。原生 App、手机离线操作队列及断网后的自动补同步客户端尚未实现。以下接口是未来独立手机客户端的后端契约；客户端重连后可用稳定 `event_id` 重发存取/物品资料操作，但还需自行保存待同步队列。

## 通用规则

- 请求和 JSON 响应使用 UTF-8。POST 请求必须使用 `Content-Type: application/json`，请求体为 JSON 对象，最大 64 KiB。
- 认证头：`Authorization: Bearer <AGENT_API_TOKEN>`。不要把令牌放在 URL、源码或 Git 中。
- 主要错误状态：`400` 参数错误、`401` 令牌错误、`404` 记录/路由不存在、`409` 同一 `event_id` 对应不同内容、`502` 柜门或命令执行未获得有效结果。
- 主页面 8000 端口没有 Agent Bearer 鉴权，不要把它暴露给公网。Agent/手机接口 8134 也不要直接做路由器端口映射；跨网络访问应使用受控 HTTPS 或私有 VPN，并将 `AGENT_HOST` 绑定到盒子实际 VPN 地址。相同设备上的 Harness 可使用 loopback 地址。

## 出门场景接口

场景配置保存在后端 `LOCKER_DATA_DIR/habit_memory.json`，不是浏览器 `localStorage`。`GET/POST /agent/habits` 需要 Bearer Token；`GET` 返回 `revision` 与 `habits`，`POST` 用 `expected_revision` 和 `event_id` 做版本冲突与重放检查。场景对象含 `wakeName`、`routines`；每个场景包含唯一 `id`、`name`、非空 `triggers`、非空 `items`。

### `POST /api/habits/match`（本地页面接口，无 Agent Bearer 鉴权）

请求：`{"text":"我要出门"}`。仅识别场景并查询当下库存，绝不调用门控制。命中时返回 `routine`、`suggestions`、`plan_id`、`habit_revision`、`summary` 和 `door_actions_allowed:false`；未命中返回 `intent:no_scene`。建议按 `found`（物品名规范化后完全一致、位置唯一且库存大于 0）、`missing`（登记位置但库存为 0）、`unregistered_location`（无已登记位置）、`ambiguous_location`（名称仅近似或多个格位候选，需先消除歧义）区分。近似名称会返回 `candidate_items`，但不会猜测为正确物品。只有名称完全一致、位置唯一且库存大于 0 的格子会绑定到计划。

### `POST /api/habits/open` 与 `POST /agent/habits/open`

`/api` 路由供本机页面使用；`/agent` 路由必须 Bearer Token。两者都要求调用方仅在用户明确点击/确认后提交 `confirmed_by_user:true`。服务端校验这个确认标记和计划绑定；它不能独立鉴定调用方是否真的展示或收到用户点击，因此调用端必须把确认按钮绑定到当前计划。请求格式：

```json
{"confirmed_by_user":true,"event_id":"unique-operation-id","plan_id":"match-response-plan-id"}
```

后端只接受自己签发的 `plan_id`。计划只保存在进程内，5 分钟到期；它绑定创建时的场景 revision 和完整库存/位置快照。场景配置或任一格库存、位置改变都会拒绝过期计划并要求重新匹配；进程重启也会清空计划。调用方不得自行指定/扩充柜格。已被阻止的格（如任务锁定）不执行开门。每格结果 `status` 为 `opened`、`already_open`、`command_accepted`、`blocked`、`mismatch` 或 `unknown`；`command_accepted` 只表示收到 ESP-IDF 6.1 固件的 `AA` 控制应答，`open` 仍为 `null`，不能当作门磁确认。具备 STATUS 的协议才可用 `open` 和 `hardware` 字段确认门磁状态。`event_id` 相同且内容相同的重放返回原结果，不再次发送控制帧；相同 ID 搭配不同计划会冲突。开门不会更新库存、写取出记录或抓拍。物品取出后仍须单独走“确认取出”。

### Agent 场景相关路由

- `GET /agent/habits`：读取盒端持久化规则和 revision。
- `POST /agent/habits`：按 `expected_revision`、`event_id` 保存规则；冲突返回 `409`。
- `POST /agent/command`：输入 `text` 命中场景时只查询并返回 `routine`、`suggestions`、`habit_revision`、`plan_id`；不会执行开门。普通明确门控命令仍受原有规则约束。
- `POST /agent/habits/open`：上述独立确认开门入口。

普通 `/api/*` 页面路由没有 Agent Bearer 鉴权且默认只供本机页面使用，不要将其暴露到公网。远程手机/盒端应使用受控 HTTPS 或私有 VPN 访问已鉴权 Agent 路由。

**硬件状态：**模拟模式用于软件流程体验。当前 `pinea-7byte-v1` 适配器需要 `02/81/82` 查询与状态帧；已检查的 ESP-IDF 6.1.0 固件只返回 `AA` 控制应答，没有 STATUS/门磁，所以不能直接混用。本文档与模拟响应均不构成真实硬件联调证明。

## 松果 AI 手机助手

手机首页的松果仔对话框调用储物柜后端已配置的 Chat Completions API。API 密钥只保存在运行后端进程的内存中，不由网页或 APK 保存。每次提问时，服务端实时读取同一份库存与门状态、`habit_memory.json` 场景清单、近期存取历史作为上下文；对话消息本身不另存为库存或习惯记忆。模型仅回答问题，不拥有柜门控制工具。

- 本机网页：`POST /api/assistant/chat`，请求 `{"message":"我的钥匙放在哪个格子？"}`，返回 `{"reply":"..."}`。未配置模型返回 `409`，上游 API 失败返回 `502`。
- 受保护客户端：`POST /agent/assistant/chat`，相同请求/响应，必须携带 Bearer Token。供未来 APK 经 HTTPS/VPN 后端调用；不要把 Agent Token 或模型 API Key 嵌入 APK。

## 读取接口

### `GET /agent/status`

返回设备模式、门状态、格子资料、提醒、串口诊断和抓拍开关状态。门状态是后端最近一次轮询结果；串口轮询默认每秒一次，超时会变成 `null`/未知。若要执行一次主动但只读的门状态查询，请调用 `/agent/command` 并传入类似“3号门开着吗？”的原句。`command_semantic_mode` 固定为 `offline-rules`，表示盒端命令入口不依赖 MAP。

```json
{
  "ok": true,
  "hardware_mode": "sim",
  "protocol": "pinea-7byte-v1",
  "command_semantic_mode": "offline-rules",
  "serial_port": null,
  "serial_baud": null,
  "hardware_check": {},
  "doors": {"1": {"open": false}},
  "slots": {"1": {"item": "零食", "quantity": 2}},
  "alerts": [],
  "photo_capture": {"enabled": true, "retention_days": 30}
}
```

上例只展示字段形状；具体柜门、库存和诊断内容以当前响应为准。

### `GET /agent/inventory`

只返回有库存的格子，响应为数组：`[{"box":1,"name":"零食","quantity":2,"time":"2026-12-18 10:20:30"}]`。可用 `?box=1` 限定一格。

### `GET /agent/history?box=1&item=零食&limit=50`

查询存取与物品资料变更历史。`box`、`item` 可省略；`limit` 为 1–200，默认 200。响应：`{"ok":true,"records":[...]}`。

### `GET /agent/photos`

返回本机取物照片记录和抓拍设置。照片保存在运行后端的 `LOCKER_DATA_DIR/face_records/`；成功照片自拍摄起保留 30 天。响应中的 `images` 是受保护的相对路径，例如 `/agent/photos/<record_id>/image/0`。

### `GET /agent/photos/{record_id}/image/{index}`

读取一张 JPEG 图片，继续使用 Bearer 认证。已删除或到期图片返回 `404`。客户端按需读取；本接口不会将图片上传到云端。

### `POST /agent/inventory/read` 与 `POST /agent/status/read`

供只支持 POST 的 HTTP Agent 工具使用。库存请求可传 `{}` 或 `{"box":1}`，响应为库存数组；状态请求传 `{}`，响应为 `{"ok":true,"state":{...}}`。普通手机客户端可使用上面的 GET 路由。

## 写入与操作接口

### `POST /agent/command`

把盒端语音 Agent 已识别出的原句交给本机规则解析。请求：

```json
{"text":"3号门开着吗？"}
```

成功响应包含 `intent`、`slot`、`reply`、`hardware_mode` 和设备反馈。查询只查询；含否定/假设、物品或格号不清楚的命令会要求澄清。只有明确开/关门意图才可能控制柜门，并继续经过任务锁定和硬件反馈检查。开门不会减少库存，也不会触发抓拍。要从语音到实体门动作完整工作，仍需要盒端 Harness 能调用此 HTTP 工具、后端在盒端运行、串口和固件协议匹配。

### `POST /agent/inventory`

追加一次存取事件并按数量更新库存。请求字段：

```json
{
  "event_id":"phone-20261218-0001",
  "box":1,
  "status":"in",
  "name":"零食",
  "quantity":2,
  "time":"2026-12-18 10:20:30"
}
```

`status` 为 `in` 或 `out`；`box` 为 1–4；`quantity` 为正整数；`time` 必须是 `YYYY-MM-DD HH:mm:ss`。为支持重试应提供全局唯一 `event_id`（也可用 `Idempotency-Key` 头）；相同 ID 和相同请求内容返回重复成功，不同内容返回 `409`。`out` 还必须传 `"confirmed_by_user":true`，否则返回 `409` 且不会修改库存。该字段表示受信任的盒端/客户端明确确认，不是传感器自动检测结果。确认成功后会创建存取记忆并尝试用运行后端的电脑摄像头建立本地照片记录；接口返回 `operation_id`，以及可用时的 `photo_record_id` 和 `photo_status`。摄像头失败不回滚库存，不能据此声称自动识别取物。

明确确认取出后的请求示例：

```json
{
  "event_id":"box-20261218-take-0001",
  "box":3,
  "status":"out",
  "name":"钥匙",
  "quantity":1,
  "time":"2026-12-18 10:30:00",
  "confirmed_by_user":true
}
```

### `POST /agent/item`

登记或修改格子物品资料，不改变数量。请求：

```json
{"event_id":"phone-item-0001","box":1,"name":"零食","category":"食品","desc":"海盐味"}
```

`event_id` 必填；`box` 为 1–4。`name`/`category`/`desc` 使用文本，名称最多 120 字、类别最多 80 字、说明最多 300 字。格内数量大于零时禁止把物品名称换成另一种；请先通过正常取出流程清空。重复请求按 `event_id` 去重。

### `POST /agent/reminders`

设置一个格子的低库存和临期提醒，不操作门和库存：

```json
{"slot":1,"low_stock_threshold":2,"expiry_date":"2027-01-15","expiry_alert_days":7}
```

`expiry_date` 可传空字符串清除有效期；阈值为 0–100000，提前天数为 0–365。

### `POST /agent/photos/config`

暂停或启用本机照片抓拍：`{"enabled":false}`。暂停时仍可完成库存和记忆记录；只是不拍照。

### `POST /agent/photos/delete`

手动删除一条抓拍及关联照片：`{"record_id":"32位小写十六进制编号"}`。到期清理仍由后端启动时和运行期间的清理任务执行。

## 盒端 Harness 调用示例

如果 CPM Harness 与 Python 后端运行在同一设备，可为自定义 HTTP 工具配置 `POST http://127.0.0.1:8134/agent/command`，请求头使用 Bearer 令牌，`Content-Type` 为 `application/json`，请求参数为必填字符串 `text`。工具描述应要求 Agent 原样传入用户说的话，并播报接口返回的 `reply`；不得把查询改写成开门命令。

如果 Python 后端在另一台主机，Harness 需能通过私有网络到达该主机，URL 换成 VPN 私网地址。该网络路径、设备 Python 运行时、麦克风/扬声器接口、摄像头占用和 ESP32 串口均尚未在真实松果设备上验证。

## 启动本机接口演示

在 PowerShell 项目目录中启动。此配置只让接口接受本机调用：

```powershell
$env:AGENT_HOST = "127.0.0.1"
$env:AGENT_PORT = "8134"
$env:AGENT_API_TOKEN = [guid]::NewGuid().ToString("N")
python backend.py
```

另开一个 PowerShell 窗口测试只读状态接口，把第一窗口生成的令牌临时复制到 `$token`：

```powershell
$token = "粘贴第一窗口的令牌"
$headers = @{ Authorization = "Bearer $token" }
Invoke-RestMethod -Uri "http://127.0.0.1:8134/agent/status" -Headers $headers
```

服务所在终端需保持运行。该演示验证的是 HTTP 与模拟状态；不能证明松果、ESP32、真实摄像头或手机 App 已联调。
