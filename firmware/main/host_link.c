#include "host_link.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "audio_diag.h"
#include "board_config.h"
#include "board_status.h"
#include "camera_diag.h"
#include "runtime_config.h"
#include "wifi_sta.h"

static const char *TAG = "host";
static char s_response[768];
static int s_response_len;
static volatile bool s_button_click;
static volatile bool s_button_double;
static volatile bool s_button_talk;
static TaskHandle_t s_host_task;
/* 15 ms samples:
 * - Short single press (< 500 ms): capture / confirm move.
 * - Double click (two presses within 350 ms): repeat last coach speech.
 * - Hold (>= 500 ms): beep and record a voice question/command (4 s).
 */
static const int BUTTON_HOLD_TICKS = 500 / 15;
static const int BUTTON_DOUBLE_CLICK_TICKS = 350 / 15;

static void button_task(void *arg) {
    (void)arg;
    int low = 0;
    int high = 0;
    int held_ticks = 0;
    int wait_second_ticks = 0;
    bool held = false;
    bool hold_sent = false;
    bool pending_single = false;
    while (expander_prepare() != ESP_OK) vTaskDelay(pdMS_TO_TICKS(500));
    while (true) {
        if (expander_button_down()) {
            low++;
            high = 0;
        } else {
            high++;
            low = 0;
        }
        if (!held && low >= 3) {
            held = true;
            held_ticks = low;
            hold_sent = false;
        }
        if (held && low > 0) {
            held_ticks++;
            if (!hold_sent && held_ticks >= BUTTON_HOLD_TICKS) {
                hold_sent = true;
                pending_single = false;
                wait_second_ticks = 0;
                if (!audio_is_playing()) {
                    s_button_talk = true;
                    if (s_host_task != NULL) xTaskNotifyGive(s_host_task);
                    ESP_LOGI(TAG, "button hold -> voice talk");
                }
            }
        }
        if (held && high >= 3) {
            held = false;
            if (!hold_sent) {
                if (pending_single) {
                    pending_single = false;
                    wait_second_ticks = 0;
                    s_button_double = true;
                    if (s_host_task != NULL) xTaskNotifyGive(s_host_task);
                    ESP_LOGI(TAG, "button double click -> repeat");
                } else {
                    pending_single = true;
                    wait_second_ticks = BUTTON_DOUBLE_CLICK_TICKS;
                }
            }
            hold_sent = false;
            held_ticks = 0;
        }
        if (!held && pending_single) {
            if (--wait_second_ticks <= 0) {
                pending_single = false;
                if (!audio_is_playing()) {
                    s_button_click = true;
                    if (s_host_task != NULL) xTaskNotifyGive(s_host_task);
                }
                ESP_LOGI(TAG, "button single click -> capture/confirm");
            }
        }
        vTaskDelay(pdMS_TO_TICKS(15));
    }
}

static esp_err_t on_http(esp_http_client_event_t *event) {
    if (event->event_id == HTTP_EVENT_ON_DATA && event->data_len > 0) {
        int room = (int)sizeof(s_response) - 1 - s_response_len;
        int count = event->data_len < room ? event->data_len : room;
        if (count > 0) {
            memcpy(s_response + s_response_len, event->data, count);
            s_response_len += count;
            s_response[s_response_len] = '\0';
        }
    }
    return ESP_OK;
}

static void join_url(char *out, size_t out_len, const char *path) {
    snprintf(out, out_len, "%s%s", runtime_config_host_url(), path);
}

static void apply_auth_header(esp_http_client_handle_t client) {
    const char *token = runtime_config_api_token();
    if (token[0] == '\0') return;
    char auth[160];
    snprintf(auth, sizeof(auth), "Bearer %s", token);
    esp_http_client_set_header(client, "Authorization", auth);
}

static esp_err_t request(const char *path, esp_http_client_method_t method, const char *content_type,
                         const uint8_t *body, size_t body_len, int timeout_ms) {
    if (runtime_config_host_url()[0] == '\0') return ESP_ERR_INVALID_STATE;
    char url[224];
    join_url(url, sizeof(url), path);
    s_response_len = 0;
    s_response[0] = '\0';
    esp_http_client_config_t config = {
        .url = url,
        .method = method,
        .timeout_ms = timeout_ms > 0 ? timeout_ms : 8000,
        .event_handler = on_http,
    };
    esp_http_client_handle_t client = esp_http_client_init(&config);
    if (client == NULL) return ESP_FAIL;
    apply_auth_header(client);
    if (content_type != NULL) esp_http_client_set_header(client, "Content-Type", content_type);
    if (body != NULL) esp_http_client_set_post_field(client, (const char *)body, (int)body_len);
    esp_err_t err = esp_http_client_perform(client);
    esp_http_client_cleanup(client);
    return err;
}

