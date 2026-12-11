#pragma once

#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

/* One JPEG, only after board_camera_ready() is true. */
esp_err_t camera_capture_jpeg(uint8_t **out, size_t *length);
void camera_release(uint8_t *buffer);
