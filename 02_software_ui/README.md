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

当前按聊天整理材料中的 7 字节协议草案实现模拟帧。真实硬件联调时，需要以对方最终协议为准。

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
