#include "runtime_config.h"

#include <string.h>

#include "esp_log.h"
#include "nvs.h"
#include "nvs_flash.h"

#include "board_config.h"
#if __has_include("wifi_secrets.h")
#include "wifi_secrets.h"
#endif

#ifndef WIFI_SSID
#define WIFI_SSID ""
#endif
#ifndef WIFI_PASS
#define WIFI_PASS ""
#endif

static const char *TAG = "cfg";
static const char *NVS_NS = "coach_cfg";

static char s_ssid[33];
static char s_pass[65];
static char s_host_url[161];
static char s_api_token[129];
static bool s_inited;

static void copy_trimmed(char *dst, size_t dst_cap, const char *src) {
    if (src == NULL) {
        dst[0] = '\0';
        return;
    }
    size_t len = strlen(src);
    if (len >= dst_cap) len = dst_cap - 1;
    memcpy(dst, src, len);
    dst[len] = '\0';
}

static void strip_trailing_slash(char *url) {
    size_t len = strlen(url);
    while (len > 0 && url[len - 1] == '/') {
        url[--len] = '\0';
    }
}

static void read_nvs_str(nvs_handle_t handle, const char *key, char *dst, size_t cap) {
    size_t len = cap;
    if (nvs_get_str(handle, key, dst, &len) != ESP_OK) {
        return;
    }
}

void runtime_config_init(void) {
    if (s_inited) return;
    esp_err_t nvs = nvs_flash_init();
    if (nvs == ESP_ERR_NVS_NO_FREE_PAGES || nvs == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        nvs = nvs_flash_init();
    }
    ESP_ERROR_CHECK(nvs);

    /* Start with compile-time defaults (if provided). */
    copy_trimmed(s_ssid, sizeof(s_ssid), WIFI_SSID);
    copy_trimmed(s_pass, sizeof(s_pass), WIFI_PASS);
    copy_trimmed(s_host_url, sizeof(s_host_url), BOARD_HOST_URL);
    s_api_token[0] = '\0';

    /* Override with NVS values saved from the phone setup portal. */
    nvs_handle_t handle;
    if (nvs_open(NVS_NS, NVS_READONLY, &handle) == ESP_OK) {
        read_nvs_str(handle, "ssid", s_ssid, sizeof(s_ssid));
        read_nvs_str(handle, "pass", s_pass, sizeof(s_pass));
        read_nvs_str(handle, "host_url", s_host_url, sizeof(s_host_url));
        read_nvs_str(handle, "api_token", s_api_token, sizeof(s_api_token));
        nvs_close(handle);
    }
    strip_trailing_slash(s_host_url);
    s_inited = true;
    ESP_LOGI(TAG, "config ready (ssid=%s, host=%s, token=%s)",
             s_ssid[0] ? s_ssid : "<empty>",
             s_host_url[0] ? s_host_url : "<empty>",
             s_api_token[0] ? "<set>" : "<none>");
}

const char *runtime_config_ssid(void) { return s_ssid; }
const char *runtime_config_pass(void) { return s_pass; }
const char *runtime_config_host_url(void) { return s_host_url; }
const char *runtime_config_api_token(void) { return s_api_token; }

esp_err_t runtime_config_save(const char *ssid, const char *pass, const char *host_url, const char *api_token) {
    nvs_handle_t handle;
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &handle);
    if (err != ESP_OK) return err;

    copy_trimmed(s_ssid, sizeof(s_ssid), ssid);
    copy_trimmed(s_pass, sizeof(s_pass), pass);
    copy_trimmed(s_host_url, sizeof(s_host_url), host_url);
    strip_trailing_slash(s_host_url);
    copy_trimmed(s_api_token, sizeof(s_api_token), api_token);

    if (err == ESP_OK) err = nvs_set_str(handle, "ssid", s_ssid);
    if (err == ESP_OK) err = nvs_set_str(handle, "pass", s_pass);
    if (err == ESP_OK) err = nvs_set_str(handle, "host_url", s_host_url);
    if (err == ESP_OK) err = nvs_set_str(handle, "api_token", s_api_token);
    if (err == ESP_OK) err = nvs_commit(handle);
    nvs_close(handle);
    return err;
}

esp_err_t runtime_config_clear(void) {
    nvs_handle_t handle;
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &handle);
    if (err != ESP_OK) return err;
    err = nvs_erase_all(handle);
    if (err == ESP_OK) err = nvs_commit(handle);
    nvs_close(handle);
    s_ssid[0] = '\0';
    s_pass[0] = '\0';
    s_api_token[0] = '\0';
    return err;
}
