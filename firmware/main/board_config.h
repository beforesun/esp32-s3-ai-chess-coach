#pragma once

/*
 * Breadboard / No-MCP23017 ESP32-S3 build (Freenove ESP32-S3-WROOM CAM).
 *
 * - USB-C (CH343 UART port) powers the board directly at 5V.
 * - OV2640 camera uses the default Freenove parallel DVP pins below.
 * - INMP441 microphone: SD=GPIO3 (100k pull-down to GND recommended),
 *   SCK=GPIO19, WS=GPIO20, L/R=GND, VDD=3.3V.
 * - MAX98357A amplifier: DIN=GPIO14, BCLK=GPIO19, LRC=GPIO20, VIN=5V,
 *   SD (enable) = GPIO47 (or leave floating on standard breakouts).
 * - Momentary push button: GPIO21 to GND (internal pull-up enabled).
 */

#define BOARD_CONFIG_COMPLETE 1

/* If your board is N8R8 (8 MB flash) instead of N16R8, change 16 to 8. */
#define BOARD_FLASH_SIZE_MB 16
#define BOARD_PSRAM_SIZE_MB 8
#define BOARD_PSRAM_MODE "octal"

/* Replace this with your computer's LAN IP address. No trailing slash. */
#define BOARD_HOST_URL "http://192.168.1.100:8000"

#define BOARD_CAMERA_INTERFACE "dvp"
#define BOARD_CAMERA_MODEL "OV2640"
#define BOARD_CAMERA_PIXEL_FORMAT "JPEG"
#define BOARD_CAMERA_FRAME_SIZE "UXGA"
#define BOARD_CAMERA_JPEG_QUALITY 10
#define BOARD_CAMERA_XCLK_HZ 20000000
#define BOARD_CAMERA_I2C_PORT 0
#define BOARD_CAMERA_PIN_XCLK 15
#define BOARD_CAMERA_PIN_PCLK 13
#define BOARD_CAMERA_PIN_VSYNC 6
#define BOARD_CAMERA_PIN_HREF 7
#define BOARD_CAMERA_PIN_D0 11
#define BOARD_CAMERA_PIN_D1 9
#define BOARD_CAMERA_PIN_D2 8
#define BOARD_CAMERA_PIN_D3 10
#define BOARD_CAMERA_PIN_D4 12
#define BOARD_CAMERA_PIN_D5 18
#define BOARD_CAMERA_PIN_D6 17
#define BOARD_CAMERA_PIN_D7 16
#define BOARD_CAMERA_PIN_SDA 4
#define BOARD_CAMERA_PIN_SCL 5
#define BOARD_CAMERA_PIN_PWDN -1
#define BOARD_CAMERA_PIN_RESET -1

#define BOARD_CAMERA_ENABLE_DVP 1

/* Audio (I2S shared BCLK/WS on GPIO19/GPIO20; use UART USB-C port). */
#define BOARD_AUDIO_PATH "i2s"
#define BOARD_AUDIO_CODEC "MAX98357A+INMP441"
#define BOARD_AUDIO_CODEC_I2C_ADDR 0
#define BOARD_AUDIO_SAMPLE_RATE 16000
#define BOARD_AUDIO_SLOT_BITS 16
#define BOARD_AUDIO_I2C_PORT 0
#define BOARD_AUDIO_PIN_MCLK -1
#define BOARD_AUDIO_PIN_BCLK 19
#define BOARD_AUDIO_PIN_WS 20
#define BOARD_AUDIO_PIN_DIN 3
#define BOARD_AUDIO_PIN_DOUT 14

/* Direct GPIO control (replaces MCP23017). Set to -1 to fall back to expander. */
#define BOARD_AUDIO_PIN_PA 47
#define BOARD_BUTTON_PIN 21

/* MCP23017 expander disabled for breadboard build. */
#define BOARD_AUDIO_EXPANDER_SDA -1
#define BOARD_AUDIO_EXPANDER_SCL -1
#define BOARD_AUDIO_EXPANDER_ADDR 0
#define BOARD_AUDIO_AMP_BIT 1
