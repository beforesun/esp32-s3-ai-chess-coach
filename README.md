# ESP32-S3 AI Chess Coach (Breadboard + DeepSeek Edition)

基于 **ESP32-S3 CAM + Stockfish + DeepSeek API** 的实体国际象棋 AI 语音教练方案。

本仓库在 How2Electronics 原版 [DIY AI Chess Coach](https://how2electronics.com/diy-ai-chess-coach-using-esp32-s3-cam-openai/) 基础上，针对个人低成本复刻与二次开发进行了两项核心改造：

1. **免打板极简硬件**：去掉定制载板（H2E Core）、MCP23017 IO 扩展芯片、锂电池及充放电升压电路，改用 **830 孔面包板 + USB-C 5V 供电 + 直连 GPIO**，所有器件均可直接网购现成模块。
2. **国内直连低成本 AI 后端**：将原版 OpenAI 视觉 / 文本 / STT / TTS 链路迁移至 **DeepSeek 官方 API**（`deepseek-flash` + `/v1/tools/asr` + `/v1/tools/tts`），单局 30 步成本从约 \$0.22 降至几分钱人民币，且原生支持中英文语音交互。

---

## 系统架构

```mermaid
flowchart LR
    subgraph Hardware["ESP32-S3 CAM (免打板面包板)"]
        CAM["OV2640 俯拍棋盘"]
        MIC["INMP441 I2S 麦克风 (3.3V)"]
        AMP["MAX98357A 功放 + 喇叭 (5V)"]
        BTN["轻触按键 (GPIO21 / GND)"]
    end

    subgraph Host["服务端 (Python FastAPI · 本地电脑或云服务器)"]
        API["FastAPI + Session 状态机"]
        SF["Stockfish (自托管 UCI 引擎)"]
        WEB["Web 镜像与标定页"]
    end

    subgraph Cloud["AI 服务 (DeepSeek API)"]
        VIS["Vision: deepseek-flash"]
        LLM["Coach: deepseek-flash"]
        ASR["STT: /v1/tools/asr"]
        TTS["TTS: /v1/tools/tts"]
    end

    Hardware -- "HTTP 轮询 (400ms) / 上传图音 / 拉取 WAV" --> API
    WEB <--> API
    API <--> SF
    API <--> Cloud
```

- **单向主动轮询**：ESP32-S3 连入 Wi-Fi 后，周期轮询后端服务 `GET /api/device/pending`（后端既可跑在局域网电脑，也可直接部署在云服务器），按需触发拍照、录音或拉取整段 16kHz 单声道 WAV 语音播报。
- **半双工防回声**：麦克风（INMP441）与功放（MAX98357A）复用 I2S0 的 BCLK/WS（GPIO19/20），固件层通过互斥状态严格隔离播报与拾音。

---

## 目录结构

```text
.
├── LICENSE                                # MIT 开源协议（含第三方组件 GPL/Apache 说明）
├── README.md                              # 项目总览与快速开始
├── bom/
│   └── shopping_list.txt                  # 纯文本采购清单（含电商关键词）
├── docs/
│   ├── BOM.md                             # 完整物料清单与选型要点
│   ├── HARDWARE.md                        # 免打板面包板接线图、引脚对照与硬件避坑
│   ├── SOFTWARE_SETUP.md                  # 上位机部署、Stockfish 配置、成本与排错
│   ├── DEEPSEEK_MIGRATION.md              # OpenAI -> DeepSeek 后端代码改造指南
│   └── FIRMWARE_BREADBOARD_PATCH.md       # 去 MCP23017 面包板固件改造指南
├── firmware/                              # ESP-IDF 固件（已集成免 MCP23017 面包板补丁）
│   └── main/
│       ├── audio_diag.c                   # 已改写为 GPIO21 按键 + GPIO47 功放使能
│       ├── board_config.h                 # 已适配免 MCP23017 引脚配置
│       ├── wifi_secrets.example.h         # Wi-Fi 配置模板（复制为 wifi_secrets.h 使用）
│       └── ...
└── host/                                  # Python FastAPI 上位机 + Web 镜像页 + 单元测试
    ├── chess_coach/                       # 核心状态机、Stockfish 引擎、视觉与语音模块
    ├── fixtures/                          # 视觉测试样图
    ├── tests/                             # pytest 自动化测试套件
    ├── config.example.yaml                # 配置文件模板（复制为 config.yaml 使用）
    └── requirements.txt                   # Python 依赖列表
```

> **当前代码状态**：
> - `firmware/` 已完整应用**免 MCP23017 面包板固件补丁**（`GPIO21` 按键输入 + `GPIO47` 功放使能），可直接用 ESP-IDF 编译烧录。
> - `host/` 已完整应用 **DeepSeek API 后端补丁**（`deepseek-flash` 关闭思考模式 + `/v1/tools/asr` + `/v1/tools/tts`，同时保留 OpenAI / Gemini / 本地 Piper & OpenCV 降级链路）。

---

## 快速开始

### 方式 A：Docker 一键部署（推荐 · Mac / Windows / 云服务器通用）
镜像已内置 Python 3.13 与 Linux 版 Stockfish，无需手动安装棋类引擎：
```bash
cp .env.example .env        # 填入 DEEPSEEK_API_KEY
docker compose up -d --build
```
启动后访问 `http://<本机或云服务器IP>:8000` 即可打开棋盘镜像页。若部署到云服务器，将固件 `board_config.h` 中的 `BOARD_HOST_URL` 指向云服务器地址即可脱离电脑独立使用。

### 方式 B：本地直接运行（Windows / macOS / Linux）
1. **采购与接线**：参照 [docs/BOM.md](docs/BOM.md) 备齐模块，按 [docs/HARDWARE.md](docs/HARDWARE.md) 完成面包板接线（注意 **USB-C 必须插 UART 口**，且 **GPIO3 接 100kΩ 下拉电阻**）。
2. **部署上位机**：
   ```bash
   cd host
   python -m venv .venv
   .\.venv\Scripts\python -m pip install -r requirements.txt   # macOS/Linux 用 ./.venv/bin/pip
   cp config.example.yaml config.yaml
   ```
   安装 Stockfish（macOS 执行 `brew install stockfish`，Linux 执行 `apt install stockfish`，Windows 下载后将路径写入 `host/config.yaml`），设置 `DEEPSEEK_API_KEY` 环境变量后运行：
   ```bash
   python -m chess_coach
   ```
3. **烧录固件**：复制 `firmware/main/wifi_secrets.example.h` 为 `firmware/main/wifi_secrets.h` 填入 Wi-Fi 信息，在 `board_config.h` 中填写上位机 IP（或云服务器地址）并核对 Flash 容量（N16R8 为 16MB，N8R8 需改为 8MB），执行：
   ```bash
   cd firmware
   idf.py set-target esp32s3 && idf.py build flash
   ```
4. **硬件单测（免 Wi-Fi）**：烧录后可通过串口先单独验证摄像头、麦克风与功放：
   ```bash
   python -m chess_coach.usb_board --port COMx ping
   python -m chess_coach.usb_board --port COMx capture
   python -m chess_coach.usb_board --port COMx record
   python -m chess_coach.usb_board --port COMx tone
   ```

---

## 路线图与欢迎改进的方向

- [x] 集成完整 `firmware/`（含免 MCP23017 面包板补丁）与 `host/` 双端可运行源码
- [x] 合并 DeepSeek API 后端补丁（`deepseek-flash` + `/v1/tools/asr` + `/v1/tools/tts`）
- [ ] 全中文语音交互提示词与开局语音指令适配（`session.py` / `conversation.py`）
- [ ] 本地 OpenCV 棋盘自动裁切与帧差触发，减少无效视觉 API 调用
- [ ] 可选纯离线方案：Piper TTS + whisper.cpp STT + OpenCV 标定检测

欢迎提交 Issue 或 Pull Request 完善硬件适配、视觉识别精度与中文教练体验。

---

## 致谢、改动声明与开源协议（Credits & License）

### 1. 原项目署名（Upstream Attribution）
本项目基于 How2Electronics 发布的开源项目 [DIY AI Chess Coach using ESP32-S3 CAM & OpenAI](https://how2electronics.com/diy-ai-chess-coach-using-esp32-s3-cam-openai/)（`H2E AI Chess Coach`）进行二次开发。  
**本仓库为独立的个人/社区改造版，与 How2Electronics 无官方隶属或背书关系。**

### 2. 相比原版的主要改动（Modifications）
- **硬件与固件**：移除定制载板（H2E Core）与 MCP23017 依赖，将 `firmware/main/board_config.h` 与 `firmware/main/audio_diag.c` 改写为免打板面包板直连方案（`GPIO21` 按键 + `GPIO47` 功放使能）。
- **上位机后端**：新增 DeepSeek API 全链路适配（`deepseek-flash` 关闭思考模式 + `/v1/tools/asr` + `/v1/tools/tts`），同时保留原有 OpenAI / Gemini / 本地 OpenCV 降级链路。
- **部署与文档**：新增跨平台 `Dockerfile` 与 `docker-compose.yml`（内置 Stockfish），并独立编写面向面包板复刻的接线、BOM 与部署文档（未搬运原教程网页图文及定制 PCB 文件）。

### 3. 开源协议（License）
- **应用源码**：`firmware/` 与 `host/chess_coach/` 源码沿用原项目 **MIT License**，完整版权声明与许可条款见根目录 [LICENSE](./LICENSE)。
- **第三方组件**：本仓库不包含第三方二进制或模型权重，运行所需的第三方依赖遵循其各自协议：
  - `python-chess`（`chess`）：GPL-3.0-or-later
  - `Stockfish`：GPL-3.0
  - `ESP-IDF` / `espressif/esp32-camera`：Apache-2.0
  - 若对外分发已打包上述 GPL 组件的完整镜像或软硬件成品，请依法遵守 GPL-3.0 协议要求。

### 4. 免责声明（Disclaimer）
本项目按“现状”（AS IS）提供，不作任何明示或暗示的担保。DIY 硬件接线供电安全、第三方云端 API 费用及合规使用均由使用者自行负责。
