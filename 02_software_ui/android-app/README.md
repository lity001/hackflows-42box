# 42Box Android App（方案 2）

这是当前 `02_software_ui` 主项目的手机管理端。应用显示名称为 **42Box**，启动图标使用 42 / 42BOX 标志。手机 App 通过电脑后端工作，不直接连接 ESP32。

手机 App 的默认连接链路：

```text
42Box Android App → backend.py 的旧版兼容接口 :8765 → 42Box 当前业务逻辑
                                      └→ 旧版 CAM/串口轮询队列
```

盒端后端仍负责库存记忆、语音、门控制、取物确认、照片记录和 30 天清理。旧版接口只提供库存和柜门队列；完整历史和抓拍记录可以在电脑网页端查看。

## 当前接口模式

App 首次使用默认勾选 **“使用 42Box 兼容接口（8765）”**，兼容你提供的 `app-debug.apk.1` 和 `HackFlows_old.zip`：

- `GET /health`
- `GET /inventory`
- `POST /inventory`
- `POST /inventory/query`
- `POST /inventory/update`
- `POST /doors/open`
- `POST /doors/close`
- `GET /serial/next`
- `POST /serial/ack`
- `POST /serial/fail`
- `POST /serial/wait`

当前 App 的“服务器设置”可以取消勾选兼容开关，切换到新版 Agent 接口：

- `GET /agent/status`
- `GET /agent/inventory`
- `POST /agent/command`
- `POST /agent/inventory`

新版接口需要 `Authorization: Bearer <AGENT_API_TOKEN>`；旧版 8765 兼容接口不需要 Token，但建议只在可信局域网使用。

## 构建条件

本工程需要 Android Studio、JDK 17、Android SDK 35 和 Android Gradle Plugin 8.9.2。当前仓库未提交 Gradle 缓存、`build/` 目录或旧 APK。

在 Android Studio 中打开：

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

仓库还提供 GitHub Actions 工作流 `.github/workflows/build-android-apk.yml`。没有本地 Android SDK 时，可以在 GitHub Actions 运行 `Build Android debug APK`，再从 Actions artifact 下载 APK。

## 首次连接 42Box 兼容接口

1. 在运行 `backend.py` 的电脑上启动模拟后端：

   ```powershell
   cd 02_software_ui
   $env:HARDWARE_MODE = "sim"
   $env:LEGACY_HOST = "0.0.0.0"
   $env:LEGACY_PORT = "8765"
   python backend.py
   ```

2. 手机和电脑连接同一个可信 Wi-Fi。
3. 查看电脑局域网 IPv4 地址，例如 `192.168.1.23`。
4. 安装并打开 42Box，点击右上角圆点或“我的”页面里的“服务器设置”。
5. 勾选“使用 42Box 兼容接口（8765）”。
6. 地址填写：`http://192.168.1.23:8765`。
7. 点击“保存并连接”，页面显示“42Box 已连接”后点击“刷新”。

Windows 防火墙如果弹窗询问 Python 网络访问权限，需要允许当前专用网络访问。不要把 8765 端口直接暴露到公网。

## 安全流程

- “打开”和“关闭”只发送柜门队列请求。
- 开门不会自动减少库存。
- 存入和取出必须分别确认。
- 旧版接口的取出请求也会走当前后端的用户确认、库存记忆和取物照片逻辑。
- 旧版接口没有门磁查询接口，实际门状态仍以 CAM/ESP32 回报为准；没有回报时不能把队列成功当成门已打开。

## 当前边界

- `sim` 表示模拟柜门；兼容队列可以被 CAM/串口轮询，但这不证明真实硬件已经联调。
- `SERIAL_PROTOCOL=esp32-idf61-control-aa-v1` 可以用于已检查的 ESP-IDF 6.1 控制应答，但该固件没有 STATUS/门磁，实体门状态仍可能是“未知”。
- 跨网络使用需要 HTTPS 或私有 VPN。手机 App 不能单独替代盒端电脑。
- 取物照片和 30 天清理由盒端后端负责；当前功能保存本地照片记录，不做人脸身份识别。
- 当前 APK 尚未证明已经连接真实松果 CAM、真实 ESP32 或真实摄像头。
