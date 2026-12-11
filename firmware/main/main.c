#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"

#include "audio_diag.h"
#include "board_status.h"
#include "host_link.h"
#include "runtime_config.h"
#include "serial_link.h"
#include "status_server.h"
#include "wifi_sta.h"

static const char *TAG = "coach";

void app_main(void) {
    board_status_init();
    runtime_config_init();
    serial_link_start();

    bool force_ap = false;
    if (expander_prepare() == ESP_OK && expander_button_down()) {
        ESP_LOGW(TAG, "Button held at boot: entering phone setup AP mode.");
        force_ap = true;
    }

    wifi_start(force_ap);
    status_server_start();
    if (!wifi_is_ap_mode()) {
        xTaskCreate(host_link_task, "host_link", 8192, NULL, 5, NULL);
    }
}
