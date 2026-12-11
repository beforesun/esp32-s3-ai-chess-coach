#pragma once

#include "esp_err.h"

void runtime_config_init(void);
const char *runtime_config_ssid(void);
const char *runtime_config_pass(void);
const char *runtime_config_host_url(void);
const char *runtime_config_api_token(void);
esp_err_t runtime_config_save(const char *ssid, const char *pass, const char *host_url, const char *api_token);
esp_err_t runtime_config_clear(void);
