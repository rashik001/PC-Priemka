#!/bin/bash
# Сборка флешки приёмки. Запуск на Mac/Linux с Docker (colima).
#   ./build.sh rootfs   — базовая система (долго, кэшируется)
#   ./build.sh image    — программа + образ (быстро)
#   ./build.sh          — всё
set -euo pipefail
cd "$(dirname "$0")"
docker build -q --platform linux/amd64 -t priemka-builder build >/dev/null
mkdir -p out
docker run --rm --privileged --platform linux/amd64 \
  -v priemka-cache:/cache -v "$PWD":/work priemka-builder \
  bash /work/build/build-in-container.sh "${1:-all}"
