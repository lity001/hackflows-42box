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

## 当前接入状态

- 默认柜门为软件模拟模式。仓库的串口适配和个人实验程序中的帧格式仍需用目标 ESP32 固件实机核对。
- 模型服务可通过 MAP 的 OpenAI 兼容 Chat Completions API 配置；具体地址、密钥和模型以 MAP 官方说明及账户可用模型列表为准。
- 松果 CAM 官方文档描述了 CPM Harness 的自定义 HTTP/MCP 工具接入方式。本项目目前没有开放带鉴权的局域网工具服务，因此尚未连到 Pineacam 板端或真实柜体。
- 软件不能自动判断物品是否真的离柜。当前流程由用户点击“确认取出”后更新库存；任务计时、柜门状态和照片记录也须按软件模拟或本机环境理解。

## 个人电脑环境备份

`04_personal_pc_environment/` 单独存放从个人 Windows 电脑提取的松果 CAM 柜门实验台及其专用依赖说明。它依赖原电脑的 Python、Whisper 模型和设备环境，不属于通用安装包。详情见 [04_personal_pc_environment/README.md](04_personal_pc_environment/README.md)。
