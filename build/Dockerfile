FROM --platform=linux/amd64 ubuntu:24.04
# archive.ubuntu.com из сети заказчика недоступен — зеркало truenetwork (Яндекс отдаёт большие файлы с обрывами)
RUN sed -i 's|http://archive.ubuntu.com|http://mirror.truenetwork.ru|g; s|http://security.ubuntu.com|http://mirror.truenetwork.ru|g' \
      /etc/apt/sources.list.d/ubuntu.sources \
 && apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    debootstrap squashfs-tools zstd xz-utils mtools dosfstools fdisk \
    ca-certificates curl \
    ovmf qemu-system-x86 qemu-utils python3 \
 && rm -rf /var/lib/apt/lists/* \
 && printf 'timeout = 20\ntries = 10\nwaitretry = 3\nretry_connrefused = on\n' >> /etc/wgetrc
WORKDIR /work
