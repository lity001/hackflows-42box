# HackFlows 智能储物柜软件

这是用于智能储物柜原型开发的主软件，当前可在电脑上运行。软件提供四格柜门模拟、物品库存、任务计时锁定、存取记忆、补充与有效期提醒、门状态提醒，以及可选的本机语音和摄像头功能。

## 运行主软件

```powershell
cd 02_software_ui
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python backend.py
```

打开 `http://127.0.0.1:8000/`。完整功能和手动验收步骤见 [02_software_ui/README.md](02_software_ui/README.md)。

## UI 与 GitHub 项目连接

当前 UI 已经放在本仓库中，与后端代码按同一项目运行：

- 网页手机 UI：`02_software_ui/frontend/index.html`、`app.js`、`styles.css`。
- 手机预览页：`02_software_ui/frontend/app-preview.html`。
- 网页后端入口：`02_software_ui/backend.py`，启动后会从同一个服务提供 UI 和 `/api/*` 数据接口。
- 原生 Android 手机端：`02_software_ui/android-app/`，通过 `/agent/*` 受保护接口连接盒端。
- 网页 UI 和 Android App 都读取同一份盒端库存、门状态、存取记录和习惯记忆，不各自创建库存副本。

因此 GitHub 保存的是完整项目源代码；实际运行时仍需启动 `02_software_ui/backend.py`，手机或网页才能读取盒端数据。

## 当前接入状态

- 默认柜门为软件模拟模式。已检查队友提供的 ESP-IDF 6.1.0 ESP32 工程：它使用 7 字节控制帧并返回 AA，但没有 STATUS/门磁；因此真实门状态闭环和实体联调仍未完成，详见 `03_serial_protocol/ESP32_IDF61_PROTOCOL_REVIEW.md`。
- 模型服务可通过 MAP 的 OpenAI 兼容 Chat Completions API 配置；具体地址、密钥和模型以 MAP 官方说明及账户可用模型列表为准。
- 已增加独立的 Agent 库存 HTTP 接口，只有配置 `AGENT_API_TOKEN` 才会启动；支持库存查询和存取事件上报，不含开门路由。尚未与真实 Pineacam 板端完成网络联调。跨 Wi-Fi 开发可用 Tailscale（CAM 与电脑需加入同一 tailnet），临时公网 HTTPS 隧道可用于联调；长期云端中继尚未实现。
- 软件不能自动判断物品是否真的离柜。当前流程由用户点击“确认取出”后更新库存；任务计时、柜门状态和照片记录也须按软件模拟或本机环境理解。

## 个人电脑环境备份

`04_personal_pc_environment/` 单独存放从个人 Windows 电脑提取的松果 CAM 柜门实验台及其专用依赖说明。它依赖原电脑的 Python、Whisper 模型和设备环境，不属于通用安装包。详情见 [04_personal_pc_environment/README.md](04_personal_pc_environment/README.md)。
