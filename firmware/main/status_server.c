#include "status_server.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "board_config.h"
#include "board_status.h"
#include "runtime_config.h"
#include "wifi_sta.h"

static const char *TAG = "status";

static void reboot_task(void *arg) {
    (void)arg;
    vTaskDelay(pdMS_TO_TICKS(800));
    esp_restart();
}

static int hex_val(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static void url_decode(char *dst, size_t dst_cap, const char *src, size_t src_len) {
    size_t out = 0;
    for (size_t i = 0; i < src_len && out + 1 < dst_cap; ++i) {
        if (src[i] == '+') {
            dst[out++] = ' ';
        } else if (src[i] == '%' && i + 2 < src_len) {
            int hi = hex_val(src[i + 1]);
            int lo = hex_val(src[i + 2]);
            if (hi >= 0 && lo >= 0) {
                dst[out++] = (char)((hi << 4) | lo);
                i += 2;
            } else {
                dst[out++] = src[i];
            }
        } else {
            dst[out++] = src[i];
        }
    }
    dst[out] = '\0';
}

static bool form_field(const char *body, const char *key, char *out, size_t out_cap) {
    size_t key_len = strlen(key);
    const char *p = body;
    while (*p) {
        const char *amp = strchr(p, '&');
        size_t pair_len = amp ? (size_t)(amp - p) : strlen(p);
        if (pair_len > key_len && strncmp(p, key, key_len) == 0 && p[key_len] == '=') {
            url_decode(out, out_cap, p + key_len + 1, pair_len - key_len - 1);
            return true;
        }
        if (!amp) break;
        p = amp + 1;
    }
    out[0] = '\0';
    return false;
}

static esp_err_t status_json(httpd_req_t *req) {
    const size_t body_cap = 1536;
    char *body = malloc(body_cap);
    if (body == NULL) {
        return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "out of memory");
    }
    snprintf(body, body_cap,
             "{\"firmware\":\"h2e-chess-coach\",\"target\":\"esp32s3\","
             "\"board_config_complete\":%d,\"detected_flash_bytes\":%u,"
             "\"detected_psram_bytes\":%u,\"configured_flash_mb\":%d,"
             "\"configured_psram_mb\":%d,\"psram_mode\":\"%s\","
             "\"camera\":\"%s\",\"audio\":\"%s\",\"mismatch\":\"%s\",\"missing\":\"%s\"}",
             BOARD_CONFIG_COMPLETE, board_detected_flash_bytes(), board_detected_psram_bytes(),
             BOARD_FLASH_SIZE_MB, BOARD_PSRAM_SIZE_MB, board_detected_psram_mode(), board_camera_reason(),
             board_audio_reason(), board_mismatch_reason(), board_missing_fields());
    httpd_resp_set_type(req, "application/json");
    esp_err_t err = httpd_resp_sendstr(req, body);
    free(body);
    return err;
}

static esp_err_t setup_get(httpd_req_t *req) {
    const size_t cap = 2400;
    char *html = malloc(cap);
    if (html == NULL) {
        return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "out of memory");
    }
    snprintf(
        html, cap,
        "<!DOCTYPE html><html><head><meta charset=utf-8>"
        "<meta name=viewport content=\"width=device-width,initial-scale=1\">"
        "<title>AI Chess Coach 配网</title>"
        "<style>body{font-family:sans-serif;max-width:440px;margin:24px auto;padding:0 16px;background:#f7f8fa;color:#222}"
        "h1{font-size:20px}label{display:block;margin:12px 0 4px;font-weight:600;font-size:14px}"
        "input{width:100%%;box-sizing:border-box;padding:10px;border:1px solid #ccc;border-radius:8px;font-size:15px}"
        "button{margin-top:18px;width:100%%;padding:12px;background:#1f6feb;color:#fff;border:0;border-radius:8px;font-size:16px;font-weight:600}"
        ".tip{font-size:12px;color:#666;margin-top:6px}</style></head><body>"
        "<h1>♟️ AI 国际象棋教练 · 手机配网</h1>"
        "<form method=POST action=/setup>"
        "<label>Wi-Fi 名称 (SSID)</label><input name=ssid value=\"%s\" required placeholder=\"请输入 2.4GHz Wi-Fi 名称\">"
        "<label>Wi-Fi 密码</label><input name=pass type=password placeholder=\"留空则保持不变或无密码\">"
        "<label>后台服务器地址 (Host URL)</label><input name=host_url value=\"%s\" required placeholder=\"http://192.168.1.100:8000 或云服务器地址\">"
        "<label>API 访问令牌 (可选 · 公网部署时填写)</label><input name=api_token type=password placeholder=\"对应后端 COACH_API_TOKEN，局域网可留空\">"
        "<button type=submit>保存并重启联网</button>"
        "<p class=tip>提示：ESP32-S3 仅支持 2.4GHz Wi-Fi。开机时按住实体按键可随时重新进入配网模式。</p>"
        "</form></body></html>",
        runtime_config_ssid(),
        runtime_config_host_url());
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    esp_err_t err = httpd_resp_sendstr(req, html);
    free(html);
    return err;
}

