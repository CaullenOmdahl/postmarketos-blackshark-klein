#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
# =============================================================================
# pmOS Modem State Capture (runs from HOST via SSH)
# =============================================================================
# Captures full modem diagnostic state from a running pmOS device.
# Run BEFORE and AFTER any modem test to create a diff-able baseline.
#
# USAGE:
#   ./pmos-modem-capture.sh [label] [device_ip]
#   Example: ./pmos-modem-capture.sh "before-pdc-activate" 172.16.42.1
#   Default label: timestamp, Default IP: 172.16.42.1
# =============================================================================

set -euo pipefail

LABEL="${1:-$(date +%Y%m%d-%H%M%S)}"
DEVICE="${2:-172.16.42.1}"
OUTDIR="./pmos-capture-${LABEL}"
SSH="sshpass -p '147147' ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 user@${DEVICE}"

mkdir -p "$OUTDIR"

echo "============================================="
echo "pmOS Modem State Capture: $LABEL"
echo "Device: $DEVICE"
echo "Output: $OUTDIR"
echo "============================================="

# Helper
cap() {
    local file="$1"
    shift
    echo "[CAP] $file"
    eval $SSH "\"$*\"" > "$OUTDIR/$file" 2>&1 || echo "[WARN] Failed: $*" >> "$OUTDIR/$file"
}

cap_root() {
    local file="$1"
    shift
    echo "[CAP] $file (root)"
    eval $SSH "\"doas sh -c '$*'\"" > "$OUTDIR/$file" 2>&1 || echo "[WARN] Failed: $*" >> "$OUTDIR/$file"
}

# Pre-flight
if ! ping -c 1 -W 2 "$DEVICE" >/dev/null 2>&1; then
    echo "ERROR: Device $DEVICE unreachable"
    exit 1
fi

# === BASIC STATE ===
cap "uptime.txt" "uptime && cat /proc/uptime"
cap "uname.txt" "uname -a"

# === QRTR ===
cap "qrtr_lookup.txt" "doas qrtr-lookup 2>/dev/null || echo 'qrtr-lookup not available'"
cap "qrtr_node3_services.txt" "doas qrtr-lookup 2>/dev/null | grep 'node=3' || echo 'no node 3'"
cap "qrtr_proc.txt" "cat /proc/net/qrtr 2>/dev/null || echo 'no /proc/net/qrtr'"

# === QMI QUERIES ===
for cmd in \
    "dms-get-operating-mode" \
    "dms-get-band-capabilities" \
    "dms-get-ids" \
    "dms-get-manufacturer" \
    "dms-get-model" \
    "dms-get-revision" \
    "dms-get-factory-sku" \
    "nas-get-serving-system" \
    "nas-get-system-info" \
    "nas-get-signal-strength" \
    "nas-get-rf-band-information" \
    "nas-get-system-selection-preference" \
    "nas-get-operator-name" \
    "nas-get-home-network" \
    "uim-get-card-status" \
    "wds-get-current-settings" \
    "wds-get-channel-rates" \
    "wds-get-autoconnect-settings"; do
    fname=$(echo "$cmd" | tr '-' '_')
    cap "qmi_${fname}.txt" "doas timeout 10 qmicli -d qrtr://3 --${cmd} 2>&1 || echo 'FAILED'"
done

# === PDC ===
cap "pdc_platform.txt" "doas timeout 10 qmicli -d qrtr://3 --pdc-list-configs=platform 2>&1"
cap "pdc_software.txt" "doas timeout 10 qmicli -d qrtr://3 --pdc-list-configs=software 2>&1"

# === ModemManager ===
cap "mm_list.txt" "doas timeout 10 mmcli -L 2>&1 || echo 'MM not available'"
cap "mm_modem.txt" "doas timeout 10 mmcli -m 0 2>&1 || echo 'no modem 0'"
cap "mm_sim.txt" "doas timeout 10 mmcli -i 0 2>&1 || echo 'no SIM 0'"

