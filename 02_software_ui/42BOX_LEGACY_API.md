# 42Box 旧版接口兼容说明

本文档描述当前 `02_software_ui` 主项目对 `HackFlows_old.zip` 和旧版 `app-debug.apk.1` 所使用接口的兼容方式。

## 作用

当前后端仍由 `backend.py` 统一管理库存、历史记录、任务锁定、提醒、抓拍和硬件模式。兼容层只增加旧客户端能访问的 HTTP 地址，不复制一套库存程序。

默认地址：

```text
http://127.0.0.1:8765
```

手机访问电脑时，把 `LEGACY_HOST` 设为 `0.0.0.0`，然后在 42Box App 中填写电脑局域网 IP，例如：

```text
http://192.168.1.23:8765
```

## 读取接口

### `GET /health`

检查服务是否运行。

返回示例：

```json
{
  "ok": true,
  "service": "hackflows-smart-ai-locker-legacy-api",
  "storage": "current-locker-json",
  "serial_pending": 0,
  "hardware_mode": "sim",
  "notice": "旧版 API 兼容层；库存取出仍需明确确认，库存更新不会自动开门。"
}
```

### `GET /inventory`

返回所有有库存的格子。

返回格式保持旧 APK 需要的数组：

```json
[
  {
    "box": 3,
    "name": "钥匙",
    "quantity": 1,
    "time": "2026-12-19 18:00:00"
  }
]
```

可按格号筛选：

```text
GET /inventory?box=3
```

### `GET /serial/next`

返回下一条等待 CAM/串口服务处理的柜门事件。如果没有事件，返回 HTTP `204`。

```json
{
  "id": 1,
  "payload": "{\"action\":\"open_door\",\"box\":3,\"source\":\"legacy_android_api\"}"
}
```

## 库存接口

### `POST /inventory`

### `POST /inventory/update`

请求：

```json
{
  "box": 3,
  "name": "钥匙",
  "quantity": 1,
  "status": "out",
  "time": "2026-12-19 18:00:00"
}
```

`status` 支持：

- `in`：确认存入；
- `out`：确认取出。

`out` 只表示客户端明确提交了确认取出请求，不能表示系统自动检测到了物品离开。成功后当前后端会：

1. 更新库存；
2. 写入存取历史；
3. 尝试保存本地取物照片记录；
4. 按照片记录的时间执行 30 天清理。

成功响应示例：

```json
{
  "ok": true,
  "box": 3,
  "name": "钥匙",
  "quantity": 0,
  "serial": "not_queued",
  "operation_id": "记录编号",
  "photo_status": "captured",
  "notice": "库存已更新；按当前安全规则，存取接口不会自动开门。"
}
```

`serial` 为 `not_queued` 是有意设计：存入和取出不自动开门。旧版 APK 的提示文字可能写着“柜门指令已排队”，那是旧客户端的固定提示，不代表当前后端自动发送了开门命令。

### `POST /inventory/query`

只查询库存，不开门、不改变库存。

请求：

```json
{"box": 3}
```

也可以传空对象查询全部：

```json
{}
```

## 柜门接口

### `POST /doors/open`

### `POST /doors/close`

请求：

```json
{"boxes": [3]}
```

接口只把明确的柜门操作放入兼容队列，返回：

```json
{
  "ok": true,
  "serial": "queued",
  "action": "open_door",
  "boxes": [3],
  "serial_event_ids": [1],
  "notice": "已进入兼容队列，实际门状态需由 CAM/ESP32 回报确认。"
}
```

`queued` 只表示电脑服务收到请求。它不代表：

- 实体门已经打开；
- ESP32 已经收到帧；
- 门磁已经确认打开；
- 物品已经被取走。

只有 `/serial/ack` 表示串口轮询服务回报了 ACK；当前 ESP-IDF 6.1 固件没有 STATUS/门磁时，仍不能把 ACK 当成实际门状态。

## 队列回报接口

### `POST /serial/ack`

```json
{
  "id": 1,
  "reply_hex": "FE EF AA 01 01 01 1A"
}
```

### `POST /serial/fail`

```json
{
  "id": 1,
  "error": "ESP32 未回复"
}
```

### `POST /serial/wait`

单条事件：

```json
{
  "serial_event_id": 1,
  "timeout_seconds": 10
}
```

多条事件：

```json
{
  "serial_event_ids": [1, 2],
  "timeout_seconds": 10
}
```

## Agent 助手和手机同步接口

### `POST /command`

手机 App 的“Agent 助手”把自然语言发送到盒端后端。电脑端仍是 Agent、库存记忆和硬件控制的唯一业务来源，手机只显示结果。

请求：

```json
{"text":"我的钥匙在哪里？"}
```

返回中包含 `intent`、`reply`、`hardware_mode` 和必要时的 `state`。查询语句只查询，不会开门；只有明确的开门语句才会进入门动作流程。

### `GET /records`

返回电脑端存取历史。手机不建立第二份库存。

### `GET /reminders`

返回低库存、临近有效期、门长时间未关、门磁未知或门状态不一致提醒。

### `GET /face-records`

返回取物抓拍记录和 `config`。记录只在用户确认取出后创建；开门、查询库存、查询门状态和关门不会抓拍。照片默认保存在电脑本地，不做人脸身份识别，保存期限为 30 天。

照片地址由返回记录中的 `images` 字段提供，手机只读取，不把照片上传到云端。

### `POST /face-recording/config`

暂停或恢复确认取出时的本地抓拍：

```json
{"enabled":false}
```

暂停后仍然可以更新库存和存取历史，抓拍记录会标记为 `paused`。

### `POST /face-records/delete`

按 `record_id` 手动删除本地照片和关联记录。

```json
{"record_id":"32位十六进制记录编号"}
```

## 当前 42Box App 设置

1. 启动电脑端 `python backend.py`；
2. App 打开“服务器设置”；
3. 勾选“使用 42Box 兼容接口（8765）”；
4. 填写 `http://电脑局域网IP:8765`；
5. 点击“保存并连接”；
6. 进入“柜格”页面点击“刷新”。

如果取消勾选兼容开关，App 会改用新版 8134 Agent 接口，需要填写 Agent Token。

## 真实硬件状态

当前兼容层已接入当前主项目的模拟业务逻辑。它没有证明真实松果 CAM、ESP32、门磁或摄像头已经联调。真实联调还需要：

- CAM 或电脑上的串口轮询程序访问 `/serial/next`；
- 按当前固件协议发送 7 字节控制帧；
- 收到合法 AA 应答后调用 `/serial/ack`；
- 固件负责人确认 STATUS/门磁方案；
- 在真实设备上完成端到端验收。