static void post_unable(const char *action, const char *reason) {
    char json[256];
    snprintf(json, sizeof(json), "{\"action\":\"%s\",\"reason\":\"%s\"}", action, reason);
    request("/api/device/unable", HTTP_METHOD_POST, "application/json", (const uint8_t *)json, strlen(json), 8000);
}

static esp_err_t say_hello(void) {
    const size_t cap = 1536;
    char *json = malloc(cap);
    if (json == NULL) return ESP_ERR_NO_MEM;
    snprintf(json, cap,
             "{\"firmware\":\"h2e-chess-coach\",\"target\":\"esp32s3\","
             "\"board_config_complete\":%d,\"detected_flash_bytes\":%u,"
             "\"detected_psram_bytes\":%u,\"configured_flash_mb\":%d,"
             "\"configured_psram_mb\":%d,\"psram_mode\":\"%s\","
             "\"camera\":\"%s\",\"audio\":\"%s\",\"mismatch\":\"%s\",\"missing\":\"%s\"}",
             BOARD_CONFIG_COMPLETE, board_detected_flash_bytes(), board_detected_psram_bytes(),
             BOARD_FLASH_SIZE_MB, BOARD_PSRAM_SIZE_MB, board_detected_psram_mode(), board_camera_reason(),
             board_audio_reason(), board_mismatch_reason(), board_missing_fields());
    esp_err_t err = request("/api/device/hello", HTTP_METHOD_POST, "application/json",
                            (const uint8_t *)json, strlen(json), 8000);
    free(json);
    return err;
}

static const char *json_action(void) {
    const char *key = strstr(s_response, "\"action\"");
    if (key == NULL) return "idle";
    const char *p = key + 8;
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
    if (*p != ':') return "idle";
    p++;
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') p++;
    if (*p != '"') return "idle";
    p++;
    if (strncmp(p, "capture\"", 8) == 0) return "capture";
    if (strncmp(p, "record\"", 7) == 0) return "record";
    if (strncmp(p, "play\"", 5) == 0) return "play";
    return "idle";
}

static void upload_frame_to(const char *path) {
    if (!board_camera_ready()) {
        post_unable("capture", board_camera_reason());
        return;
    }
    uint8_t *jpeg = NULL;
    size_t length = 0;
    if (camera_capture_jpeg(&jpeg, &length) != ESP_OK) {
        post_unable("capture", "camera capture failed");
        return;
    }
    request(path, HTTP_METHOD_POST, "image/jpeg", jpeg, length, 20000);
    camera_release(jpeg);
}

static void upload_frame(void) { upload_frame_to("/api/device/frame"); }

static void play_start_beep(void) {
    /* Soft 120 ms 880 Hz beep so the user knows microphone recording started. */
    const int rate = 16000;
    const int samples = rate * 12 / 100;
    size_t length = 44 + (size_t)samples * 2;
    uint8_t *wav = calloc(1, length);
    if (wav == NULL) return;
    memcpy(wav, "RIFF", 4);
    uint32_t chunk = (uint32_t)(length - 8);
    memcpy(wav + 4, &chunk, 4);
    memcpy(wav + 8, "WAVEfmt ", 8);
    uint32_t fmt = 16, byte_rate = (uint32_t)rate * 2;
    uint16_t format = 1, channels = 1, block = 2, bits = 16;
    memcpy(wav + 16, &fmt, 4);
    memcpy(wav + 20, &format, 2);
    memcpy(wav + 22, &channels, 2);
    memcpy(wav + 24, &rate, 4);
    memcpy(wav + 28, &byte_rate, 4);
    memcpy(wav + 32, &block, 2);
    memcpy(wav + 34, &bits, 2);
    memcpy(wav + 36, "data", 4);
    uint32_t data = (uint32_t)samples * 2;
    memcpy(wav + 40, &data, 4);
    int16_t *pcm = (int16_t *)(wav + 44);
    for (int i = 0; i < samples; ++i) {
        pcm[i] = (i / 9) % 2 ? 2500 : -2500;
    }
    audio_play_wav(wav, length);
    free(wav);
}

static void upload_audio(void) {
    if (audio_is_playing()) return;
    if (!board_audio_i2s_ready()) {
        post_unable("record", board_audio_reason());
        return;
    }
    uint8_t *wav = NULL;
    size_t length = 0;
    if (audio_record_wav(&wav, &length, 4000) != ESP_OK) {
        post_unable("record", "microphone read failed");
        return;
    }
    request("/api/device/audio", HTTP_METHOD_POST, "audio/wav", wav, length, 20000);
    audio_release(wav);
}

