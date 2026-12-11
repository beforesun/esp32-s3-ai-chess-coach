# DeepSeek API 后端改造指南

原版 `H2E_AI_Chess_Coach` 后端将 OpenAI 请求地址和部分模型名硬编码在 Python 源码中，因此**不能仅修改配置文件**，需同步调整以下 4 处接口调用以完整接入 DeepSeek 官方 API。

---

## 一、四项能力对接清单

| 功能模块 | DeepSeek 接口与模型 | 原源码位置 | 改造要点 |
| --- | --- | --- | --- |
| **棋盘视觉识别** | `POST https://api.deepseek.com/chat/completions`<br>模型：`deepseek-flash` | `host/chess_coach/llm/conversation.py`<br>`_see_with_openai()` (~L461) | 兼容 OpenAI `image_url` Base64 格式；**关闭 Thinking Mode**；勿填不支持图片的 `deepseek-v4-pro` |
| **教练文本点评** | `POST https://api.deepseek.com/chat/completions`<br>模型：`deepseek-flash` | `host/chess_coach/llm/conversation.py`<br>`friendly_line()` (~L267) | 将请求 URL 替换为 DeepSeek，将硬编码的 `gpt-4o-mini` 改为配置驱动的 `deepseek-flash`，**关闭 Thinking Mode** |
| **语音转文字 (STT)** | `POST https://api.deepseek.com/v1/tools/asr` | `host/chess_coach/llm/conversation.py`<br>`_hear_openai()` (~L336) | 原生支持 16kHz 单声道 WAV 且自动识别中英文；移除 `model`/`language` 表单字段，仅上传 `file`，返回 JSON 同样读取 `text` |
| **语音合成 (TTS)** | `POST https://api.deepseek.com/v1/tools/tts` | `host/chess_coach/speech/local_speech.py`<br>`_openai_voice()` (~L271) | 传入 `voice_id`（`tide` 男声 / `stella` 女声）和 `format: "wav"`，直接返回 RIFF WAV，复用原有的 `_to_board_rate()` 16kHz 重采样逻辑 |

---

## 二、必须注意的 3 个技术细节

1. **显式关闭 Thinking Mode**
   - 原代码在 `conversation.py` 中对输出长度做了较紧的限制（如 `max_completion_tokens=80`）。如果 `deepseek-flash` 开启思考模式，输出额度会被推理过程耗尽导致正文为空。
   - 请在请求体中按 [DeepSeek Thinking Mode 文档](https://api-docs.deepseek.com/guides/thinking_mode/) 显式关闭思考模式（如 `thinking: {"type": "disabled"}`），并酌情放宽 `max_tokens`。

2. **保留原有降级链**
   - 建议在 `config.py` / `config.example.yaml` 中新增 `deepseek` Provider 与 `deepseek_api_key`（优先读取环境变量 `DEEPSEEK_API_KEY`），同时保留原版 OpenAI → Gemini → 本地 Piper / whisper.cpp 的回退机制，方便不同用户自由切换。

3. **中文语音交互扩展（可选）**
   - DeepSeek 的 ASR 和 TTS 原生支持中文。如需用中文语音开局与对话，只需将 `host/chess_coach/game/session.py` 中的开局关键词匹配（原版为 `"white"` / `"black"` / `"beginner"` 等英文词）以及 `conversation.py` 中的教练 System Prompt 改为中文即可。
