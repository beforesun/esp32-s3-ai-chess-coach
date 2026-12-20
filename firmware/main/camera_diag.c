#include "camera_diag.h"

#include <stdlib.h>
#include <string.h>

#include "esp_log.h"

#include "board_config.h"
#include "board_status.h"

static const char *TAG = "camera";

#if BOARD_CAMERA_ENABLE_DVP
#include "esp_camera.h"
#include "sensor.h"
#include "driver/i2c_master.h"

static void log_sccb_i2c_scan(void) {
    i2c_master_bus_config_t bus_cfg = {
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .i2c_port = I2C_NUM_1,
        .sda_io_num = BOARD_CAMERA_PIN_SDA,
        .scl_io_num = BOARD_CAMERA_PIN_SCL,
        .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = true,
    };
    i2c_master_bus_handle_t bus = NULL;
    if (i2c_new_master_bus(&bus_cfg, &bus) != ESP_OK || bus == NULL) {
        ESP_LOGW(TAG, "i2c scan bus init failed");
        return;
    }
    int found = 0;
    for (uint16_t addr = 0x08; addr < 0x78; ++addr) {
        if (i2c_master_probe(bus, addr, 30) == ESP_OK) {
            ESP_LOGI(TAG, "i2c scan found device at 0x%02x", addr);
            found++;
        }
    }
    if (found == 0) {
        ESP_LOGW(TAG, "i2c scan found NO devices on SDA=%d SCL=%d", BOARD_CAMERA_PIN_SDA, BOARD_CAMERA_PIN_SCL);
    }
    i2c_del_master_bus(bus);
}
static bool s_inited;
static camera_fb_t *s_active_fb;

static framesize_t camera_frame_size(void) {
    if (strcmp(BOARD_CAMERA_FRAME_SIZE, "QQVGA") == 0) return FRAMESIZE_QQVGA;
    if (strcmp(BOARD_CAMERA_FRAME_SIZE, "QVGA") == 0) return FRAMESIZE_QVGA;
    if (strcmp(BOARD_CAMERA_FRAME_SIZE, "VGA") == 0) return FRAMESIZE_VGA;
    if (strcmp(BOARD_CAMERA_FRAME_SIZE, "SVGA") == 0) return FRAMESIZE_SVGA;
    if (strcmp(BOARD_CAMERA_FRAME_SIZE, "XGA") == 0) return FRAMESIZE_XGA;
    if (strcmp(BOARD_CAMERA_FRAME_SIZE, "SXGA") == 0) return FRAMESIZE_SXGA;
    if (strcmp(BOARD_CAMERA_FRAME_SIZE, "UXGA") == 0) return FRAMESIZE_UXGA;
    return FRAMESIZE_INVALID;
}
#endif

esp_err_t camera_capture_jpeg(uint8_t **out, size_t *length) {
    *out = NULL;
    *length = 0;
    if (!board_camera_ready()) {
        ESP_LOGW(TAG, "%s", board_camera_reason());
        return ESP_ERR_INVALID_STATE;
    }
#if BOARD_CAMERA_ENABLE_DVP
    if (!s_inited) {
        framesize_t frame_size = camera_frame_size();
        if (frame_size == FRAMESIZE_INVALID) return ESP_ERR_INVALID_STATE;
        pixformat_t pixel_format = PIXFORMAT_JPEG;
        camera_config_t config = {
            .pin_pwdn = BOARD_CAMERA_PIN_PWDN,
            .pin_reset = BOARD_CAMERA_PIN_RESET,
            .pin_xclk = BOARD_CAMERA_PIN_XCLK,
            .pin_sccb_sda = BOARD_CAMERA_PIN_SDA,
            .pin_sccb_scl = BOARD_CAMERA_PIN_SCL,
            .pin_d7 = BOARD_CAMERA_PIN_D7,
            .pin_d6 = BOARD_CAMERA_PIN_D6,
            .pin_d5 = BOARD_CAMERA_PIN_D5,
            .pin_d4 = BOARD_CAMERA_PIN_D4,
            .pin_d3 = BOARD_CAMERA_PIN_D3,
            .pin_d2 = BOARD_CAMERA_PIN_D2,
            .pin_d1 = BOARD_CAMERA_PIN_D1,
            .pin_d0 = BOARD_CAMERA_PIN_D0,
            .pin_vsync = BOARD_CAMERA_PIN_VSYNC,
            .pin_href = BOARD_CAMERA_PIN_HREF,
            .pin_pclk = BOARD_CAMERA_PIN_PCLK,
            .xclk_freq_hz = BOARD_CAMERA_XCLK_HZ,
            .ledc_timer = LEDC_TIMER_0,
            .ledc_channel = LEDC_CHANNEL_0,
            .pixel_format = pixel_format,
            .frame_size = frame_size,
            .jpeg_quality = BOARD_CAMERA_JPEG_QUALITY > 0 ? BOARD_CAMERA_JPEG_QUALITY : 12,
            .fb_count = 2,
            .fb_location = CAMERA_FB_IN_PSRAM,
            .grab_mode = CAMERA_GRAB_LATEST,
        };
        esp_err_t err = esp_camera_init(&config);
        if (err != ESP_OK && config.xclk_freq_hz > 10000000) {
            ESP_LOGW(TAG, "camera init at %d Hz failed (%s), retrying at 10 MHz", config.xclk_freq_hz, esp_err_to_name(err));
            config.xclk_freq_hz = 10000000;
            err = esp_camera_init(&config);
        }
        if (err != ESP_OK) {
            ESP_LOGE(TAG, "camera init failed: %s", esp_err_to_name(err));
            log_sccb_i2c_scan();
            return err;
        }
        s_inited = true;
        sensor_t *sensor = esp_camera_sensor_get();
        if (sensor != NULL) {
            sensor->set_whitebal(sensor, 1);
            sensor->set_awb_gain(sensor, 1);
            sensor->set_wb_mode(sensor, 0);
            sensor->set_exposure_ctrl(sensor, 1);
            sensor->set_aec2(sensor, 1);
            sensor->set_ae_level(sensor, 0);
            sensor->set_gain_ctrl(sensor, 1);
            sensor->set_gainceiling(sensor, GAINCEILING_8X);
            sensor->set_brightness(sensor, 0);
            sensor->set_contrast(sensor, 0);
        }
        /* Discard initial frames so OV2640 AWB/AEC can settle after init. */
        for (int warm = 0; warm < 2; ++warm) {
            camera_fb_t *discard = esp_camera_fb_get();
            if (discard != NULL) esp_camera_fb_return(discard);
        }
    }
    if (s_active_fb != NULL) {
        esp_camera_fb_return(s_active_fb);
        s_active_fb = NULL;
    }
    camera_fb_t *frame = esp_camera_fb_get();
    if (frame == NULL) return ESP_FAIL;
    /* Zero-copy handoff: caller returns the DMA/PSRAM buffer via camera_release(). */
    s_active_fb = frame;
    *length = frame->len;
    *out = frame->buf;
    return ESP_OK;
#else
    return ESP_ERR_NOT_SUPPORTED;
#endif
}

void camera_release(uint8_t *buffer) {
#if BOARD_CAMERA_ENABLE_DVP
    if (s_active_fb != NULL && buffer == s_active_fb->buf) {
        esp_camera_fb_return(s_active_fb);
        s_active_fb = NULL;
        return;
    }
#endif
    free(buffer);
}
