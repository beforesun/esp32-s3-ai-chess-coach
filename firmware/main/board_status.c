#include "board_status.h"

#include <stdio.h>
#include <string.h>

#include "esp_flash.h"
#include "esp_heap_caps.h"
#include "esp_log.h"

#include "board_config.h"

static const char *TAG = "board";
static bool s_match = true;
static char s_mismatch[160];
static char s_missing[640];
static unsigned s_flash_bytes;
static unsigned s_psram_bytes;

static const char *detected_psram_mode(void) {
#if defined(CONFIG_SPIRAM) && CONFIG_SPIRAM
#if defined(CONFIG_SPIRAM_MODE_OCT) && CONFIG_SPIRAM_MODE_OCT
    return "octal";
#else
    return "quad";
#endif
#else
    return "none";
#endif
}

const char *board_detected_psram_mode(void) { return detected_psram_mode(); }
unsigned board_detected_flash_bytes(void) { return s_flash_bytes; }
unsigned board_detected_psram_bytes(void) { return s_psram_bytes; }
bool board_hardware_matches(void) { return s_match; }
const char *board_mismatch_reason(void) { return s_mismatch; }

static void add_missing(const char *name) {
    if (s_missing[0] != '\0') {
        strlcat(s_missing, ", ", sizeof(s_missing));
    }
    strlcat(s_missing, name, sizeof(s_missing));
}

const char *board_missing_fields(void) {
    s_missing[0] = '\0';
    if (!BOARD_CONFIG_COMPLETE) add_missing("BOARD_CONFIG_COMPLETE");
    if (BOARD_FLASH_SIZE_MB <= 0) add_missing("BOARD_FLASH_SIZE_MB");
    if (strcmp(BOARD_PSRAM_MODE, "quad") != 0 && strcmp(BOARD_PSRAM_MODE, "octal") != 0 &&
        strcmp(BOARD_PSRAM_MODE, "none") != 0) {
        add_missing("BOARD_PSRAM_MODE");
    }
    if (BOARD_HOST_URL[0] == '\0') add_missing("BOARD_HOST_URL");
    if (strcmp(BOARD_CAMERA_INTERFACE, "unset") == 0) add_missing("BOARD_CAMERA_INTERFACE");
    if (strcmp(BOARD_CAMERA_MODEL, "unset") == 0) add_missing("BOARD_CAMERA_MODEL");
    if (BOARD_CAMERA_XCLK_HZ <= 0) add_missing("BOARD_CAMERA_XCLK_HZ");
    if (BOARD_CAMERA_PIN_XCLK < 0 || BOARD_CAMERA_PIN_PCLK < 0 || BOARD_CAMERA_PIN_VSYNC < 0 ||
        BOARD_CAMERA_PIN_HREF < 0 || BOARD_CAMERA_PIN_D0 < 0 || BOARD_CAMERA_PIN_D7 < 0 ||
        BOARD_CAMERA_PIN_SDA < 0 || BOARD_CAMERA_PIN_SCL < 0) {
        add_missing("BOARD_CAMERA_PIN_*");
    }
    if (strcmp(BOARD_AUDIO_PATH, "unset") == 0) add_missing("BOARD_AUDIO_PATH");
    if (BOARD_AUDIO_SAMPLE_RATE <= 0) add_missing("BOARD_AUDIO_SAMPLE_RATE");
    if (BOARD_AUDIO_PIN_BCLK < 0 || BOARD_AUDIO_PIN_WS < 0 || BOARD_AUDIO_PIN_DIN < 0 ||
        BOARD_AUDIO_PIN_DOUT < 0) {
        add_missing("BOARD_AUDIO_PIN_*");
    }
    if (s_missing[0] == '\0') return "none";
    return s_missing;
}

