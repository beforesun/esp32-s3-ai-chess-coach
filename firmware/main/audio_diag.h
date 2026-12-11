#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

esp_err_t audio_diag_init(void);
esp_err_t expander_prepare(void);
bool expander_button_down(void);
bool expander_inputs(uint8_t *porta, uint8_t *portb);
bool audio_is_playing(void);
esp_err_t audio_record_wav(uint8_t **out, size_t *length, int milliseconds);
esp_err_t audio_play_wav(const uint8_t *wav, size_t length);
void audio_release(uint8_t *buffer);
