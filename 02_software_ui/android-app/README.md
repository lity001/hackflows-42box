# 松果智能柜 Android App（方案 2）

这是当前 `02_software_ui` 主项目的手机管理端，不是旧版 `HackFlows_old.zip` 的独立后端。首页按松果智能柜参考图制作，应用启动图标使用用户提供的右侧 42 / 42BOX 标志作为应用图标。

手机 App 的连接链路：

```text
Android App → 盒端 backend.py 的 /agent/* 接口 → ESP32 串口 → 柜门
```

手机不直接连接 ESP32；盒端仍负责本地语音、库存记忆、门控制和取物记录。

## 当前已适配的接口

- `GET /agent/status`：盒端模式、门状态、串口诊断、提醒和抓拍开关
- `GET /agent/inventory`：库存读取
- `POST /agent/command`：明确的开门、关门或只读查询命令
- `POST /agent/inventory`：存入和确认取出；取出请求带 `confirmed_by_user: true`

每个请求都带：

```http
Authorization: Bearer <AGENT_API_TOKEN>
```

## 构建条件

本工程需要 Android Studio、JDK 17、Android SDK 35 和 Android Gradle Plugin 8.9.2。当前仓库未提交 Gradle 缓存、`build/` 目录或旧 APK。

在 Android Studio 中打开本目录：

```text
02_software_ui/android-app
```

命令行构建 Debug APK：

```powershell
$env:JAVA_HOME = "C:\Path\To\Android\Studio\jbr"
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
gradle assembleDebug
```

APK 输出位置：

```text
app/build/outputs/apk/debug/app-debug.apk
```

仓库还提供 GitHub Actions 工作流 `.github/workflows/build-android-apk.yml`。没有本地 Android SDK 时，可在 GitHub Actions 中运行 `Build Android debug APK`，再从 Actions artifact 下载 APK。

## 首次连接

1. 在运行 `backend.py` 的电脑上启动 Agent 接口：

   ```powershell
   cd 02_software_ui
   $env:HARDWARE_MODE = "sim"
   $env:AGENT_HOST = "0.0.0.0"
   $env:AGENT_PORT = "8134"
   $env:AGENT_API_TOKEN = "仅在本机生成的临时令牌"
   python backend.py
   ```

2. 手机和电脑先连接同一可信 Wi-Fi。
3. 安装 APK，点击右上角“服务器设置”。
4. 地址填写电脑局域网 IP，例如：`http://192.168.1.23:8134`。
5. 填写同一个 `AGENT_API_TOKEN`，点击“连接”。
6. 页面显示“盒端已连接 · sim”后，点击“刷新”查看四格库存。

手机端的“打开”“关闭”按钮会先显示确认框，然后向 `/agent/command` 发送明确文字命令。查询和开门分开处理；开门不会自动减少库存。只有点击“确认取出”才会提交取出记录。

## 当前边界

- 本 APK 是手机管理端初版，仍依赖盒端电脑在线。
- `sim` 表示模拟柜门；串口控制模式可使用 `SERIAL_PROTOCOL=esp32-idf61-control-aa-v1` 适配已检查的 ESP-IDF 6.1 固件，但该固件没有 STATUS/门磁，App 看到的门状态仍可能是“未知”。只有固件负责人补齐并确认状态协议后，才能把 `serial` 作为完整实体联调。
- 跨网络使用需要 HTTPS 或私有 VPN；不要把 8134 端口直接暴露到公网。
- Token 只保存在手机应用私有设置中，不能写入源码、APK 常量或 GitHub。
- 取物照片和 30 天清理由盒端后端负责；手机只读取记录，不把照片上传到云端。
- 当前 APK 尚未证明已经连接真实松果 CAM、真实 ESP32 或真实摄像头。