const char *board_camera_reason(void) {
    if (!BOARD_CONFIG_COMPLETE) return "board_config.h is incomplete";
    if (!s_match) return s_mismatch;
    if (strcmp(BOARD_CAMERA_INTERFACE, "unset") == 0) return "camera interface is unset";
    if (strcmp(BOARD_CAMERA_INTERFACE, "dvp") != 0) {
        return "camera interface is not parallel DVP, so no camera driver is compiled";
    }
    if (strcmp(BOARD_CAMERA_PIXEL_FORMAT, "JPEG") != 0 && strcmp(BOARD_CAMERA_PIXEL_FORMAT, "RGB565") != 0) {
        return "BOARD_CAMERA_PIXEL_FORMAT must be JPEG or RGB565";
    }
    if (strcmp(BOARD_CAMERA_FRAME_SIZE, "QQVGA") != 0 && strcmp(BOARD_CAMERA_FRAME_SIZE, "QVGA") != 0 &&
        strcmp(BOARD_CAMERA_FRAME_SIZE, "VGA") != 0 && strcmp(BOARD_CAMERA_FRAME_SIZE, "SVGA") != 0 &&
        strcmp(BOARD_CAMERA_FRAME_SIZE, "XGA") != 0 && strcmp(BOARD_CAMERA_FRAME_SIZE, "SXGA") != 0 &&
        strcmp(BOARD_CAMERA_FRAME_SIZE, "UXGA") != 0) {
        return "BOARD_CAMERA_FRAME_SIZE must be QQVGA, QVGA, VGA, SVGA, XGA, SXGA, or UXGA";
    }
    if (strcmp(BOARD_CAMERA_PIXEL_FORMAT, "JPEG") == 0 &&
        (BOARD_CAMERA_JPEG_QUALITY < 1 || BOARD_CAMERA_JPEG_QUALITY > 63)) {
        return "BOARD_CAMERA_JPEG_QUALITY must be from 1 to 63";
    }
    if (!BOARD_CAMERA_ENABLE_DVP) {
        return "set BOARD_CAMERA_ENABLE_DVP to 1 and add espressif/esp32-camera after the pins are filled";
    }
    if (BOARD_CAMERA_PIN_XCLK < 0 || BOARD_CAMERA_PIN_PCLK < 0 || BOARD_CAMERA_PIN_VSYNC < 0 ||
        BOARD_CAMERA_PIN_HREF < 0 || BOARD_CAMERA_PIN_SDA < 0 || BOARD_CAMERA_PIN_SCL < 0) {
        return "one or more camera pins are still -1";
    }
    return "ready";
}

bool board_camera_ready(void) { return strcmp(board_camera_reason(), "ready") == 0; }

const char *board_audio_reason(void) {
    if (!BOARD_CONFIG_COMPLETE) return "board_config.h is incomplete";
    if (!s_match) return s_mismatch;
    if (strcmp(BOARD_AUDIO_PATH, "unset") == 0) return "audio path is unset";
    if (strcmp(BOARD_AUDIO_PATH, "i2s") != 0) {
        return "audio path names a codec or amplifier; no register driver is compiled for it";
    }
    if (BOARD_AUDIO_SAMPLE_RATE <= 0 || BOARD_AUDIO_PIN_BCLK < 0 || BOARD_AUDIO_PIN_WS < 0 ||
        BOARD_AUDIO_PIN_DIN < 0 || BOARD_AUDIO_PIN_DOUT < 0) {
        return "I2S sample rate or pins are still unset";
    }
    return "ready";
}

bool board_audio_i2s_ready(void) { return strcmp(board_audio_reason(), "ready") == 0; }

void board_status_init(void) {
    uint32_t flash = 0;
    if (esp_flash_get_size(NULL, &flash) == ESP_OK) s_flash_bytes = flash;
    s_psram_bytes = (unsigned)heap_caps_get_total_size(MALLOC_CAP_SPIRAM);
    s_mismatch[0] = '\0';
    s_match = true;
    if (BOARD_CONFIG_COMPLETE) {
        unsigned expect_flash = (unsigned)BOARD_FLASH_SIZE_MB * 1024U * 1024U;
        unsigned expect_psram = (unsigned)BOARD_PSRAM_SIZE_MB * 1024U * 1024U;
        if (BOARD_FLASH_SIZE_MB > 0 && s_flash_bytes != 0 && s_flash_bytes != expect_flash) {
            s_match = false;
            snprintf(s_mismatch, sizeof(s_mismatch), "flash size mismatch: header %u MB, chip reports %u bytes",
                     BOARD_FLASH_SIZE_MB, s_flash_bytes);
        } else if (strcmp(BOARD_PSRAM_MODE, "unset") != 0 && strcmp(BOARD_PSRAM_MODE, detected_psram_mode()) != 0) {
            s_match = false;
            snprintf(s_mismatch, sizeof(s_mismatch), "PSRAM mode mismatch: header %s, build %s", BOARD_PSRAM_MODE,
                     detected_psram_mode());
        } else if ((expect_psram == 0 && s_psram_bytes > 0) ||
                   (expect_psram > 0 && (s_psram_bytes + (1024U * 1024U) < expect_psram))) {
            s_match = false;
            snprintf(s_mismatch, sizeof(s_mismatch), "PSRAM size mismatch: header %u MB, heap reports %u bytes",
                     BOARD_PSRAM_SIZE_MB, s_psram_bytes);
        }
    }
    ESP_LOGI(TAG, "target=esp32s3 flash_bytes=%u psram_bytes=%u psram_mode=%s", s_flash_bytes, s_psram_bytes,
             detected_psram_mode());
    ESP_LOGI(TAG, "missing: %s", board_missing_fields());
    if (!s_match) ESP_LOGW(TAG, "%s", s_mismatch);
}