static esp_err_t setup_post(httpd_req_t *req) {
    if (req->content_len <= 0 || req->content_len > 1024) {
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "invalid form size");
    }
    char *body = malloc((size_t)req->content_len + 1);
    if (body == NULL) {
        return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "out of memory");
    }
    int received = 0;
    while (received < req->content_len) {
        int r = httpd_req_recv(req, body + received, req->content_len - received);
        if (r <= 0) {
            free(body);
            return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "read failed");
        }
        received += r;
    }
    body[received] = '\0';

    char ssid[33], pass[65], host_url[161], api_token[129];
    form_field(body, "ssid", ssid, sizeof(ssid));
    form_field(body, "pass", pass, sizeof(pass));
    form_field(body, "host_url", host_url, sizeof(host_url));
    form_field(body, "api_token", api_token, sizeof(api_token));
    free(body);

    if (ssid[0] == '\0' || host_url[0] == '\0') {
        return httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "ssid and host_url are required");
    }
    if (pass[0] == '\0' && strcmp(ssid, runtime_config_ssid()) == 0) {
        strncpy(pass, runtime_config_pass(), sizeof(pass) - 1);
        pass[sizeof(pass) - 1] = '\0';
    }
    if (api_token[0] == '\0') {
        strncpy(api_token, runtime_config_api_token(), sizeof(api_token) - 1);
        api_token[sizeof(api_token) - 1] = '\0';
    }

    if (runtime_config_save(ssid, pass, host_url, api_token) != ESP_OK) {
        return httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "nvs save failed");
    }
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    httpd_resp_sendstr(
        req,
        "<!DOCTYPE html><html><head><meta charset=utf-8>"
        "<meta name=viewport content=\"width=device-width,initial-scale=1\"></head>"
        "<body style=\"font-family:sans-serif;max-width:440px;margin:40px auto;text-align:center\">"
        "<h2>✅ 配置已保存！</h2><p>硬件盒子正在重启并连接你的 Wi-Fi，现在可以切回原 Wi-Fi 开始下棋了。</p>"
        "</body></html>");
    xTaskCreate(reboot_task, "reboot", 2048, NULL, 5, NULL);
    return ESP_OK;
}

static esp_err_t status_page(httpd_req_t *req) {
    if (wifi_is_ap_mode()) {
        return setup_get(req);
    }
    const char *page =
        "<!DOCTYPE html><html><head><meta charset=utf-8><meta name=viewport content=\"width=device-width\">"
        "<title>AI Chess Coach</title></head><body style=\"font-family:sans-serif;max-width:600px;margin:20px auto;padding:0 16px\">"
        "<h1>♟️ ESP32-S3 AI Chess Coach</h1>"
        "<p><a href=\"/setup\" style=\"display:inline-block;padding:10px 16px;background:#1f6feb;color:#fff;text-decoration:none;border-radius:8px\">打开配网 / 修改服务器地址 (/setup)</a></p>"
        "<pre id=status>loading</pre>"
        "<script>fetch('/status').then(r=>r.text()).then(t=>{document.getElementById('status').textContent=t})</script>"
        "</body></html>";
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    return httpd_resp_sendstr(req, page);
}

void status_server_start(void) {
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    config.stack_size = 6144;
    httpd_handle_t server = NULL;
    if (httpd_start(&server, &config) != ESP_OK) {
        ESP_LOGE(TAG, "status server did not start");
        return;
    }
    httpd_uri_t root = {.uri = "/", .method = HTTP_GET, .handler = status_page};
    httpd_uri_t status = {.uri = "/status", .method = HTTP_GET, .handler = status_json};
    httpd_uri_t setup_g = {.uri = "/setup", .method = HTTP_GET, .handler = setup_get};
    httpd_uri_t setup_p = {.uri = "/setup", .method = HTTP_POST, .handler = setup_post};
    httpd_register_uri_handler(server, &root);
    httpd_register_uri_handler(server, &status);
    httpd_register_uri_handler(server, &setup_g);
    httpd_register_uri_handler(server, &setup_p);
    ESP_LOGI(TAG, "status & setup portal ready");
}