# === DMESG ===
cap "dmesg_full.txt" "dmesg"
cap "dmesg_mhi.txt" "dmesg | grep -iE 'mhi|sahara'"
cap "dmesg_pcie.txt" "dmesg | grep -iE 'pcie|pci '"
cap "dmesg_qrtr.txt" "dmesg | grep -iE 'qrtr|qipcrtr'"
cap "dmesg_modem.txt" "dmesg | grep -iE 'esoc|mdm|sdx55|modem|sahara|efs|firmware'"

# === PCIe ===
cap_root "pci_devices.txt" "lspci -vvv 2>/dev/null || echo 'lspci not available'"
cap "pci_modem.txt" "cat /sys/bus/pci/devices/0002:01:00.0/vendor /sys/bus/pci/devices/0002:01:00.0/device /sys/bus/pci/devices/0002:01:00.0/subsystem_vendor /sys/bus/pci/devices/0002:01:00.0/subsystem_device 2>/dev/null || echo 'modem PCI device not found'"
cap "pci_resource.txt" "cat /sys/bus/pci/devices/0002:01:00.0/resource 2>/dev/null || echo 'no resource file'"
cap "pci_config.txt" "doas xxd /sys/bus/pci/devices/0002:01:00.0/config 2>/dev/null | head -32 || echo 'no config'"

# === MHI ===
cap "mhi_devices.txt" "ls -la /sys/bus/mhi/devices/ 2>/dev/null"
cap "mhi_drivers.txt" "ls -la /sys/bus/mhi/drivers/ 2>/dev/null"
cap_root "mhi_debugfs.txt" "find /sys/kernel/debug/mhi/ -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\; 2>/dev/null || echo 'no MHI debugfs'"

# === GPIO ===
cap "gpio_debug.txt" "doas cat /sys/kernel/debug/gpio 2>/dev/null || echo 'no gpio debug'"
cap "gpio_modem.txt" "doas cat /sys/kernel/debug/gpio 2>/dev/null | grep -E 'gpio-(1|3|56|57|85) ' || echo 'no modem GPIOs found'"

# === EFS ===
cap "efs_files.txt" "ls -la /lib/firmware/qcom/sdx55m/efs*.bin 2>/dev/null"
cap "efs_hashes.txt" "sha256sum /lib/firmware/qcom/sdx55m/efs*.bin 2>/dev/null"
cap "efs_magic.txt" "for f in /lib/firmware/qcom/sdx55m/efs*.bin; do echo \"=== \$f ===\"; xxd -s 0x28 -l 8 \$f 2>/dev/null; done"

# === NETWORK ===
cap "network_ip.txt" "ip addr show"
cap "network_wwan.txt" "ip link show 2>/dev/null | grep -A2 -E 'wwan|rmnet'"
cap "network_route.txt" "ip route show"

# === PROCESSES ===
cap "processes_modem.txt" "ps aux | grep -iE 'qmi|modem|qrtr|mhi|diag|rmtfs|tqftpserv|pd.mapper|mm' | grep -v grep"
cap "services_modem.txt" "doas systemctl status ModemManager qrtr-ns rmtfs tqftpserv 2>&1 | head -60"

# === MODULES ===
cap "lsmod.txt" "lsmod | grep -iE 'mhi|qrtr|qmi|ipa|rmnet|wwan|diag|sahara'"

# === FIRMWARE FILES ===
cap "firmware_sdx55m.txt" "ls -la /lib/firmware/qcom/sdx55m/"
cap "firmware_hashes.txt" "sha256sum /lib/firmware/qcom/sdx55m/*.mbn /lib/firmware/qcom/sdx55m/*.elf 2>/dev/null"

# === SUMMARY ===
echo ""
echo "============================================="
echo "Capture complete: $OUTDIR"
echo "Files: $(find "$OUTDIR" -type f | wc -l)"
echo "Size: $(du -sh "$OUTDIR" | cut -f1)"
echo "============================================="
