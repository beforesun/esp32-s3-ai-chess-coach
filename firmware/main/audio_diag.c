#include "audio_diag.h"

#include <stdlib.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/i2s_std.h"
#include "esp_check.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "board_config.h"
#include "board_status.h"

#if !(defined(BOARD_BUTTON_PIN) && BOARD_BUTTON_PIN >= 0)
#include "driver/i2c_master.h"
#include "freertos/semphr.h"
#endif

static const char *TAG = "audio";
static i2s_chan_handle_t s_tx;
static i2s_chan_handle_t s_rx;
static bool s_ready;
static volatile bool s_playing;

bool audio_is_playing(void) { return s_playing; }
void audio_release(uint8_t *buffer) { free(buffer); }

#if defined(BOARD_BUTTON_PIN) && BOARD_BUTTON_PIN >= 0

static bool s_button_ready;

esp_err_t expander_prepare(void) {
    if (s_button_ready) return ESP_OK;
    gpio_config_t io = {
        .pin_bit_mask = 1ULL << BOARD_BUTTON_PIN,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&io), TAG, "button gpio config failed");
    s_button_ready = true;
    ESP_LOGI(TAG, "Direct GPIO%d is the button (active low, internal pull-up)", BOARD_BUTTON_PIN);
    return ESP_OK;
}

bool expander_inputs(uint8_t *porta, uint8_t *portb) {
    if (!s_button_ready) return false;
    int level = gpio_get_level(BOARD_BUTTON_PIN);
    if (porta != NULL) *porta = 0xFF;
    if (portb != NULL) *portb = level ? 0xFF : 0xFE;
    return true;
}

bool expander_button_down(void) {
    if (!s_button_ready) return false;
    return gpio_get_level(BOARD_BUTTON_PIN) == 0;
}

#else

static i2c_master_bus_handle_t s_bus;
static i2c_master_dev_handle_t s_expander;
static SemaphoreHandle_t s_expander_lock;
static bool s_expander_ready;

/* H2 pin 9 is MCP23017 GPB0. Pressed ties it to H2 pin 10, ground. */
#define EXPANDER_IODIRB 0x01
#define EXPANDER_GPPUB 0x0D
#define EXPANDER_GPIOB 0x13
#define EXPANDER_BUTTON_BIT 0

static esp_err_t expander_update(uint8_t reg, uint8_t mask, uint8_t value) {
    uint8_t current = 0;
    esp_err_t err = i2c_master_transmit_receive(s_expander, &reg, 1, &current, 1, 100);
    if (err != ESP_OK) return err;
    uint8_t next = (uint8_t)((current & (uint8_t)~mask) | (value & mask));
    uint8_t wr[2] = {reg, next};
    return i2c_master_transmit(s_expander, wr, sizeof(wr), 100);
}

esp_err_t expander_prepare(void) {
    if (BOARD_AUDIO_EXPANDER_ADDR == 0 || BOARD_AUDIO_EXPANDER_SDA < 0 || BOARD_AUDIO_EXPANDER_SCL < 0) {
        return ESP_ERR_INVALID_STATE;
    }
    if (s_expander_lock == NULL) s_expander_lock = xSemaphoreCreateMutex();
    if (s_expander_lock == NULL) return ESP_ERR_NO_MEM;
    if (xSemaphoreTake(s_expander_lock, pdMS_TO_TICKS(200)) != pdTRUE) return ESP_ERR_TIMEOUT;
    esp_err_t err = ESP_OK;
    if (!s_expander_ready) {
        if (s_bus == NULL) {
            i2c_master_bus_config_t bus_cfg = {
                .clk_source = I2C_CLK_SRC_DEFAULT,
                .i2c_port = BOARD_AUDIO_I2C_PORT,
                .sda_io_num = BOARD_AUDIO_EXPANDER_SDA,
                .scl_io_num = BOARD_AUDIO_EXPANDER_SCL,
                .glitch_ignore_cnt = 7,
                .flags.enable_internal_pullup = true,
            };
            err = i2c_new_master_bus(&bus_cfg, &s_bus);
        }
        if (err == ESP_OK && s_expander == NULL) {
            i2c_device_config_t dev_cfg = {
                .dev_addr_length = I2C_ADDR_BIT_LEN_7,
                .device_address = BOARD_AUDIO_EXPANDER_ADDR,
                .scl_speed_hz = 100000,
            };
            err = i2c_master_bus_add_device(s_bus, &dev_cfg, &s_expander);
        }
        if (err == ESP_OK) err = expander_update(0x00, (uint8_t)(1U << BOARD_AUDIO_AMP_BIT), 0);
        if (err == ESP_OK) {
            err = expander_update(0x14, (uint8_t)(1U << BOARD_AUDIO_AMP_BIT), (uint8_t)(1U << BOARD_AUDIO_AMP_BIT));
        }
        if (err == ESP_OK) err = expander_update(EXPANDER_IODIRB, 1U << EXPANDER_BUTTON_BIT, 1U << EXPANDER_BUTTON_BIT);
        if (err == ESP_OK) err = expander_update(EXPANDER_GPPUB, 1U << EXPANDER_BUTTON_BIT, 1U << EXPANDER_BUTTON_BIT);
        if (err == ESP_OK) {
            s_expander_ready = true;
            ESP_LOGI(TAG, "MCP23017 GPA%d is the amplifier, GPB%d is the button", BOARD_AUDIO_AMP_BIT, EXPANDER_BUTTON_BIT);
        }
    }
    xSemaphoreGive(s_expander_lock);
    return err;
}

