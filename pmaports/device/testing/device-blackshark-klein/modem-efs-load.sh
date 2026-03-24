#!/bin/sh
# Copy external modem EFS partitions to firmware directory.
# The SAHARA driver requests these as firmware images (IDs 16/17/20)
# during SBL boot. Without real EFS data, the modem boots with
# invalid NV settings and crashes after ~10 minutes.

FW_DIR="/lib/firmware/qcom/sdx55m"
mkdir -p "$FW_DIR"

for part in mdm1m9kefs1:efs1.bin mdm1m9kefs2:efs2.bin mdm1m9kefs3:efs3.bin; do
	name="${part%%:*}"
	file="${part##*:}"
	dev="/dev/disk/by-partlabel/$name"
	dst="$FW_DIR/$file"

	if [ -b "$dev" ]; then
		dd if="$dev" of="$dst" bs=1M 2>/dev/null
	fi
done
