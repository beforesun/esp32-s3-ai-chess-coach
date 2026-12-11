# 软件部署与排错指南

后端服务（`host/`）既可以部署在**本地电脑（Windows / macOS / Linux，与 ESP32-S3 同局域网）**，也可以直接部署在**云服务器（推荐 Docker 一键部署，下棋时无需开机）**。服务端运行 Python FastAPI 与自托管 Stockfish 引擎，AI 推理调用 DeepSeek API（保留 OpenAI / Gemini / 自托管 Piper & whisper.cpp 降级链路）。

---

## 一、上位机部署步骤（Host）

### 1. 准备 Python 3.13 环境
建议在 `host/` 目录下创建独立虚拟环境并安装核心依赖：

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install fastapi uvicorn python-chess httpx numpy opencv-python pyyaml
```

### 2. 安装 Stockfish 引擎（免费开源；使用 Docker 部署可跳过）
- **macOS**：`brew install stockfish`（自动加入 `PATH`，`config.yaml` 中 `stockfish.path` 留空即可）。
- **Ubuntu / Debian 云服务器**：`sudo apt install stockfish`（位于 `/usr/games/stockfish`，填入 `config.yaml` 或软链到 `/usr/local/bin/stockfish`）。
- **Windows**：前往 [Stockfish 官方下载页](https://stockfishchess.org/download/) 下载解压，将可执行文件完整路径（例如 `'C:\stockfish\stockfish.exe'`）填入 `host/config.yaml`。

> **兜底机制**：未配置 Stockfish 时，后端会自动降级为内置 2 层搜索极小极大算法；Stockfish 19 拒绝低 Elo（800/1200）时会自动回退至 `Skill Level`（0/3/10/16）。

### 3. 配置 DeepSeek API Key
复制配置模板并设置环境变量（不要将真实 Key 提交到 Git）：

```bash
cp host/config.example.yaml host/config.yaml
```

```powershell
# Windows PowerShell 示例
$env:DEEPSEEK_API_KEY = "sk-xxxxxxxxxxxxxxxx"
```

### 4. 启动 FastAPI 服务并放行防火墙
在 `host/` 目录下运行（默认监听 `0.0.0.0:8000`，确保 ESP32-S3 可通过局域网或公网访问）：

```bash
python -m chess_coach
```

> 如使用 **Docker（本地或云服务器通用）**，在项目根目录执行 `cp .env.example .env`（填入 `DEEPSEEK_API_KEY`）后运行 `docker compose up -d --build` 即可，镜像已自动内置 Stockfish 与全部 Python 依赖。若部署在公网云服务器，建议在前面配置 Nginx 反向代理/鉴权并按需限制安全组端口。

在系统防火墙（或云服务器安全组）中放行对应端口（默认 `8000`），并通过浏览器访问 `http://<本机或云服务器IP>:8000/docs` 确认接口正常。

### 5. 运行自动化测试（可选）
上游工程在 `host/tests/` 下自带 pytest 测试套件和 `device_sim.py` 设备模拟器，修改后端代码后可在无硬件条件下直接验证：

```bash
cd host
pytest
```

---

## 二、固件烧录步骤（Firmware）

1. 复制 `firmware/main/wifi_secrets.example.h` 为 `firmware/main/wifi_secrets.h`，填入 Wi-Fi 账号密码。
2. 编辑 `firmware/main/board_config.h`：
   - 将 `BOARD_HOST_URL` 修改为服务端地址与端口（局域网电脑如 `http://192.168.1.100:8000`，云服务器则填公网 IP 或域名）；
   - 如使用 8MB Flash（N8R8）开发板，将 `BOARD_FLASH_SIZE_MB` 改为 `8`。
3. 在 ESP-IDF 终端中编译并烧录（USB-C 插在 **UART 口**）：
   ```bash
   cd firmware
   idf.py set-target esp32s3
   idf.py build flash monitor
   ```

---

## 三、成本对比（按单局 30 步估算）

| 方案 | 视觉 + 教练文本 | 语音（ASR + TTS） | 单局估算成本 |
| --- | --- | --- | --- |
| 原版 OpenAI 方案 | `gpt-6.2-sol` + `gpt-4o-mini` | `gpt-4o-mini-transcribe` + `gpt-4o-mini-tts` | 约 \$0.18–\$0.28（¥1.3–¥2.0） |
| **本仓库 DeepSeek 方案** | `deepseek-flash`（关闭 Thinking Mode） | `/v1/tools/asr` + `/v1/tools/tts` | **几分钱人民币** |
| 混合/离线降本方案 | 本地 OpenCV 标定检测（`llm.provider: none`） | 本地 `whisper.cpp` + `Piper TTS` | 接近 ¥0 |

---

## 四、已知坑点与排错

1. **N8R8 开发板摄像头与音频拒绝初始化**
   - 原因：`board_status.c` 会强制比对芯片实际 Flash 容量与 `BOARD_FLASH_SIZE_MB`（默认 `16`），不匹配则锁死外设初始化。
   - 解决：在 `board_config.h` 将 `BOARD_FLASH_SIZE_MB` 改为 `8`。

2. **DeepSeek 回复正文为空**
   - 原因：`deepseek-flash` 若默认开启 Thinking Mode，原代码 `max_completion_tokens=80` 会被思考 token 占满。
   - 解决：请求体显式关闭 Thinking Mode（详见 [DEEPSEEK_MIGRATION.md](./DEEPSEEK_MIGRATION.md)）。

3. **单次语音播报被丢弃**
   - 原因：`host_link.c` 播报前将整段 WAV 下载至 PSRAM（上限 1MB，对应 16kHz 16-bit 单声道约 32 秒）。
   - 解决：在教练提示词中限制回复简洁（2–3 句话以内），避免超长语音。

4. **视觉识谱误判**
   - 建议将俯拍支架调低，让 64 格棋盘尽量占满画面中心且光线均匀无强烈反光；必要时可在后端用 OpenCV 裁切掉棋盘外桌面后再送入视觉模型。
