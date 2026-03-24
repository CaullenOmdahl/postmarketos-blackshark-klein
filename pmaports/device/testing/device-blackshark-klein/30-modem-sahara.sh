#!/bin/sh
# hooks-cleanup: Set firmware search path and load EFS after rootfs mount
#
# The SAHARA driver (mhi_sahara_sdx55m) loads from initramfs and probes
# when the MHI SAHARA channel appears. firmware_request_nowarn() fails
# initially because modem firmware (qdsp6sw.mbn etc.) is on rootfs.
# The driver's retry mechanism retries every second. This script sets
# the firmware search path so the next retry finds the firmware at
# /sysroot/lib/firmware/ (before switch_root makes /lib/firmware/ work).
#
# Also copies real EFS partition data to the firmware directory. Without
# this, the firmware package's 512-byte dummy efs files cause the modem
# to crash after ~10 minutes.

FW_DIR="/sysroot/lib/firmware/qcom/sdx55m"
mkdir -p "$FW_DIR"

# Copy EFS partitions (8MB each) before SAHARA driver retries
for part in mdm1m9kefs1:efs1.bin mdm1m9kefs2:efs2.bin mdm1m9kefs3:efs3.bin; do
	name="${part%%:*}"
	file="${part##*:}"
	dev="/dev/disk/by-partlabel/$name"
	if [ -b "$dev" ]; then
		dd if="$dev" of="$FW_DIR/$file" bs=1M 2>/dev/null
	fi
done

echo /sysroot/lib/firmware > /sys/module/firmware_class/parameters/path