bool expander_inputs(uint8_t *porta, uint8_t *portb) {
    if (!s_expander_ready || s_expander_lock == NULL) return false;
    if (xSemaphoreTake(s_expander_lock, pdMS_TO_TICKS(50)) != pdTRUE) return false;
    uint8_t reg = 0x12;
    esp_err_t err = i2c_master_transmit_receive(s_expander, &reg, 1, porta, 1, 100);
    reg = EXPANDER_GPIOB;
    if (err == ESP_OK) err = i2c_master_transmit_receive(s_expander, &reg, 1, portb, 1, 100);
    xSemaphoreGive(s_expander_lock);
    return err == ESP_OK;
}

bool expander_button_down(void) {
    uint8_t porta = 0xFF;
    uint8_t portb = 0xFF;
    if (!expander_inputs(&porta, &portb)) return false;
    return (portb & (1U << EXPANDER_BUTTON_BIT)) == 0;
}

#endif

static esp_err_t enable_amplifier(void) {
#if BOARD_AUDIO_PIN_PA >= 0
    gpio_config_t io = {
        .pin_bit_mask = 1ULL << BOARD_AUDIO_PIN_PA,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&io), TAG, "amplifier pin failed");
    gpio_set_level(BOARD_AUDIO_PIN_PA, 1);
    ESP_LOGI(TAG, "MAX98357A enabled on direct GPIO%d", BOARD_AUDIO_PIN_PA);
    return ESP_OK;
#else
    esp_err_t err = expander_prepare();
    if (err == ESP_OK) {
        ESP_LOGI(TAG, "MAX98357A enabled on MCP23017 GPA%d", BOARD_AUDIO_AMP_BIT);
    }
    return err;
#endif
}

esp_err_t audio_diag_init(void) {
    if (s_ready) return ESP_OK;
    if (!board_audio_i2s_ready()) {
        ESP_LOGW(TAG, "%s", board_audio_reason());
        return ESP_ERR_INVALID_STATE;
    }
    esp_err_t amp = enable_amplifier();
    if (amp != ESP_OK) ESP_LOGW(TAG, "amplifier enable failed: %s", esp_err_to_name(amp));
    i2s_chan_config_t channel = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    channel.auto_clear = true;
    channel.dma_desc_num = 8;
    channel.dma_frame_num = 512;
    ESP_RETURN_ON_ERROR(i2s_new_channel(&channel, &s_tx, &s_rx), TAG, "i2s channel failed");
    i2s_std_config_t standard = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(BOARD_AUDIO_SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {
            .mclk = BOARD_AUDIO_PIN_MCLK >= 0 ? BOARD_AUDIO_PIN_MCLK : I2S_GPIO_UNUSED,
            .bclk = BOARD_AUDIO_PIN_BCLK,
            .ws = BOARD_AUDIO_PIN_WS,
            .dout = BOARD_AUDIO_PIN_DOUT,
            .din = BOARD_AUDIO_PIN_DIN >= 0 ? BOARD_AUDIO_PIN_DIN : I2S_GPIO_UNUSED,
            .invert_flags = {
                .mclk_inv = false,
                .bclk_inv = false,
                .ws_inv = false,
            },
        },
    };
    standard.clk_cfg.mclk_multiple = I2S_MCLK_MULTIPLE_256;
    ESP_RETURN_ON_ERROR(i2s_channel_init_std_mode(s_tx, &standard), TAG, "speaker init failed");
    ESP_RETURN_ON_ERROR(i2s_channel_init_std_mode(s_rx, &standard), TAG, "microphone init failed");
    ESP_RETURN_ON_ERROR(i2s_channel_enable(s_tx), TAG, "speaker enable failed");
    ESP_RETURN_ON_ERROR(i2s_channel_enable(s_rx), TAG, "microphone enable failed");
    s_ready = true;
    return ESP_OK;
}

