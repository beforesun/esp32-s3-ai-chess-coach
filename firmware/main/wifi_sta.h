#pragma once

#include <stdbool.h>

bool wifi_start(bool force_setup_ap);
bool wifi_is_connected(void);
bool wifi_is_ap_mode(void);
