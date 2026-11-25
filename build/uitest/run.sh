#!/bin/bash
# build/uitest/run.sh "<шаги>" — прогон интерфейса со скриншотами в build/uitest/shots
cd "$(dirname "$0")/../.."
rm -rf build/uitest/shots
docker run --rm -v "$PWD/live/priemka":/app -v "$PWD/build/uitest":/t -v "$PWD/out/demo-flash":/flash priemka-ui /t/drive.sh /t/shots "$1"
