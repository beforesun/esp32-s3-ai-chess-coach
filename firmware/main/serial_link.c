#include "serial_link.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "audio_diag.h"
#include "camera_diag.h"

static const char *TAG = "serial";

static void read_line(char *buf, size_t cap) {
    if (fgets(buf, (int)cap, stdin) == NULL) {
        buf[0] = '\0';
        vTaskDelay(pdMS_TO_TICKS(50));
        return;
    }
    size_t used = strlen(buf);
    while (used > 0 && (buf[used - 1] == '\n' || buf[used - 1] == '\r')) {
        buf[--used] = '\0';
    }
}

static void capture(void) {
    uint8_t *jpeg = NULL;
    size_t length = 0;
    if (camera_capture_jpeg(&jpeg, &length) != ESP_OK || jpeg == NULL) {
        printf("@@ERR camera\n");
        fflush(stdout);
        return;
    }
    printf("@@JPEG %u\n", (unsigned)length);
    fflush(stdout);
    fwrite(jpeg, 1, length, stdout);
    fflush(stdout);
    printf("\n@@END\n");
    fflush(stdout);
    camera_release(jpeg);
}

static void record(void) {
    uint8_t *wav = NULL;
    size_t length = 0;
    if (audio_record_wav(&wav, &length, 1500) != ESP_OK || wav == NULL) {
        printf("@@ERR audio\n");
        fflush(stdout);
        return;
    }
    printf("@@WAV %u\n", (unsigned)length);
    fflush(stdout);
    fwrite(wav, 1, length, stdout);
    fflush(stdout);
    printf("\n@@END\n");
    fflush(stdout);
    audio_release(wav);
}

static void tone(void) {
    /* A short 440 Hz mono WAV generated here so the laptop can ask for a beep. */
    const int rate = 16000;
    const int samples = rate / 2;
    size_t length = 44 + (size_t)samples * 2;
    uint8_t *wav = calloc(1, length);
    if (wav == NULL) {
        printf("@@ERR tone\n");
        fflush(stdout);
        return;
    }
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
        pcm[i] = (i / 18) % 2 ? 8000 : -8000;
    }
    esp_err_t err = audio_play_wav(wav, length);
    free(wav);
    printf("%s\n", err == ESP_OK ? "@@OK tone" : "@@ERR tone");
    fflush(stdout);
}

static void serial_task(void *arg) {
    (void)arg;
    char line[64];
    printf("coach-ready\n");
    fflush(stdout);
    while (true) {
        read_line(line, sizeof(line));
        if (line[0] == '\0') continue;
        ESP_LOGI(TAG, "command %s", line);
        if (strcmp(line, "capture") == 0) capture();
        else if (strcmp(line, "record") == 0) record();
        else if (strcmp(line, "tone") == 0) tone();
        else if (strcmp(line, "ping") == 0) {
            printf("@@PONG\n");
            fflush(stdout);
        } else {
            printf("@@ERR unknown\n");
            fflush(stdout);
        }
    }
}

void serial_link_start(void) {
    xTaskCreate(serial_task, "serial_link", 8192, NULL, 5, NULL);
}
