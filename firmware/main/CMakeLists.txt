if(NOT EXISTS "${CMAKE_CURRENT_LIST_DIR}/wifi_secrets.h")
    file(COPY_FILE
        "${CMAKE_CURRENT_LIST_DIR}/wifi_secrets.example.h"
        "${CMAKE_CURRENT_LIST_DIR}/wifi_secrets.h")
endif()

idf_component_register(
    SRCS
        "main.c"
        "board_status.c"
        "runtime_config.c"
        "wifi_sta.c"
        "status_server.c"
        "host_link.c"
        "camera_diag.c"
        "audio_diag.c"
        "serial_link.c"
    INCLUDE_DIRS "."
    REQUIRES
        esp_wifi
        esp_event
        esp_netif
        esp_http_server
        esp_http_client
        nvs_flash
        esp_driver_gpio
        esp_driver_uart
        esp_driver_i2c
        esp_driver_i2s
        spi_flash
        heap
)
