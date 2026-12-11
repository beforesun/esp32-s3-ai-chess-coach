# 硬件接线指南（免打板面包板版）

本方案省去了原教程的定制载板（H2E Core）、MCP23017 I2C 扩展芯片以及锂电池充放电/升压电路，直接通过 **830 孔面包板 + 杜邦线 + USB-C 5V 供电** 连接所有外设。

---

## 接线拓扑

```mermaid
flowchart LR
    USB["USB-C 供电 (5V UART 口)"] --> ESP["Freenove ESP32-S3 CAM"]
    BTN["瞬时轻触按键 (GPIO21 / GND)"] --> ESP
    MIC["INMP441 麦克风 (3.3V · I2S)"] --> ESP
    ESP --> AMP["MAX98357A 功放 (5V · I2S)"]
    AMP --> SPK["4Ω 3W / 8Ω 2W 扬声器"]
```

---

## 完整引脚对照表

保留了原固件的 I2S 音频引脚定义（GPIO3 / 14 / 19 / 20），并将原本挂在 MCP23017 上的按键与功放使能迁移至避开摄像头与 PSRAM 的空闲引脚（GPIO21 / GPIO47）：

| 外设模块 | 模块引脚 | 连接至 ESP32-S3 / 电源 | 说明 |
| --- | --- | --- | --- |
| **INMP441 麦克风** | `VDD` | `3V3` | **必须接 3.3V，切勿接 5V** |
| **INMP441 麦克风** | `GND` | `GND` | 共地 |
| **INMP441 麦克风** | `L/R` | `GND` | 设为左声道，与固件一致 |
| **INMP441 麦克风** | `SD` | `GPIO3` | **并联 1 颗 100kΩ 下拉电阻到 GND** |
| **INMP441 麦克风** | `SCK` | `GPIO19` | 与功放 `BCLK` 共用时钟线 |
| **INMP441 麦克风** | `WS` | `GPIO20` | 与功放 `LRC` 共用声道时钟线 |
| **MAX98357A 功放** | `VIN` | `5V` | 直接取开发板 USB 5V 供电 |
| **MAX98357A 功放** | `GND` | `GND` | 共地 |
| **MAX98357A 功放** | `DIN` | `GPIO14` | I2S 音频数据输入 |
| **MAX98357A 功放** | `BCLK` | `GPIO19` | 与麦克风 `SCK` 并在同一排插孔 |
| **MAX98357A 功放** | `LRC` | `GPIO20` | 与麦克风 `WS` 并在同一排插孔 |
| **MAX98357A 功放** | `SD` (使能) | `GPIO47`（或悬空） | 接 `GPIO47` 可保留静音控制；悬空则默认常开 |
| **MAX98357A 功放** | `GAIN` | 悬空 | 默认 9dB 增益 |
| **外接扬声器** | `+` / `-` | 功放 `SPKR+` / `SPKR-` | 拧入 MAX98357A 绿色接线端子 |
| **瞬时轻触按键** | 引脚 A | `GPIO21` | 固件开启内部上拉 |
| **瞬时轻触按键** | 引脚 B | `GND` | 按下时拉低 `GPIO21` |

---

## 关键硬件避坑点

1. **USB-C 线必须插在 UART 口**
   - Freenove ESP32-S3 CAM 有两个 USB-C 口（CH343 串口桥接口与原生 USB-OTG 口）。
   - 由于 `GPIO19` 和 `GPIO20` 同时是芯片原生 USB D-/D+ 引脚，使用 **CH343 UART 口** 供电和烧录时，I2S 音频才能正常工作；切勿插到原生 USB-OTG 口。

2. **GPIO3 必须加 100kΩ 下拉电阻**
   - `GPIO3` 属于 ESP32-S3 的 JTAG Strapping 引脚，上电默认浮空。在面包板上将 `GPIO3`（即 INMP441 `SD`）经一颗 100kΩ 电阻接地，可避免偶发启动异常。

3. **供电电流余量**
   - 摄像头拍照、Wi-Fi 传图与 5V 功放发声同时触发时瞬时电流较大，请使用 **5V/2A 充电头** 或电脑主板后置 USB 口供电，防止开发板欠压重启（Brownout）。

4. **兼容开发板摄像头引脚核对**
   - 若使用非 Freenove 品牌的通用 ESP32-S3-WROOM-1 CAM 开发板，请确认 OV2640 DVP 引脚与固件一致：
     `XCLK=15`、`PCLK=13`、`SDA=4`、`SCL=5`、`VSYNC=6`、`HREF=7`。
   - 若使用 **N8R8（8MB Flash）** 而非 **N16R8（16MB Flash）**，务必在 `firmware/main/board_config.h` 中将 `BOARD_FLASH_SIZE_MB` 改为 `8`，否则自检会锁死摄像头与音频初始化。

5. **原教程文档勘误备注**
   - 如仍计划复刻原版带 MCP23017 的定制 PCB：原教程原理图标注 `SCL=GPIO41`，而正文与源码 `board_config.h` 实际使用 `SCL=GPIO42`、`SDA=GPIO47`，飞线或打板请以固件源码为准。
