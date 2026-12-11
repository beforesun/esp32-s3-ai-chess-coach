#pragma once

#include <stdbool.h>
#include <stddef.h>

void board_status_init(void);
bool board_hardware_matches(void);
bool board_camera_ready(void);
bool board_audio_i2s_ready(void);
const char *board_missing_fields(void);
const char *board_camera_reason(void);
const char *board_audio_reason(void);
const char *board_mismatch_reason(void);
unsigned board_detected_flash_bytes(void);
unsigned board_detected_psram_bytes(void);
const char *board_detected_psram_mode(void);