static void write_wav_header(uint8_t *header, uint32_t pcm_bytes, uint32_t rate) {
    memcpy(header, "RIFF", 4);
    uint32_t chunk = 36 + pcm_bytes;
    memcpy(header + 4, &chunk, 4);
    memcpy(header + 8, "WAVEfmt ", 8);
    uint32_t fmt = 16;
    uint16_t audio_format = 1;
    uint16_t channels = 1;
    uint32_t byte_rate = rate * 2;
    uint16_t block = 2;
    uint16_t bits = 16;
    memcpy(header + 16, &fmt, 4);
    memcpy(header + 20, &audio_format, 2);
    memcpy(header + 22, &channels, 2);
    memcpy(header + 24, &rate, 4);
    memcpy(header + 28, &byte_rate, 4);
    memcpy(header + 32, &block, 2);
    memcpy(header + 34, &bits, 2);
    memcpy(header + 36, "data", 4);
    memcpy(header + 40, &pcm_bytes, 4);
}

esp_err_t audio_record_wav(uint8_t **out, size_t *length, int milliseconds) {
    *out = NULL;
    *length = 0;
    if (s_playing) return ESP_ERR_INVALID_STATE;
    esp_err_t err = audio_diag_init();
    if (err != ESP_OK) return err;
    if (milliseconds < 200) milliseconds = 200;
    if (milliseconds > 4000) milliseconds = 4000;
    size_t mono_bytes = (size_t)BOARD_AUDIO_SAMPLE_RATE * 2 * (size_t)milliseconds / 1000;
    size_t stereo_bytes = mono_bytes * 2;
    uint8_t *stereo = malloc(stereo_bytes);
    uint8_t *wav = malloc(44 + mono_bytes);
    if (stereo == NULL || wav == NULL) {
        free(stereo);
        free(wav);
        return ESP_ERR_NO_MEM;
    }
    size_t filled = 0;
    while (filled < stereo_bytes && !s_playing) {
        size_t got = 0;
        err = i2s_channel_read(s_rx, stereo + filled, stereo_bytes - filled, &got, 200);
        if (err != ESP_OK) {
            free(stereo);
            free(wav);
            return err;
        }
        filled += got;
    }
    size_t pairs = filled / 4;
    int16_t *in = (int16_t *)stereo;
    int16_t *mono = (int16_t *)(wav + 44);
    for (size_t i = 0; i < pairs; ++i) mono[i] = in[i * 2];
    free(stereo);
    write_wav_header(wav, (uint32_t)(pairs * 2), BOARD_AUDIO_SAMPLE_RATE);
    *out = wav;
    *length = 44 + pairs * 2;
    return ESP_OK;
}

esp_err_t audio_play_wav(const uint8_t *wav, size_t length) {
    if (length < 44 || memcmp(wav, "RIFF", 4) != 0) return ESP_ERR_INVALID_ARG;
    esp_err_t err = audio_diag_init();
    if (err != ESP_OK) return err;
    s_playing = true;
    const uint8_t *pcm = wav + 44;
    size_t remaining = length - 44;
    if (remaining % 2) remaining--;
    static int16_t block[256];
    size_t offset = 0;
    int stalls = 0;
    while (offset + 1 < remaining) {
        size_t samples = (remaining - offset) / 2;
        if (samples > 128) samples = 128;
        const int16_t *mono = (const int16_t *)(pcm + offset);
        for (size_t i = 0; i < samples; ++i) {
            block[i * 2] = mono[i];
            block[i * 2 + 1] = mono[i];
        }
        size_t wrote = 0;
        err = i2s_channel_write(s_tx, block, samples * 4, &wrote, 1000);
        if (wrote >= 4) {
            offset += (wrote / 4) * 2;
            stalls = 0;
            continue;
        }
        if (++stalls > 40) {
            ESP_LOGW(TAG, "speaker stalled at %u of %u bytes", (unsigned)offset, (unsigned)remaining);
            break;
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
    /* Clock out a little silence so the last word leaves the DMA buffer. */
    memset(block, 0, sizeof(block));
    for (int pad = 0; pad < 8; ++pad) {
        size_t wrote = 0;
        i2s_channel_write(s_tx, block, sizeof(block), &wrote, 1000);
    }
    vTaskDelay(pdMS_TO_TICKS(300));
    s_playing = false;
    return err;
}
