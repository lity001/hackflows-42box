# MindBox 本地接口 v1

三种模式共用现有电脑端 SQLite 库存、手机服务器地址与 CAM 的 UART 队列。以下工具全部是 JSON POST（CPM Harness 自定义 HTTP 工具也是 POST）。成功返回 200 且 `ok: true`；非法参数 400、记录不存在 404、状态冲突 409，错误正文为 `{"ok":false,"error":"…"}`。仅供可信局域网使用，不开放公网。

任何开门事件的完整 UART 帧发送成功后，电脑会在同一 UART 队列中安排 10 秒后的关门指令。此计时从发送完成时开始。系统不读取或处理 ESP32 回帧。新的开门或人工关门请求会取消尚未发送的自动关门；UART 发送失败时不安排自动关门。

## 家庭生活与创客工作台

- `/mindbox/memory/search`：`{"query":"可选关键词，空白列出库存","terms":["可选关键词"],"box":2,"mode":"home"}`。`box`、`mode` 可省略，`mode` 可用 `home`/`maker`，不切分数据库。响应项目包含 `category,home_tags,maker_tags,appearance,usage,note,model,spec,project`，并保留 `tags` 作为家庭标签的旧版兼容别名。关键词按模式只匹配对应标签字段及名称、类别和其他档案资料。历史档案也可命中，取完了则 `quantity:0`、只代表最后记录的位置。空白查询列当前库存。
- `/mindbox/memory/save`：`{"box":2,"name":"库存或历史中的准确名称","fields":{"home_tags":"收纳, 电池","maker_tags":"ESP32, 3.3V","note":"…"}}`，其余字段可选、仅修改提交键，空字符串可清除该字段。可编辑字段为 `category,home_tags,maker_tags,appearance,usage,note,model,spec,project`；旧字段名 `tags` 仍可写入家庭标签。响应 `{"ok":true,"item":{...}}`。不创建库存或开门。
- Android App 的 AI 标签功能使用独立配置的 OpenAI-compatible HTTPS 服务，默认模型 `gpt6.2sol`。API 密钥只加密保存在手机 Android Keystore；物品名称及已有档案字段会发送给所配置的模型服务。每次生成结果先供用户预览/编辑，确认后才调用 `/mindbox/memory/save`。家庭与创客标签分别写入 `home_tags` 和 `maker_tags`，不修改库存数量、位置或门状态。
- `/mindbox/memory/history`：`{"box":2,"name":"可选准确名称","limit":20}`，参数可省略；响应 `{"ok":true,"events":[{"box":2,"name":"…","status":"in","quantity":1,"remaining":1,"time":"…"}]}`。从启用时起记录，不能回填未知旧历史。

## 家庭学习

- `/mindbox/study/create`：`{"title":"背英语单词","duration_seconds":60,"item_name":"手机","goal":"英译中","cards":[{"question":"persistent 中文？","answer":"坚持不懈"}],"pass_count":1,"reward_box":4}`。`goal` 可省略，`reward_box` 可省略；时长 1–10800 秒，题库 1–8 道，`pass_count` 不得超过题数。题目和答案来自用户提供的材料；想允许多种答案可在 `answer` 中用半角 `|` 分隔。开任务时不动门、不开计时，一次只存在一个进行中的任务（待存、计时、待抽查）。
- `/mindbox/study/list`：`{}` 或 `{"task_id":1}`；响应 `{"ok":true,"tasks":[任务]}`，最近 20 条，处于待存、计时、待抽查或待领取的任务优先。到期按电脑时间计算，不依赖 App 常开；不代表设备会在离线时主动播报。
- `/mindbox/study/submit`：`{"task_id":1,"answers":["坚持不懈"]}`，按任务 `questions` 顺序一次提交；服务端以去空白、不区分大小写的精确匹配评分，一次作答，未通过或未到期不发奖励。任务完成后移动库存不影响分数。
- `/mindbox/study/reward`：`{"task_id":1}`，只允许通过抽查的任务申请其指定柜格。如已有串口事件，则只返回原 ID，不再次排队。响应除 `task` 外有 `serial_event_ids:[ID]`；等待 `/serial/wait` 确认 UART 帧发送完成，再以实时视觉确认柜门和奖励物品。发送失败后不自动重发。
- `/mindbox/study/cancel`：`{"task_id":1}`，结束待存、计时或待抽查任务，不控制柜门。
- 除列表外上述学习接口统一返回 `{"ok":true,"task":任务}`。任务字段：`id,title,item_name,goal,duration_seconds,status,pass_count,reward_box,box,remaining_seconds,elapsed_seconds,questions,correct_count,reward_status`。可能为空：`reward_box,box,correct_count,reward_status`；`questions` 仅待抽查时提供，数组元素是题目字符串；不返回标准答案。状态 `waiting`、`running`、`quiz`、`interrupted`、`passed`、`failed`、`cancelled`。`reward_status` 为 `null`（无奖励或任务未通过）、`available`、`pending`、`sent`、`failed`；`sent` 仅表示完整 UART 指令已发送，不代表柜门实际到位，需用摄像头确认。
- 原 `/inventory/update` 增加可选布尔 `observed`，默认 `false`。只有视觉确认的真实存入 `status=in,open_door=false,observed=true` 且名称和等待任务匹配才开始计时，并绑定这次存入柜格；盘点纠正、口述估计、普通 App 登记不填此字段。绑定柜格中相同名称出现取出记录，会在截止前结束计时并标记中断；普通手动开门或取物路径永不受学习任务限制。Agent 查询学习列表后再向用户确认最新状态。

## UART 发送状态

- `/serial/ack`：`{"id":1}`，由松果 CAM 在完整 UART 控制帧写出后调用；只记录发送完成，不读取 ESP32 回帧。
- `/serial/fail`：`{"id":1,"error":"…"}`，记录 UART 帧无法完整写出的失败，不自动重发。
- `/serial/wait`：`{"serial_event_ids":[1,2],"timeout_seconds":10}`，等待对应队列事件。成功结果包含 `serial:"delivered"`、`command_sent:true` 和 `all_sent:true`，仅表示完整 UART 指令已写出。柜门物理状态须由实时摄像头确认。
