# 松果 CAM 柜门实验台（个人电脑环境备份）

> **个人环境专用 / Personal PC Environment Only**
>
> 这个目录是从一台 Windows 电脑上的实验程序单独打包出来的备份，用于个人调试和演示。它不属于仓库里的通用网页软件，也不代表已经完成真实硬件适配。

## 来源

原快捷方式：`松果CAM柜门实验台.lnk`

快捷方式原来指向：

```text
D:\HackFlows\05-Python环境\Scripts\pythonw.exe
-B "D:\HackFlows\03-脚本\松果CAM柜门实验\实验台.pyw"
```

本目录保存了快捷方式实际运行的三个源码文件：

- `实验台.pyw`：Tkinter 柜门实验台界面
- `cabinet.py`：四格虚拟柜、查询/控制区分、七字节协议和可选模型接口
- `voice.py`：Windows 麦克风录音和本地 faster-whisper 听写

## 这份程序依赖的本机环境

- Windows 麦克风接口（`winmm` / MCI）
- Python 环境：`D:\HackFlows\05-Python环境`
- 本地 Whisper 模型目录：`D:\HackFlows\04-模型\whisper`
- Python 包：`faster-whisper`
- 中文字体：`Microsoft YaHei UI`

这些路径是原电脑的路径。换到另一台电脑后，程序不会自动变成可移植版本；需要重新配置 Python、模型路径、麦克风权限和依赖。

## 在原电脑上运行

在本目录执行：

```powershell
& "D:\HackFlows\05-Python环境\Scripts\python.exe" ".\实验台.pyw"
```

也可以运行同目录的 `run_personal_lab.ps1`。

## 功能

- 输入或听写“3号门开着吗？”：只查询，不让门动作
- 输入或听写“把3号门打开”：模拟打开 3 号门
- 显示门磁状态、动作次数和收发的七字节帧
- 可选接入兼容 Chat Completions 的模型接口理解更自然的中文表达

## 和主软件的关系

主软件放在仓库的 `02_software_ui`。本目录只是从原电脑提取的独立实验台备份，保留个人环境依赖，便于对照原始实验结果。
