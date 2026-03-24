#!/bin/sh
# modem-firmware-load.sh - Load AMSS firmware to SDX55M modem via SAHARA protocol
#
# Triggered by udev when /dev/wwan*FIREHOSE chardev appears.
# Must complete within ~25s of modem SBL entry (33s watchdog).

CHARDEV="$1"
FW_DIR="/lib/firmware/qcom/sdx55m"
MODEM_PART="/dev/disk/by-partlabel/modem_b"
MODEM_MNT="/tmp/modem"
LOG_TAG="modem-fw"

log() {
	logger -t "$LOG_TAG" "$@"
	echo "$LOG_TAG: $@"
}

if [ -z "$CHARDEV" ]; then
	# Find the FIREHOSE chardev if not passed as argument
	for dev in /dev/wwan0p*FIREHOSE; do
		if [ -c "$dev" ]; then
			CHARDEV="$dev"
			break
		fi
	done
fi

if [ -z "$CHARDEV" ] || [ ! -c "$CHARDEV" ]; then
	log "ERROR: No FIREHOSE chardev found"
	exit 1
fi

log "Starting SAHARA firmware download on $CHARDEV"

# Try firmware directory first (from firmware package)
if [ -d "$FW_DIR" ] && [ -f "$FW_DIR/qdsp6sw.mbn" ]; then
	log "Using firmware from $FW_DIR"
	/usr/libexec/mhi-sahara "$CHARDEV" "$FW_DIR"
	exit $?
fi

# Fallback: mount modem partition
if [ -b "$MODEM_PART" ]; then
	log "Mounting modem partition"
	mkdir -p "$MODEM_MNT"
	mount -o ro "$MODEM_PART" "$MODEM_MNT" 2>/dev/null

	if [ -d "$MODEM_MNT/image" ]; then
		/usr/libexec/mhi-sahara "$CHARDEV" "$MODEM_MNT/image"
		ret=$?
		umount "$MODEM_MNT" 2>/dev/null
		exit $ret
	fi

	umount "$MODEM_MNT" 2>/dev/null
fi

log "ERROR: No firmware found"
exit 1
