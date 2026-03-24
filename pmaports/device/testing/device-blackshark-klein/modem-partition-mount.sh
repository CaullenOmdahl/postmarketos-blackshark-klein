#!/bin/sh
# Mount modem_a partition (VFAT) for MCFG carrier config access.
# Stock mounts this at /vendor/firmware_mnt; we use /lib/firmware/modem_a.
# Contains: image/sdx55m/ (firmware), image/modem_pr/mcfg/configs/ (241 MCFG configs)

MOUNT_POINT="/lib/firmware/modem_a"
PARTITION="/dev/disk/by-partlabel/modem_a"

if [ ! -b "$PARTITION" ]; then
    echo "modem_a partition not found"
    exit 0
fi

mkdir -p "$MOUNT_POINT"
mount -o ro,shortname=lower "$PARTITION" "$MOUNT_POINT"
echo "modem_a mounted at $MOUNT_POINT"
