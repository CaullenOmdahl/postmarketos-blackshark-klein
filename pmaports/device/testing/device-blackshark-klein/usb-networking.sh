#!/bin/sh
# USB NCM gadget setup for Black Shark 3 (klein)
# Ensures USB networking survives switch_root from initramfs

GADGET=/sys/kernel/config/usb_gadget/g1
FUNC=ncm.usb0
CONFIG=configs/c.1

# If gadget already has a UDC bound, just configure networking
if [ -d "$GADGET" ] && [ -n "$(cat "$GADGET/UDC" 2>/dev/null)" ]; then
	:
else
	# Create gadget from scratch
	mkdir -p "$GADGET"
	echo 0x18d1 > "$GADGET/idVendor"
	echo 0xd001 > "$GADGET/idProduct"
	mkdir -p "$GADGET/strings/0x409"
	echo "postmarketOS" > "$GADGET/strings/0x409/serialnumber"
	echo "postmarketOS" > "$GADGET/strings/0x409/manufacturer"
	echo "Black Shark 3" > "$GADGET/strings/0x409/product"

	mkdir -p "$GADGET/functions/$FUNC"
	mkdir -p "$GADGET/$CONFIG/strings/0x409"
	echo "NCM" > "$GADGET/$CONFIG/strings/0x409/configuration"
	ln -sf "$GADGET/functions/$FUNC" "$GADGET/$CONFIG/$FUNC" 2>/dev/null

	UDC=$(ls /sys/class/udc/ 2>/dev/null | head -1)
	[ -n "$UDC" ] && echo "$UDC" > "$GADGET/UDC"
fi

# Wait for usb0 to appear
for i in $(seq 1 20); do
	ip link show usb0 >/dev/null 2>&1 && break
	sleep 0.5
done

# Configure IP
ip addr flush dev usb0 2>/dev/null
ip addr add 172.16.42.1/16 dev usb0
ip link set usb0 up

# Start DHCP server if available
if command -v unudhcpd >/dev/null 2>&1; then
	unudhcpd -i usb0 -s 172.16.42.1 -c 172.16.42.2 &
fi
