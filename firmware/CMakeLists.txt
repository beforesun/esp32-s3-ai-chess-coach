cmake_minimum_required(VERSION 3.16)

# This board is the ESP32-S3 H2E Core. Do not switch this to esp32p4.
set(IDF_TARGET esp32s3)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(h2e_chess_coach)
