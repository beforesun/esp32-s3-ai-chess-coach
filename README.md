# ♟️ ESP32-S3 AI 国际象棋语音教练（新手友好 · 免打板版）

[![CI & Firmware Auto-Build](https://github.com/beforesun/esp32-s3-ai-chess-coach/actions/workflows/ci-and-firmware.yml/badge.svg)](https://github.com/beforesun/esp32-s3-ai-chess-coach/actions/workflows/ci-and-firmware.yml)
![Hardware](https://img.shields.io/badge/Hardware-ESP32--S3%20CAM-blue)
![Engine](https://img.shields.io/badge/Engine-Stockfish-green)
![AI](https://img.shields.io/badge/AI-DeepSeek%20API-purple)
![License](https://img.shields.io/badge/License-MIT-yellow)

> **给每一位热爱实体棋盘的国际象棋爱好者**：  
> 厌倦了整天盯着手机和电脑屏幕下棋？本项目带你从零开始，亲手组装一个架在真实棋盘上方的 **AI 国际象棋语音教练盒子**——你像平时一样在实体棋盘上走子，按下按钮，它就能看懂局面、用顶级引擎算出最佳走法，并通过小喇叭用语音和你对弈、复盘、指导提升。
>
> **💰 预算与耗时预期**：全套电子模块 + 面包板 + 支架约 **¥100–¥150**（不含实体棋盘），DeepSeek 每盘棋约 **几分钱**；全程免画板、尽量免焊接、免装 C 编译环境，新手一个周末 **1–2 小时** 即可装好开下。

---

## 为什么做这个版本？

这个项目不仅是为了得到一台陪练机器，更希望给国际象棋爱好者带来 **一举三得的乐趣**：
- **动手造硬件**：不用学画电路板、尽量免焊接，拿着现成的物料清单，像搭积木一样在面包板上组装出自己的训练盒子；
- **入门学软件**：跟着零基础、按部就班的步骤跑通后台和固件，轻松跨出软件与 AI 应用的第一步；
- **实战涨棋力**：回到最舒服的实体木质棋盘上练棋，随时听 AI 教练点出漏招和好棋。

相比原版教程，本仓库做了 3 项专门为个人复刻降低门槛的改造：
1. **免打板、免复杂芯片**：去掉定制电路板、IO 扩展芯片和锂电池电路，直接用常见模块 + 面包板 + USB-C 供电即可跑通。
2. **国内直连、极低成本**：将 AI 接口替换为 **DeepSeek 官方 API**，国内无需代理，下一盘 30 步的棋大约只需几分钱人民币。
3. **支持放云端，下棋不用开电脑**：配套一键 Docker 部署方案，既可以跑在自己的 Windows / Mac 电脑上，也可以部署到云服务器——插电连 Wi-Fi 就能独立开下。

---

## 它是怎么工作的？

用最直白的话来说，整套机器就是给你的实体棋盘配齐了 **“眼睛、耳朵、嘴巴”** 和 **“大脑”**：

```mermaid
flowchart LR
    subgraph Box["你的桌面硬件盒子 (ESP32-S3 CAM)"]
        CAM["👀 眼睛：摄像头俯拍棋盘"]
        MIC["👂 耳朵：麦克风听你提问"]
        SPK["🗣️ 嘴巴：小喇叭语音指导"]
        BTN["🔘 按钮：走完棋按一下"]
    end

    subgraph Brain["后台服务 (放在你电脑或云服务器上)"]
        HOST["核心管家 (Python 后端)"]
        SF["🧠 棋力大脑：Stockfish 引擎"]
        WEB["📱 手机/电脑实时镜像页"]
    end

    subgraph AI["AI 教练 (DeepSeek API)"]
        VIS["看懂棋盘走了哪一步"]
        COACH["组织通俗易懂的教练点评"]
        VOICE["听懂语音 & 合成教练声音"]
    end

    Box -- "连 Wi-Fi 自动收发画面与语音" --> HOST
    WEB <--> HOST
    HOST <--> SF
    HOST <--> AI
```

1. **你走一步棋，按一下按钮**：硬件盒子的摄像头拍下棋盘，通过 Wi-Fi 发给后台；
2. **后台算棋 + 生成点评**：AI 看懂你走了哪一步，Stockfish 引擎判断这步棋好不好并算出应对，AI 教练把思路组织成口语化的语音；
3. **小喇叭播报**：硬件盒子自动把教练的声音放出来，告诉你下一步怎么走或刚才哪步可以更好。

---

## 五步从零复刻指南

即使你之前没写过代码、没玩过单片机，按下面 5 个步骤一步一步来，也能完整复刻出来。

> 💡 **完全不会编程也没关系！**  
> 凡是涉及软件安装、配置修改、命令行执行或固件烧录的步骤，你都不需要自己手敲代码——直接把**本仓库的网址**提交给 **Antigravity（反重力）、Codex、WorkBuddy、DeepSeek** 等 AI 工具，让它们照着本仓库的文档帮你一步步执行就行。

### 第一步：照单采购物料
不需要任何定制零件，全部可以直接网购现成模块（核心电子件只有 5 样：ESP32-S3 摄像头开发板、数字麦克风、小功放、小喇叭、轻触按键，加上面包板、杜邦线、1 颗下拉电阻和俯拍支架）。

- 查看图文选型说明与避坑要点：[docs/BOM.md](docs/BOM.md)
- 直接复制电商搜索关键词下单：[bom/shopping_list.txt](bom/shopping_list.txt)

> **新手小贴士**：下单麦克风（INMP441）和功放（MAX98357A）时，尽量选**“已焊好排针”**的版本，这样全程不用电烙铁，直接插面包板就行。

---

### 第二步：像搭积木一样接好硬件
把开发板、麦克风、功放、小喇叭和按钮用杜邦线插在 830 孔面包板上即可。

- 完整接线图与逐针脚对照表：[docs/HARDWARE.md](docs/HARDWARE.md)

**接线时务必记住这 3 个防踩坑要点**：
1. **USB 线插对口**：开发板有两个 USB-C 口，务必插在标注 **UART** 的那个口（不要插 OTG 口），否则音频无法工作。
2. **记得插下拉电阻**：在 `GPIO3`（麦克风的 `SD` 脚）和 `GND` 之间插一颗 `100kΩ` 电阻，避免偶尔无法开机。
3. **电源给足**：用普通 `5V/2A` 手机充电头或电脑主板后置 USB 口供电，防止拍照发声时供电不足重启。

---

### 第三步：把后台“大脑”跑起来（电脑或云服务器二选一）
前往 [DeepSeek 开放平台](https://api-docs.deepseek.com/) 注册并申请一个 API Key（充值 ¥10 就能下很久），然后任选一种方式启动后台：

#### 方式 A：Docker 一键启动（最推荐 · Mac / Windows / 云服务器通用）
已经为你打包好内置 Python 与 Stockfish 引擎的 Docker 配置，不用自己折腾环境：
```bash
cp .env.example .env           # 打开 .env，填入 DEEPSEEK_API_KEY（放公网建议同时填 COACH_API_TOKEN）
docker compose up -d --build   # 一键启动后台
```

#### 方式 B：直接在自己电脑上运行（Windows / macOS / Linux）
1. 安装 Stockfish 引擎：macOS 直接运行 `brew install stockfish`；Windows 去官网下载解压并记下 `.exe` 路径。
2. 在 `host/` 目录安装依赖并启动：
   ```bash
   cd host
   python -m venv .venv
   .\.venv\Scripts\python -m pip install -r requirements.txt   # macOS/Linux 改用 ./.venv/bin/pip
   cp config.example.yaml config.yaml
   ```
   设置环境变量 `DEEPSEEK_API_KEY` 后运行 `python -m chess_coach`。

启动成功后，在浏览器打开 `http://<本机或云服务器IP>:8000`，能看到棋盘镜像页面就说明后台跑通了！  
- 详细部署步骤、成本说明与排错指南：[docs/SOFTWARE_SETUP.md](docs/SOFTWARE_SETUP.md)

---

### 第四步：给硬件盒子写入程序 & 手机配网
**不用自己装复杂的 C 语言编译环境**——本仓库已配置 GitHub Actions 自动编译（提供 **N16R8 16MB** 和 **N8R8 8MB** 两个单文件 `.bin` 固件包）：

1. **写入固件（二选一）**：
   - **新手推荐（免装 ESP-IDF）**：在仓库的 **Actions / Releases** 下载对应开发板的单文件固件（`esp32s3-chess-coach-n16r8.bin` 或 `n8r8.bin`），用数据线连接开发板 **UART 口**，通过浏览器打开 [ESP Launchpad / Espressif Web Flasher](https://espressif.github.io/esptool-js/)（或 `esptool.py write_flash 0x0 固件.bin`）一键写入 `0x0` 地址即可；
   - **开发者本地编译**：如已安装 [ESP-IDF](https://docs.espressif.com/projects/esp-idf/zh_CN/latest/esp32s3/get-started/)，执行 `cd firmware && idf.py set-target esp32s3 && idf.py build flash`。
2. **手机网页配网**：
   - 烧录完成后首次开机，开发板会自动发射名为 **`ChessCoach-Setup`** 的 Wi-Fi 热点；
   - 用手机连上 **`ChessCoach-Setup`**，浏览器打开 **`http://192.168.4.1`**；
   - 在手机网页里填入你家的 **2.4GHz Wi-Fi 名称/密码**、**后台服务器地址**（电脑局域网 IP 或云服务器地址）以及可选的公网 **API 令牌**，点击 **“保存并重启联网”** 即可！
   - *以后换 Wi-Fi 或切换云服务器？* 只需**按住实体按键再通电开机**，即可随时重新呼出 `ChessCoach-Setup` 手机配网页面。

---

### 第五步：拿起来就能下！（全程免开手机/网页）
插上电、连上 Wi-Fi 后，你**不需要打开任何网页、小程序或手机 App**，直接对着实体棋盘和硬件盒子上的**那一颗实体按键（`GPIO21`）**就能完成一整盘棋的开局、走子、提问、悔棋和复盘。

#### 🔘 实体按键用法（一表看懂）

| 按法 | 作用 | 你会听到 |
| --- | --- | --- |
| **短按 1 下**（< 0.5 秒） | 第一次按下**开始语音开局**；对局中**拍照识谱 / 确认走子** | 引导开局 / 点评你的棋并报出下一步 |
| **按住说话**（≥ 0.5 秒） | 随时**提问或下语音指令**（要提示、问原因、悔棋、新开一局等） | 轻 **“哔”** 一声后录音 4 秒，随后中文语音回答 |
| **快速双击** | **重播上一句**（没听清走哪步时用） | 把刚才那句教练语音再说一遍 |
| **按住再通电/复位** | **重新配网**（换 Wi-Fi 或切换后台地址时用） | 发射 `ChessCoach-Setup` 热点 |

> **小提醒**：**已取消**以前容易误触的“长按 5 秒自动重开”，想重开一局只需**按住说话说“新开一局”**。

#### ♟️ 30 秒盲操开局流程
1. **架好盒子、插上电**：摄像头俯拍对准实体棋盘，让 64 个格子完整入镜（尽量避开强光反光），盒子会自动连上你保存的 Wi-Fi。
2. **短按 1 下实体按键**：听到 *“你好！你想执白还是执黑？”*。
3. **直接说话（不用按按键！）**：
   - 每次开局问答说完后，盒子会自动开麦听 4 秒；
   - 直接说 **「执白」**（或「执黑」，也兼容「白」「黑」等常见口音/同音词）；
   - 等它问难度时，直接说 **「新手」「简单」「中等」或「困难」**；
   - 听到 *“你执白，中等难度，请走棋。”* 就正式开下了！
4. **正常下棋**：你走完一步棋 → **短按 1 下** → 听教练点评并报出它的走法 → 按它说的帮它把棋子移好 → 轮到你继续。
5. **随时互动**：想问“为什么这步不好”或“给个提示”，**按住按键听到“哔”声后说话**；没听清就**双击重播**。

#### 🔧 首次体检与常见避坑（可选）
- **USB 串口逐项体检**：不连 Wi-Fi 也能通过数据线测通通信、拍照、录音和喇叭：
  ```bash
  python -m chess_coach.usb_board --port COMx ping     # 测通信
  python -m chess_coach.usb_board --port COMx capture  # 测拍照（自动还原串口换行）
  python -m chess_coach.usb_board --port COMx record   # 测录音
  python -m chess_coach.usb_board --port COMx tone     # 测喇叭发声
  ```
- **按键按了没反应？**：常见的 4 脚轻触按键内部两两直通，**一定要接对角线的两个脚**到 `GPIO21` 和 `GND`。
- **连不上家里的 Wi-Fi？**：ESP32-S3 **只支持 2.4GHz Wi-Fi**，不支持 5GHz。
- **想看棋盘镜像或标定？**：也可以随时用浏览器打开 `http://<电脑或服务器IP>:8000` 辅助查看。

#### 🗣️ 常用中文语音口令速查表（同时兼容英文）

| 场景 | 你可以直接对盒子说 | 效果 |
| --- | --- | --- |
| **开局设置** | `执白` / `执黑`、`新手` / `简单` / `中等` / `困难` | 选择执子颜色与教练棋力 |
| **切换模式** | `教练模式` / `对弈模式` | 开启或关闭实时点评 |
| **要提示** | `给个提示` / `怎么走` | 分 3 级由浅入深给提示（策略→棋子→具体走法） |
| **复盘提问** | `为什么这步不好` / `如果我走 Nf3 会怎样` | 结合 Stockfish 引擎给出中文口语讲解 |
| **悔棋** | `悔棋`（退一步）/ `悔一回合`（退两步） | 撤回走法并语音提示把棋子放回原位 |
| **升变与确认** | `升变后`（或车/象/马）、`确认走子`、`再说一遍` | 兵升变选择、手动确认或重播上一句语音 |

---

## 面向开发者的进阶与二次开发

如果你具备嵌入式或 Python 开发经验，想在这个项目基础上继续改造、优化或提 PR，以下是仓库结构与底层改动文档：

```text
.
├── LICENSE                                # MIT 开源协议（含第三方组件 GPL/Apache 说明）
├── Dockerfile / docker-compose.yml        # 跨平台一键容器化部署（内置 Stockfish）
├── .env.example                           # 环境变量配置模板
├── bom/
│   └── shopping_list.txt                  # 纯文本采购清单
├── docs/
│   ├── BOM.md                             # 物料清单与选型说明
│   ├── HARDWARE.md                        # 面包板接线图、引脚对照与硬件避坑
│   ├── SOFTWARE_SETUP.md                  # 后端与固件部署、成本分析与排错
│   ├── FIRMWARE_BREADBOARD_PATCH.md       # 免 MCP23017 固件改造原理（GPIO21/GPIO47）
│   └── DEEPSEEK_MIGRATION.md              # OpenAI -> DeepSeek 后端代码改造说明
├── firmware/                              # ESP-IDF 固件源码（已集成免 MCP23017 补丁）
└── host/                                  # Python FastAPI 后端 + Web 镜像页 + pytest 单测
```

### 后续规划（欢迎共建）
- [x] 免 MCP23017 面包板固件改造与实测文档
- [x] DeepSeek API 后端全链路适配（视觉 + 教练 + ASR + TTS）
- [x] 跨平台 Docker 一键部署（支持 Mac / Windows / 云服务器）
- [x] 全中文语音交互提示词与开局语音指令适配（`session.py` / `conversation.py` / `commands.py` / `speech_lines.py`）
- [x] 单按键盲操交互（短按拍照/确认、按住≥0.5秒对讲提问、双击重播，移除误触的 5 秒长按重开）
- [x] 语音链路调优（云端 DeepSeek ASR 直通、TTS 防破音限幅、去除重复套话与 `an illegal move` 误替换、支持中文同音词识别）
- [x] 固件端手机网页配网（`ChessCoach-Setup` SoftAP + NVS 持久化 + Bearer Token 云端鉴权）
- [ ] 本地 OpenCV 棋盘自动裁切与帧差触发，进一步提升识谱率并减少无效 API 调用
- [ ] 可选纯离线方案：Piper TTS + whisper.cpp STT + OpenCV 标定检测

欢迎提交 Issue 分享你的复刻经验，或提交 Pull Request 一起把这套工具做得更适合全球国际象棋爱好者！

---

## 致谢、改动声明与开源协议（Credits & License）

### 1. 原项目署名（Upstream Attribution）
本项目基于 How2Electronics 发布的开源项目 [DIY AI Chess Coach using ESP32-S3 CAM & OpenAI](https://how2electronics.com/diy-ai-chess-coach-using-esp32-s3-cam-openai/)（`H2E AI Chess Coach`）进行二次开发。  
**本仓库为独立的个人/社区改造版，与 How2Electronics 无官方隶属或背书关系。**

### 2. 相比原版的主要改动（Modifications）
- **硬件与固件**：移除定制载板（H2E Core）与 MCP23017 依赖，将 `firmware/main/board_config.h` 与 `firmware/main/audio_diag.c` 改写为免打板面包板直连方案（`GPIO21` 按键 + `GPIO47` 功放使能）。
- **后端服务**：新增 DeepSeek API 全链路适配（`deepseek-flash` 关闭思考模式 + `/v1/tools/asr` + `/v1/tools/tts`），同时保留原有 OpenAI / Gemini / 本地 OpenCV 降级链路。
- **部署与文档**：新增跨平台 `Dockerfile` 与 `docker-compose.yml`（内置 Stockfish），并独立编写面向国际象棋爱好者的复刻指南、接线与 BOM 文档（未搬运原教程网页图文及定制 PCB 文件）。

### 3. 开源协议（License）
- **应用源码**：`firmware/` 与 `host/chess_coach/` 源码沿用原项目 **MIT License**，完整版权声明与许可条款见根目录 [LICENSE](./LICENSE)。
- **第三方组件**：本仓库不包含第三方二进制或模型权重，运行所需的第三方依赖遵循其各自协议：
  - `python-chess`（`chess`）：GPL-3.0-or-later
  - `Stockfish`：GPL-3.0
  - `ESP-IDF` / `espressif/esp32-camera`：Apache-2.0
  - 若对外分发已打包上述 GPL 组件的完整镜像或软硬件成品，请依法遵守 GPL-3.0 协议要求。

### 4. 免责声明（Disclaimer）
本项目按“现状”（AS IS）提供，不作任何明示或暗示的担保。DIY 硬件接线供电安全、第三方云端 API 费用及合规使用均由使用者自行负责。
