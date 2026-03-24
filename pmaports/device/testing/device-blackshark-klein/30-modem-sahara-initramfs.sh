#!/bin/sh
# SAHARA modem firmware download — runs from initramfs hooks-cleanup
# Timing: hooks-cleanup runs AFTER rootfs is mounted at /sysroot,
# BEFORE switch_root. Firmware is at /sysroot/lib/firmware/qcom/sdx55m/.
# The modem's SBL watchdog has been running since XBL boot (~3-8s before
# kernel t=0), so we must complete before ~25s kernel-time.

FW_DIR="/sysroot/lib/firmware/qcom/sdx55m"
SAHARA_BIN="/usr/libexec/mhi-sahara"
MAX_WAIT=15

# Check if mhi-sahara binary is in initramfs
if [ ! -x "$SAHARA_BIN" ]; then
	return 0 2>/dev/null || exit 0
fi

# Check if any MHI SAHARA device exists (controller number may vary)
SAHARA_DEV=""
for d in /sys/bus/mhi/devices/*_SAHARA; do
	if [ -d "$d" ]; then
		SAHARA_DEV="$d"
		break
	fi
done
if [ -z "$SAHARA_DEV" ]; then
	return 0 2>/dev/null || exit 0
fi

# Check firmware available on rootfs
if [ ! -f "$FW_DIR/qdsp6sw.mbn" ]; then
	echo "[modem-sahara] No firmware at $FW_DIR, skipping"
	return 0 2>/dev/null || exit 0
fi

# Wait for wwan chardev (udevd may still be processing MHI bus events)
echo "[modem-sahara] Waiting for SAHARA chardev..."
CHARDEV=""
i=0
while [ $i -lt $MAX_WAIT ]; do
	for dev in /dev/wwan*firehose*; do
		if [ -c "$dev" ]; then
			CHARDEV="$dev"
			break 2
		fi
	done
	sleep 1
	i=$((i + 1))
done

if [ -z "$CHARDEV" ]; then
	echo "[modem-sahara] Chardev not available after ${MAX_WAIT}s, skipping"
	return 0 2>/dev/null || exit 0
fi

echo "[modem-sahara] Starting firmware download on $CHARDEV"
$SAHARA_BIN "$CHARDEV" "$FW_DIR" 2>&1
ret=$?
if [ $ret -eq 0 ]; then
	echo "[modem-sahara] Firmware download succeeded"
else
	echo "[modem-sahara] Firmware download failed (rc=$ret)"
fi
