# 免 MCP23017 面包板固件改造指南

原版 `H2E_AI_Chess_Coach` 固件通过 I2C 扩展芯片 MCP23017（`SDA=GPIO47`, `SCL=GPIO42`）读取按键并控制功放使能（`AMP_EN`）。  
在免打板面包板方案中，只需修改 `firmware/main/board_config.h` 和 `firmware/main/audio_diag.c` 两个文件，即可完全去掉 MCP23017 依赖，同时完整保留 `host_link.c` 的消抖与长按 5 秒重启逻辑。

---

## 一、`firmware/main/board_config.h` 改动要点

1. **启用直连 GPIO 控制功放使能**：
   - `audio_diag.c` 原源码已内置 `#if BOARD_AUDIO_PIN_PA >= 0` 分支。
   - 将 `BOARD_AUDIO_PIN_PA` 设为 `47`（对应 MAX98357A 的 `SD` 引脚；若硬件上选择 `SD` 悬空常开，可保持 `-1` 并移除 MCP23017 写操作）。
2. **新增直连按键引脚定义**：
   ```c
   #define BOARD_BUTTON_PIN   21   // 轻触按键接 GPIO21 与 GND，启用内部上拉
   ```
3. **根据开发板核对 Flash 容量与上位机地址**：
   ```c
   #define BOARD_FLASH_SIZE_MB 16  // 若使用 N8R8（8MB Flash）开发板，务必改为 8
   #define BOARD_HOST_URL      "http://192.168.1.100:8000"  // 改为服务端地址（局域网电脑 IP 或云服务器公网地址）
   ```

---

## 二、`firmware/main/audio_diag.c` 改动要点

1. **替换 `expander_prepare()`**：
   - 注释或移除 I2C / MCP23017 初始化逻辑。
   - 初始化 `GPIO_NUM_21` 为输入模式并开启内部上拉（`GPIO_PULLUP_ENABLE`）：
     ```c
     gpio_config_t btn_cfg = {
         .pin_bit_mask = (1ULL << BOARD_BUTTON_PIN),
         .mode = GPIO_MODE_INPUT,
         .pull_up_en = GPIO_PULLUP_ENABLE,
         .pull_down_en = GPIO_PULLDOWN_DISABLE,
         .intr_type = GPIO_INTR_DISABLE,
     };
     gpio_config(&btn_cfg);
     ```
2. **替换 `expander_button_down()`**：
   - 直接读取 `GPIO_NUM_21` 电平（低电平有效）：
     ```c
     bool expander_button_down(void) {
         return gpio_get_level(BOARD_BUTTON_PIN) == 0;
     }
     ```
3. **功放使能（`AMP_EN`）**：
   - 在 `BOARD_AUDIO_PIN_PA >= 0` 分支下，直接用 `gpio_set_level(BOARD_AUDIO_PIN_PA, enable ? 1 : 0)` 控制功放开关，不再走 I2C 扩展器写寄存器。

---

## 三、编译与烧录验证

```bash
cd firmware
idf.py set-target esp32s3
idf.py build flash monitor
```

烧录完成后，先用串口调试脚本验证硬件（无需配 Wi-Fi）：
```bash
python -m chess_coach.usb_board --port COMx ping
python -m chess_coach.usb_board --port COMx capture
python -m chess_coach.usb_board --port COMx record
python -m chess_coach.usb_board --port COMx tone
```
