#include "status_server.h"

#include <stdio.h>
#include <stdlib.h>

#include "esp_http_server.h"
#include "esp_log.h"

#include "board_config.h"
#include "board_status.h"

static const char *TAG = "status";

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

static esp_err_t status_page(httpd_req_t *req) {
    const char *page =
        "<!DOCTYPE html><html><head><meta name=viewport content=\"width=device-width\">"
        "<title>H2E Core</title></head><body>"
        "<h1>H2E Core ESP32-S3</h1>"
        "<p>This page is the board diagnostic. The chess game runs on the host.</p>"
        "<p>Fill firmware/main/board_config.h from the S3 schematic. "
        "P4 demo pinouts do not apply.</p>"
        "<pre id=status>loading</pre>"
        "<script>fetch('/status').then(r=>r.text()).then(t=>{document.getElementById('status').textContent=t})</script>"
        "</body></html>";
    httpd_resp_set_type(req, "text/html");
    return httpd_resp_sendstr(req, page);
}

void status_server_start(void) {
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    httpd_handle_t server = NULL;
    if (httpd_start(&server, &config) != ESP_OK) {
        ESP_LOGE(TAG, "status server did not start");
        return;
    }
    httpd_uri_t root = {.uri = "/", .method = HTTP_GET, .handler = status_page};
    httpd_uri_t status = {.uri = "/status", .method = HTTP_GET, .handler = status_json};
    httpd_register_uri_handler(server, &root);
    httpd_register_uri_handler(server, &status);
    ESP_LOGI(TAG, "status page ready");
}
