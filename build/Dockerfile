FROM --platform=linux/amd64 ubuntu:24.04
RUN true \
 && apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    debootstrap squashfs-tools zstd xz-utils mtools dosfstools fdisk \
    ca-certificates curl \
    ovmf qemu-system-x86 qemu-utils python3 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /work
