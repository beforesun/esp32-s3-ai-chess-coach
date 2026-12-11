#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"

#include "board_status.h"
#include "host_link.h"
#include "serial_link.h"
#include "status_server.h"
#include "wifi_sta.h"

static const char *TAG = "coach";

void app_main(void) {
    board_status_init();
    serial_link_start();
    if (!wifi_start()) {
        ESP_LOGW(TAG, "Wi-Fi secrets are empty. The laptop can use the USB serial commands capture, record, tone, and ping.");
        return;
    }
    status_server_start();
    xTaskCreate(host_link_task, "host_link", 8192, NULL, 5, NULL);
}
