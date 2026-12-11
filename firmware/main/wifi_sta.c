#include "wifi_sta.h"

#include <string.h>

#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"

#include "runtime_config.h"

static const char *TAG = "wifi";
static volatile bool s_connected;
static volatile bool s_ap_mode;

static void on_wifi(void *arg, esp_event_base_t base, int32_t id, void *data) {
    (void)arg;
    (void)data;
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        s_connected = false;
        esp_wifi_connect();
        ESP_LOGW(TAG, "disconnected, retrying");
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        s_connected = true;
        ESP_LOGI(TAG, "connected");
    }
}

bool wifi_is_connected(void) { return s_connected; }
bool wifi_is_ap_mode(void) { return s_ap_mode; }

static void start_softap_portal(void) {
    esp_netif_create_default_wifi_ap();
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    wifi_config_t ap_cfg = {0};
    const char *ap_ssid = "ChessCoach-Setup";
    memcpy(ap_cfg.ap.ssid, ap_ssid, strlen(ap_ssid));
    ap_cfg.ap.ssid_len = (uint8_t)strlen(ap_ssid);
    ap_cfg.ap.channel = 1;
    ap_cfg.ap.max_connection = 4;
    ap_cfg.ap.authmode = WIFI_AUTH_OPEN;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_AP));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &ap_cfg));
    ESP_ERROR_CHECK(esp_wifi_start());
    s_ap_mode = true;
    ESP_LOGW(TAG, "Setup AP started: connect phone to Wi-Fi '%s' and open http://192.168.4.1", ap_ssid);
}

bool wifi_start(bool force_setup_ap) {
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());

    const char *ssid = runtime_config_ssid();
    const char *pass = runtime_config_pass();
    if (force_setup_ap || ssid[0] == '\0') {
        start_softap_portal();
        return true;
    }

    esp_netif_create_default_wifi_sta();
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, &on_wifi, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, &on_wifi, NULL));
    wifi_config_t wifi = {0};
    size_t ssid_len = strlen(ssid);
    if (ssid_len > sizeof(wifi.sta.ssid)) ssid_len = sizeof(wifi.sta.ssid);
    memcpy(wifi.sta.ssid, ssid, ssid_len);
    size_t pass_len = strlen(pass);
    if (pass_len > sizeof(wifi.sta.password)) pass_len = sizeof(wifi.sta.password);
    memcpy(wifi.sta.password, pass, pass_len);
    wifi.sta.threshold.authmode = pass[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wifi));
    ESP_ERROR_CHECK(esp_wifi_start());
    esp_wifi_set_ps(WIFI_PS_NONE);
    return true;
}