static void play_reply(void) {
    if (!board_audio_i2s_ready()) {
        post_unable("play", board_audio_reason());
        request("/api/device/play-done", HTTP_METHOD_POST, "application/json", (const uint8_t *)"{}", 2, 8000);
        return;
    }
    char url[224];
    join_url(url, sizeof(url), "/api/device/play");
    s_response_len = 0;
    esp_http_client_config_t config = {
        .url = url,
        .method = HTTP_METHOD_GET,
        .timeout_ms = 20000,
        .buffer_size = 4096,
    };
    uint8_t *wav = NULL;
    size_t filled = 0;
    int expected = 0;
    for (int attempt = 0; attempt < 3; ++attempt) {
        esp_http_client_handle_t client = esp_http_client_init(&config);
        if (client == NULL) break;
        apply_auth_header(client);
        if (esp_http_client_open(client, 0) != ESP_OK) {
            esp_http_client_cleanup(client);
            break;
        }
        esp_http_client_fetch_headers(client);
        int status = esp_http_client_get_status_code(client);
        if (status < 200 || status >= 300) {
            ESP_LOGW(TAG, "playback HTTP %d", status);
            esp_http_client_close(client);
            esp_http_client_cleanup(client);
            break;
        }
        int total = esp_http_client_get_content_length(client);
        expected = total;
        if (expected > 1024 * 1024) {
            ESP_LOGW(TAG, "playback WAV too large (%d bytes > 1 MB), skipping", expected);
            esp_http_client_close(client);
            esp_http_client_cleanup(client);
            break;
        }
        if (total <= 0) total = 1024 * 1024;
        free(wav);
        wav = heap_caps_malloc((size_t)total, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (wav == NULL) wav = malloc((size_t)total);
        if (wav == NULL) {
            esp_http_client_close(client);
            esp_http_client_cleanup(client);
            break;
        }
        filled = 0;
        int empty_reads = 0;
        while (filled < (size_t)total) {
            int count = esp_http_client_read(client, (char *)wav + filled, (int)((size_t)total - filled));
            if (count > 0) {
                filled += (size_t)count;
                empty_reads = 0;
                continue;
            }
            if (esp_http_client_is_complete_data_received(client)) break;
            if (count < 0 || ++empty_reads > 40) break;
            vTaskDelay(pdMS_TO_TICKS(25));
        }
        esp_http_client_close(client);
        esp_http_client_cleanup(client);
        if (expected <= 0 || filled >= (size_t)expected) break;
        ESP_LOGW(TAG, "playback download %u of %d bytes, retrying", (unsigned)filled, expected);
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    if (wav != NULL && filled > 44 && (expected <= 0 || filled >= (size_t)expected)) {
        audio_play_wav(wav, filled);
    } else {
        ESP_LOGW(TAG, "playback discarded, got %u of %d bytes", (unsigned)filled, expected);
    }
    free(wav);
    request("/api/device/play-done", HTTP_METHOD_POST, "application/json", (const uint8_t *)"{}", 2, 8000);
}

void host_link_task(void *arg) {
    (void)arg;
    bool announced = false;
    s_host_task = xTaskGetCurrentTaskHandle();
    xTaskCreate(button_task, "button", 4096, NULL, 4, NULL);
    while (true) {
        if (wifi_is_ap_mode() || !wifi_is_connected() || runtime_config_host_url()[0] == '\0') {
            announced = false;
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
        if (!announced) {
            if (say_hello() == ESP_OK) announced = true;
        }
        /* Service button events immediately before polling /pending for <20ms responsiveness. */
        if (s_button_talk && !audio_is_playing()) {
            s_button_talk = false;
            s_button_click = false;
            s_button_double = false;
            if (board_audio_i2s_ready()) {
                play_start_beep();
                upload_audio();
            } else {
                post_unable("record", board_audio_reason());
            }
            continue;
        }
        if (s_button_double) {
            s_button_double = false;
            s_button_click = false;
            request("/api/game/repeat", HTTP_METHOD_POST, "application/json", (const uint8_t *)"{}", 2, 8000);
            continue;
        }
        if (s_button_click && !audio_is_playing()) {
            s_button_click = false;
            if (request("/api/device/button", HTTP_METHOD_POST, "application/json", (const uint8_t *)"{}", 2, 8000) == ESP_OK
                && strcmp(json_action(), "capture") == 0) {
                upload_frame_to("/api/device/button-frame");
            }
            continue;
        }
        if (request("/api/device/pending", HTTP_METHOD_GET, NULL, NULL, 0, 8000) != ESP_OK) {
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(1000));
            continue;
        }
        const char *action = json_action();
        if (strcmp(action, "capture") == 0) upload_frame();
        else if (strcmp(action, "record") == 0 && !audio_is_playing()) upload_audio();
        else if (strcmp(action, "play") == 0) play_reply();
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(400));
    }
}
