#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
# =============================================================================
# Stock Android Full Modem Diagnostic Capture
# =============================================================================
# PURPOSE: Capture EVERYTHING needed from stock Android so we NEVER have to
# boot stock again. Run this when modem is fully online (registered on network).
#
# PREREQUISITES:
# - Device booted into stock Android
# - ADB connected and authorized (adb devices shows device)
# - Modem is ONLINE (check: adb shell getprop gsm.network.type should show LTE/NR)
# - Root access available (adb root or su)
#
# USAGE:
#   ./stock-android-full-capture.sh [output_dir]
#   Default output: ./stock-capture-$(date +%Y%m%d-%H%M%S)/
#
# OUTPUT: ~50-100 files covering every modem subsystem. Each file is self-documenting.
# =============================================================================

set -euo pipefail

# Output directory
OUTDIR="${1:-./stock-capture-$(date +%Y%m%d-%H%M%S)}"
mkdir -p "$OUTDIR"

# Log file for the capture itself
LOGFILE="$OUTDIR/capture.log"
exec > >(tee -a "$LOGFILE") 2>&1

echo "============================================="
echo "Stock Android Full Modem Diagnostic Capture"
echo "Started: $(date)"
echo "Output:  $OUTDIR"
echo "============================================="

# Helper: run adb shell command, save output to file
capture() {
    local file="$1"
    shift
    echo "[CAPTURE] $file: $*"
    adb shell "$@" > "$OUTDIR/$file" 2>&1 || echo "[WARN] Command failed: $*" >> "$OUTDIR/$file"
}

# Helper: run adb shell as root
capture_root() {
    local file="$1"
    shift
    echo "[CAPTURE] $file (root): $*"
    adb shell "su -c '$*'" > "$OUTDIR/$file" 2>&1 || \
    adb shell "$@" > "$OUTDIR/$file" 2>&1 || \
    echo "[WARN] Command failed (tried root and non-root): $*" >> "$OUTDIR/$file"
}

# Helper: pull file from device
pull_file() {
    local remote="$1"
    local local_name="$2"
    echo "[PULL] $remote -> $local_name"
    adb pull "$remote" "$OUTDIR/$local_name" 2>&1 || echo "[WARN] Pull failed: $remote"
}

# Check ADB connection
echo ""
echo "=== PRE-FLIGHT CHECKS ==="
if ! adb devices 2>/dev/null | grep -q "device$"; then
    echo "ERROR: No ADB device found. Connect device and authorize ADB first."
    exit 1
fi
echo "ADB device connected."

# Try to get root
adb root 2>/dev/null || echo "adb root failed (may need su instead)"
sleep 1

# Check modem state
NETWORK_TYPE=$(adb shell getprop gsm.network.type 2>/dev/null | tr -d '\r')
echo "Network type: $NETWORK_TYPE"
if [ "$NETWORK_TYPE" = "Unknown" ] || [ -z "$NETWORK_TYPE" ]; then
    echo "WARNING: Modem may not be online yet. Capture will proceed but QMI queries may fail."
    echo "Wait for modem to register on network, then re-run."
fi

# =========================================================================
# SECTION 1: SYSTEM PROPERTIES (modem/radio/telephony related)
# =========================================================================
echo ""
echo "=== SECTION 1: SYSTEM PROPERTIES ==="

capture "props_all_radio.txt" "getprop | grep -iE 'radio|ril|gsm|telephony|modem|mbn|mcfg|esoc|mdm|ims|data\.|carrier|sim|nitz|baseband|persist\.vendor\.radio|vendor\.radio'"
capture "props_all.txt" "getprop"
capture "props_persist_radio.txt" "getprop | grep 'persist.*radio'"
capture "props_vendor_radio.txt" "getprop | grep 'vendor.*radio'"

# =========================================================================
# SECTION 2: DMESG - FULL KERNEL LOG
# =========================================================================
echo ""
echo "=== SECTION 2: KERNEL LOGS ==="

capture_root "dmesg_full.txt" "dmesg"
capture_root "dmesg_esoc.txt" "dmesg | grep -iE 'esoc|mdm|sdx55|ext-sdx'"
capture_root "dmesg_mhi.txt" "dmesg | grep -iE 'mhi|sahara'"
capture_root "dmesg_pcie.txt" "dmesg | grep -iE 'pcie|pci '"
capture_root "dmesg_qrtr.txt" "dmesg | grep -iE 'qrtr|qipcrtr'"
capture_root "dmesg_qmi.txt" "dmesg | grep -iE 'qmi|rmnet|ipa '"
capture_root "dmesg_modem_boot.txt" "dmesg | grep -iE 'esoc|mdm|mhi|sahara|pbl|sbl|amss|boot|subsys|pcie2|sdx55|ks_bridge|efs|rmtefs'"
capture_root "dmesg_gpio.txt" "dmesg | grep -iE 'gpio|pinctrl|tlmm'"
capture_root "dmesg_spmi.txt" "dmesg | grep -iE 'spmi|pmic|pmx|pm8150'"

# =========================================================================
# SECTION 3: LOGCAT - RADIO AND MODEM LOGS
# =========================================================================
echo ""
echo "=== SECTION 3: LOGCAT ==="

# Radio buffer (most important for modem debugging)
capture "logcat_radio.txt" "logcat -b radio -d"
# Main buffer filtered for modem
capture "logcat_modem.txt" "logcat -b main -d | grep -iE 'ril|qcrild|mcfg|pdc|mbn|esoc|mdm|modem|qmi|ims|carrier|band|network|register|attach|lte|nr5g|nas|wds|dms|uim|voice|ssctl|ks_bridge|sahara'"
# Kernel buffer via logcat
capture "logcat_kernel.txt" "logcat -b kernel -d | head -10000"
# Events buffer
capture "logcat_events_telephony.txt" "logcat -b events -d | grep -iE 'telephony|carrier|sim|network|radio|signal|cell|register'"

# =========================================================================
# SECTION 4: ESOC / SUBSYSTEM STATE
# =========================================================================
echo ""
echo "=== SECTION 4: ESOC / SUBSYSTEM ==="

capture_root "esoc_full.txt" "find /sys/bus/esoc/ -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\;"
capture_root "subsys_full.txt" "find /sys/bus/msm_subsys/ -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\;"
capture_root "esoc_devs.txt" "ls -laR /sys/bus/esoc/devices/ 2>/dev/null"

# =========================================================================
# SECTION 5: MHI STATE (channels, devices, attributes)
# =========================================================================
echo ""
echo "=== SECTION 5: MHI ==="

capture_root "mhi_devices_full.txt" "find /sys/bus/mhi/devices/ -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\;"
capture_root "mhi_drivers.txt" "find /sys/bus/mhi/drivers/ -type f -name 'uevent' -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\;"
capture_root "mhi_debugfs.txt" "find /sys/kernel/debug/mhi/ -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\; 2>/dev/null"
capture_root "mhi_dev_nodes.txt" "ls -la /dev/mhi_* 2>/dev/null"

# =========================================================================
# SECTION 6: PCIe STATE
# =========================================================================
echo ""
echo "=== SECTION 6: PCIe ==="

capture_root "pcie_devices.txt" "find /sys/bus/pci/devices/ -maxdepth 2 -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\;"
capture_root "pcie_modem.txt" "find /sys/bus/pci/devices/ -type f -name vendor -exec sh -c 'v=\$(cat {}); if [ \"\$v\" = \"0x17cb\" ]; then d=\$(dirname {}); echo \"=== \$d ===\"; for f in \$d/*; do [ -f \$f ] && echo \"--- \$(basename \$f) ---\" && cat \$f 2>/dev/null; done; fi' \\;"
capture_root "pcie_config_space.txt" "for d in /sys/bus/pci/devices/*; do v=\$(cat \$d/vendor 2>/dev/null); if [ \"\$v\" = \"0x17cb\" ]; then echo \"=== \$d ===\"; xxd \$d/config 2>/dev/null | head -32; echo; fi; done"
capture_root "pcie_resource.txt" "for d in /sys/bus/pci/devices/*; do v=\$(cat \$d/vendor 2>/dev/null); if [ \"\$v\" = \"0x17cb\" ]; then echo \"=== \$d ===\"; cat \$d/resource 2>/dev/null; echo; fi; done"
capture_root "pcie_debugfs.txt" "find /sys/kernel/debug/pci/ -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\; 2>/dev/null"

# =========================================================================
# SECTION 7: QRTR STATE (QMI routing)
# =========================================================================
echo ""
echo "=== SECTION 7: QRTR ==="

capture_root "qrtr_lookup.txt" "qrtr-lookup 2>/dev/null || cat /d/qrtr 2>/dev/null || echo 'qrtr-lookup not available, trying /proc/net/qrtr'"
capture_root "qrtr_proc.txt" "cat /proc/net/qrtr 2>/dev/null"
capture_root "qrtr_debugfs.txt" "find /sys/kernel/debug/qrtr/ -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\; 2>/dev/null"
# Try to list all QRTR services via qrtr-ns
capture_root "qrtr_ns_dump.txt" "qrtr-ns -d 2>/dev/null || echo 'qrtr-ns not available'"

# =========================================================================
# SECTION 8: QMI QUERIES (via qmicli if available, or raw QMI)
# =========================================================================
echo ""
echo "=== SECTION 8: QMI QUERIES ==="

# Check if qmicli exists on stock
HAS_QMICLI=$(adb shell "which qmicli 2>/dev/null" | tr -d '\r')
if [ -n "$HAS_QMICLI" ]; then
    echo "qmicli found at $HAS_QMICLI"
    QMI_DEV="qrtr://0"  # Stock Android uses node 0 or direct device

    capture "qmi_dms_info.txt" "qmicli -d $QMI_DEV --dms-get-manufacturer && qmicli -d $QMI_DEV --dms-get-model && qmicli -d $QMI_DEV --dms-get-revision && qmicli -d $QMI_DEV --dms-get-ids && qmicli -d $QMI_DEV --dms-get-operating-mode && qmicli -d $QMI_DEV --dms-get-band-capabilities && qmicli -d $QMI_DEV --dms-get-factory-sku"
    capture "qmi_nas_info.txt" "qmicli -d $QMI_DEV --nas-get-serving-system && qmicli -d $QMI_DEV --nas-get-system-info && qmicli -d $QMI_DEV --nas-get-signal-strength && qmicli -d $QMI_DEV --nas-get-rf-band-information && qmicli -d $QMI_DEV --nas-get-system-selection-preference && qmicli -d $QMI_DEV --nas-get-operator-name && qmicli -d $QMI_DEV --nas-get-home-network"
    capture "qmi_uim_info.txt" "qmicli -d $QMI_DEV --uim-get-card-status"
    capture "qmi_wds_info.txt" "qmicli -d $QMI_DEV --wds-get-current-settings && qmicli -d $QMI_DEV --wds-get-channel-rates && qmicli -d $QMI_DEV --wds-get-autoconnect-settings"
    capture "qmi_pdc_info.txt" "qmicli -d $QMI_DEV --pdc-list-configs=platform && qmicli -d $QMI_DEV --pdc-list-configs=software"
    capture "qmi_voice_info.txt" "qmicli -d $QMI_DEV --voice-get-config 2>/dev/null || echo 'voice query failed'"
else
    echo "qmicli NOT found on stock Android — will use alternative methods"
fi

# =========================================================================
# SECTION 9: DIAG NV ITEMS (critical modem configuration)
# =========================================================================
echo ""
echo "=== SECTION 9: DIAG NV ITEMS ==="

# Push our diag_nv.py tool to the device for NV reads
# First check if Python3 is available
HAS_PYTHON=$(adb shell "which python3 2>/dev/null || which python 2>/dev/null" | tr -d '\r')
if [ -n "$HAS_PYTHON" ]; then
    echo "Python found: $HAS_PYTHON"
    # Push diag tools
    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
    if [ -f "$SCRIPT_DIR/diag_nv.py" ]; then
        adb push "$SCRIPT_DIR/diag_nv.py" /data/local/tmp/

        # Read critical NV items
        # NV 550: IMEI
        # NV 946: LTE band preference
        # NV 441: WCDMA band preference
        # NV 6828: RF band capabilities
        # NV 10: NAM
        # NV 85: Preferred mode
        # NV 4398: LTE band priority
        # NV 453: operating mode preference
        # NV 855: network selection mode
        # NV 1877: EHRPD band class
        # NV 65633: carrier config
        # NV 6: ESN_ME
        # NV 0: ESN
        # NV 1192: MEID
        # NV 4: MIN
        # NV 176: HOME_SID_NID
        for nv in 0 4 6 10 85 176 441 453 550 855 946 1192 1877 4398 6828 65633; do
            capture_root "nv_${nv}.txt" "cd /data/local/tmp && $HAS_PYTHON diag_nv.py nv-read $nv"
        done
    else
        echo "diag_nv.py not found at $SCRIPT_DIR/diag_nv.py — skipping NV reads"
    fi
else
    echo "No Python on stock Android — will try DIAG via /dev/diag directly"

    # Try raw DIAG reads via /dev/diag if available
    capture_root "diag_dev_exists.txt" "ls -la /dev/diag /dev/wwan* /dev/mhi_* 2>/dev/null"
fi

# =========================================================================
# SECTION 10: EFS PARTITION DUMPS (CRITICAL - captures factory RF calibration)
# =========================================================================
echo ""
echo "=== SECTION 10: EFS PARTITION DUMPS ==="

mkdir -p "$OUTDIR/efs_dumps"

# Dump EFS partitions (8 MB each)
for part in mdm1m9kefs1 mdm1m9kefs2 mdm1m9kefs3 modemst1 modemst2; do
    echo "[PULL] Dumping $part..."
    adb shell "su -c 'dd if=/dev/block/by-name/$part bs=1M 2>/dev/null'" > "$OUTDIR/efs_dumps/${part}.bin" 2>/dev/null || \
    adb shell "dd if=/dev/block/by-name/$part bs=1M 2>/dev/null" > "$OUTDIR/efs_dumps/${part}.bin" 2>/dev/null || \
    echo "[WARN] Failed to dump $part"

    if [ -f "$OUTDIR/efs_dumps/${part}.bin" ] && [ -s "$OUTDIR/efs_dumps/${part}.bin" ]; then
        sha256sum "$OUTDIR/efs_dumps/${part}.bin" >> "$OUTDIR/efs_dumps/hashes.txt"
        ls -la "$OUTDIR/efs_dumps/${part}.bin" >> "$OUTDIR/efs_dumps/sizes.txt"
        # Check for IMGEFS magic at offset 0x28
        xxd -s 0x28 -l 8 "$OUTDIR/efs_dumps/${part}.bin" >> "$OUTDIR/efs_dumps/magic_bytes.txt" 2>/dev/null
    fi
done

# Also dump the full modem_a partition info
capture_root "modem_a_partition.txt" "ls -la /dev/block/by-name/modem* 2>/dev/null && echo '---' && mount | grep modem"

# =========================================================================
# SECTION 11: MCFG / PDC CONFIGURATION STATE
# =========================================================================
echo ""
echo "=== SECTION 11: MCFG / PDC ==="

# Cached MCFG on persist partition
mkdir -p "$OUTDIR/persist_mcfg"
capture_root "mcfg_persist_listing.txt" "find /mnt/vendor/persist/rfs/ -type f -ls 2>/dev/null"
capture_root "mcfg_persist_tree.txt" "find /mnt/vendor/persist/rfs/ -ls 2>/dev/null"

# Pull cached MCFG files
MCFG_FILES=$(adb shell "su -c 'find /mnt/vendor/persist/rfs/mdm/mpss/ -name \"mcfg_*\" -type f 2>/dev/null'" | tr -d '\r')
for f in $MCFG_FILES; do
    fname=$(basename "$f")
    echo "[PULL] $f"
    adb shell "su -c 'cat $f'" > "$OUTDIR/persist_mcfg/$fname" 2>/dev/null || echo "[WARN] Failed: $f"
done

# modem_config directory (where modem_config_mount_helper copies MBNs)
capture_root "mcfg_data_vendor.txt" "find /data/vendor/modem_config/ -type f -ls 2>/dev/null"
capture_root "mcfg_vendor_modem.txt" "find /vendor/modem/ -type f -ls 2>/dev/null"

# RFS (Remote File System) state
capture_root "rfs_listing.txt" "find /mnt/vendor/persist/rfs/ -ls 2>/dev/null"
capture_root "rfs_hashes.txt" "find /mnt/vendor/persist/rfs/mdm/ -type f -exec sh -c 'md5sum {} 2>/dev/null' \\;"

# Modem_a partition listing (if mounted)
capture_root "modem_a_listing.txt" "mount | grep modem && find /vendor/firmware_mnt/ -type f -ls 2>/dev/null || find /mnt/vendor/modem_a/ -type f -ls 2>/dev/null || echo 'modem_a not mounted'"

# =========================================================================
# SECTION 12: GPIO STATE (modem-related)
# =========================================================================
echo ""
echo "=== SECTION 12: GPIO STATE ==="

capture_root "gpio_debug.txt" "cat /sys/kernel/debug/gpio 2>/dev/null"
capture_root "gpio_pinctrl.txt" "cat /sys/kernel/debug/pinctrl/pinctrl-handles 2>/dev/null"
capture_root "gpio_tlmm.txt" "cat /sys/kernel/debug/pinctrl/3400000.pinctrl/pins 2>/dev/null"
capture_root "gpio_tlmm_groups.txt" "cat /sys/kernel/debug/pinctrl/3400000.pinctrl/pingroups 2>/dev/null"
capture_root "gpio_tlmm_mux.txt" "cat /sys/kernel/debug/pinctrl/3400000.pinctrl/pinmux-pins 2>/dev/null"

# Specific modem GPIOs (1, 3, 56, 57, 85)
for gpio in 1 3 56 57 85; do
    capture_root "gpio_${gpio}_state.txt" "cat /sys/kernel/debug/pinctrl/3400000.pinctrl/pins | grep 'pin $gpio '"
done

# =========================================================================
# SECTION 13: SPMI / PMIC STATE
# =========================================================================
echo ""
echo "=== SECTION 13: SPMI / PMIC ==="

capture_root "spmi_devices.txt" "find /sys/bus/spmi/devices/ -maxdepth 2 -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\;"
capture_root "spmi_debugfs.txt" "find /sys/kernel/debug/spmi/ -type f -exec sh -c 'echo \"=== {} ===\"; head -50 {} 2>/dev/null; echo' \\; 2>/dev/null"
# PMX55 modem PMIC (SID 8/9) - check if accessible on stock
capture_root "pmic_pmx55.txt" "find /sys/bus/spmi/devices/ -name '*-08' -o -name '*-09' 2>/dev/null | while read d; do echo \"=== \$d ===\"; ls -la \$d; done"

# =========================================================================
# SECTION 14: IPA (IP Accelerator) STATE
# =========================================================================
echo ""
echo "=== SECTION 14: IPA ==="

capture_root "ipa_debugfs.txt" "find /sys/kernel/debug/ipa/ -type f -exec sh -c 'echo \"=== {} ===\"; head -100 {} 2>/dev/null; echo' \\; 2>/dev/null"
capture_root "ipa_version.txt" "cat /sys/kernel/debug/ipa/version 2>/dev/null"
capture_root "ipa_stats.txt" "cat /sys/kernel/debug/ipa/stats 2>/dev/null"
capture_root "ipa_ep_reg.txt" "cat /sys/kernel/debug/ipa/ep_reg 2>/dev/null"
capture_root "ipa_rmnet.txt" "ip link show | grep rmnet"

# =========================================================================
# SECTION 15: NETWORK STATE (when modem is online)
# =========================================================================
echo ""
echo "=== SECTION 15: NETWORK STATE ==="

capture "network_ip.txt" "ip addr show"
capture "network_route.txt" "ip route show"
capture "network_ifconfig.txt" "ifconfig 2>/dev/null || ip addr"
capture "network_rmnet.txt" "ip link show | grep -E 'rmnet|wwan'"
capture "network_dns.txt" "cat /etc/resolv.conf 2>/dev/null; echo '---'; getprop | grep dns"

# =========================================================================
# SECTION 16: INIT SCRIPTS (modem-related services)
# =========================================================================
echo ""
echo "=== SECTION 16: INIT SCRIPTS ==="

# Pull all modem-related init.rc files
for rc in \
    /vendor/etc/init/hw/init.qcom.rc \
    /vendor/etc/init/hw/init.target.rc \
    /vendor/etc/init/hw/init.qcom.modem_links.rc \
    /vendor/etc/init/init.qti.modem.rc \
    /vendor/etc/init/init.qti.modem_links.rc \
    /vendor/etc/init/init.qti.qmux.rc \
    /vendor/etc/init/init.vendor.radio.rc \
    /vendor/etc/init/hw/init.blackshark.rc \
    /vendor/etc/init/init_mdm_helper.rc \
    /vendor/etc/init/vendor.qti.hardware.radio.atcmdfwd@1.0-service.rc \
    /vendor/etc/init/vendor.qti.hardware.radio.qcril-data2-hal@2.0-service.rc \
    /vendor/etc/init/rild.rc \
    /vendor/etc/init/qcrild.rc \
    /vendor/etc/init/qcrild2.rc; do
    fname=$(basename "$rc")
    echo "[PULL] $rc"
    adb shell "cat $rc 2>/dev/null" > "$OUTDIR/init_${fname}" 2>/dev/null || true
done

# Find any other modem-related init scripts
capture "init_modem_scripts.txt" "find /vendor/etc/init/ -name '*.rc' -exec grep -l -iE 'modem|mdm|esoc|ril|qcrild|ks_bridge|mcfg|mbn|sahara|mhi' {} \\; 2>/dev/null"

# Pull all found scripts
MODEM_RCS=$(adb shell "find /vendor/etc/init/ -name '*.rc' -exec grep -l -iE 'modem|mdm|esoc|ril|qcrild|ks_bridge|mcfg|mbn|sahara|mhi' {} \\; 2>/dev/null" | tr -d '\r')
for rc in $MODEM_RCS; do
    fname=$(basename "$rc" | sed 's/[^a-zA-Z0-9._-]/_/g')
    adb shell "cat $rc" > "$OUTDIR/init_${fname}" 2>/dev/null || true
done

# =========================================================================
# SECTION 17: LOADED KERNEL MODULES
# =========================================================================
echo ""
echo "=== SECTION 17: KERNEL MODULES ==="

capture_root "lsmod.txt" "lsmod 2>/dev/null || cat /proc/modules"
capture_root "modules_mhi.txt" "lsmod 2>/dev/null | grep -iE 'mhi|esoc|mdm|qrtr|qmi|ipa|rmnet|diag'"
capture_root "modules_params.txt" "for m in \$(lsmod 2>/dev/null | awk 'NR>1{print \$1}' | grep -iE 'mhi|esoc|mdm|qrtr|ipa|rmnet'); do echo \"=== \$m ===\"; find /sys/module/\$m/parameters/ -type f -exec sh -c 'echo \"\$(basename {}): \$(cat {})\"' \\; 2>/dev/null; echo; done"

# =========================================================================
# SECTION 18: THERMAL ZONES (modem-related)
# =========================================================================
echo ""
echo "=== SECTION 18: THERMAL ==="

capture "thermal_zones.txt" "for tz in /sys/class/thermal/thermal_zone*; do echo \"\$(basename \$tz): \$(cat \$tz/type 2>/dev/null) = \$(cat \$tz/temp 2>/dev/null)\"; done"
capture "thermal_modem.txt" "for tz in /sys/class/thermal/thermal_zone*; do t=\$(cat \$tz/type 2>/dev/null); case \$t in *mdm*|*modem*|*sdx*|*pa*|*qfe*|*wtr*) echo \"\$tz: \$t = \$(cat \$tz/temp 2>/dev/null)\";; esac; done"

# =========================================================================
# SECTION 19: RUNTIME PM STATE
# =========================================================================
echo ""
echo "=== SECTION 19: RUNTIME PM ==="

capture_root "rpm_pcie_modem.txt" "for d in /sys/bus/pci/devices/*; do v=\$(cat \$d/vendor 2>/dev/null); if [ \"\$v\" = \"0x17cb\" ]; then echo \"=== \$d ===\"; cat \$d/power/runtime_status 2>/dev/null; cat \$d/power/runtime_active_time 2>/dev/null; cat \$d/power/runtime_suspended_time 2>/dev/null; cat \$d/power/control 2>/dev/null; fi; done"
capture_root "rpm_mhi.txt" "for d in /sys/bus/mhi/devices/0306_*; do echo \"=== \$(basename \$d) ===\"; cat \$d/power/runtime_status 2>/dev/null; echo; done"

# =========================================================================
# SECTION 20: VENDOR FIRMWARE FILES
# =========================================================================
echo ""
echo "=== SECTION 20: FIRMWARE FILES ==="

# List all modem firmware
capture "firmware_modem.txt" "find /vendor/firmware/ -iname '*sdx55*' -o -iname '*mdm*' -o -iname '*modem*' -o -iname '*mhi*' -o -iname '*efs*' 2>/dev/null | sort"
capture "firmware_listing.txt" "find /vendor/firmware_mnt/ -type f -ls 2>/dev/null | head -500"
capture "firmware_sdx55_listing.txt" "find /vendor/firmware_mnt/image/sdx55m/ -type f -ls 2>/dev/null"
capture "firmware_sdx55_hashes.txt" "find /vendor/firmware_mnt/image/sdx55m/ -type f -exec md5sum {} \\; 2>/dev/null"

# Firmware version strings from SBL
capture_root "firmware_sbl_strings.txt" "strings /vendor/firmware_mnt/image/sdx55m/sbl1.mbn 2>/dev/null | grep -iE 'BOOT\.|SBL|QC_IMAGE|OEM|version|build|date'"
capture_root "firmware_qdsp_strings.txt" "strings /vendor/firmware_mnt/image/sdx55m/qdsp6sw.mbn 2>/dev/null | grep -iE 'MPSS\.|version|build|date|RMTEFS' | head -20"

# =========================================================================
# SECTION 21: RUNNING PROCESSES AND SERVICES
# =========================================================================
echo ""
echo "=== SECTION 21: SERVICES ==="

capture "services_modem.txt" "ps -A | grep -iE 'ril|qcrild|mdm|esoc|ks|mcfg|modem|qmi|ipa|netmgrd|diag|port-bridge|dataqti|mhi|sahara|rmt_storage|tqftpserv|pd_mapper|ssctl'"
capture "services_all.txt" "ps -A"
capture "services_init.txt" "getprop | grep 'init.svc' | grep -iE 'ril|qcrild|mdm|modem|ks|ims|diag|data|netmgr|port|qmi'"

# =========================================================================
# SECTION 22: DEV NODES
# =========================================================================
echo ""
echo "=== SECTION 22: DEV NODES ==="

capture_root "dev_mhi.txt" "ls -la /dev/mhi* 2>/dev/null"
capture_root "dev_qmi.txt" "ls -la /dev/qmi* /dev/cdc-wdm* 2>/dev/null"
capture_root "dev_diag.txt" "ls -la /dev/diag* 2>/dev/null"
capture_root "dev_smd.txt" "ls -la /dev/smd* 2>/dev/null"
capture_root "dev_modem.txt" "ls -la /dev/*modem* /dev/*mdm* /dev/*rmnet* /dev/*efs* 2>/dev/null"
capture_root "dev_block_modem.txt" "ls -la /dev/block/by-name/*modem* /dev/block/by-name/*efs* /dev/block/by-name/*mdm* 2>/dev/null"

# =========================================================================
# SECTION 23: DEBUGFS DUMPS
# =========================================================================
echo ""
echo "=== SECTION 23: DEBUGFS ==="

capture_root "debugfs_esoc.txt" "find /sys/kernel/debug/esoc/ -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\; 2>/dev/null"
capture_root "debugfs_mhi_states.txt" "find /sys/kernel/debug/mhi/ -name 'states' -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\; 2>/dev/null"
capture_root "debugfs_mhi_events.txt" "find /sys/kernel/debug/mhi/ -name 'events' -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\; 2>/dev/null"
capture_root "debugfs_qrtr.txt" "find /sys/kernel/debug/qrtr/ -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\; 2>/dev/null"
capture_root "debugfs_ipc_logging.txt" "find /sys/kernel/debug/ipc_logging/ -name 'log' -path '*mhi*' -exec sh -c 'echo \"=== {} ===\"; tail -200 {} 2>/dev/null; echo' \\; 2>/dev/null"
capture_root "debugfs_ipc_esoc.txt" "find /sys/kernel/debug/ipc_logging/ -name 'log' -path '*esoc*' -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\; 2>/dev/null"
capture_root "debugfs_ipc_pcie.txt" "find /sys/kernel/debug/ipc_logging/ -name 'log' -path '*pcie*' -exec sh -c 'echo \"=== {} ===\"; tail -200 {} 2>/dev/null; echo' \\; 2>/dev/null"

# =========================================================================
# SECTION 24: SELINUX CONTEXTS
# =========================================================================
echo ""
echo "=== SECTION 24: SELINUX ==="

capture_root "selinux_modem.txt" "ls -laZ /dev/mhi* /dev/diag /dev/qmi* /dev/smd* /dev/block/by-name/mdm* /dev/block/by-name/modem* 2>/dev/null"
capture_root "selinux_services.txt" "ps -AZ | grep -iE 'ril|qcrild|mdm|esoc|ks|diag|modem|qmi|ipa'"

# =========================================================================
# SECTION 25: MODEM CRASH LOGS (if any)
# =========================================================================
echo ""
echo "=== SECTION 25: CRASH LOGS ==="

capture_root "crash_tombstones.txt" "find /data/tombstones/ -name '*modem*' -o -name '*mdm*' -exec sh -c 'echo \"=== {} ===\"; head -50 {} 2>/dev/null; echo' \\; 2>/dev/null"
capture_root "crash_vendor.txt" "find /data/vendor/ramdump/ -type f -ls 2>/dev/null | head -50"
capture_root "crash_ramdump.txt" "find /data/vendor/ssrdump/ -type f -ls 2>/dev/null | head -50"

# =========================================================================
# SECTION 26: UEVENT DATABASE (for driver binding info)
# =========================================================================
echo ""
echo "=== SECTION 26: UEVENT ==="

capture_root "uevent_mhi.txt" "find /sys/bus/mhi/devices/ -name 'uevent' -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\;"
capture_root "uevent_pci_modem.txt" "for d in /sys/bus/pci/devices/*; do v=\$(cat \$d/vendor 2>/dev/null); if [ \"\$v\" = \"0x17cb\" ]; then echo \"=== \$d/uevent ===\"; cat \$d/uevent 2>/dev/null; echo; fi; done"
capture_root "uevent_esoc.txt" "find /sys/bus/esoc/devices/ -name 'uevent' -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null; echo' \\;"

# =========================================================================
# SECTION 27: MISC PARTITION (BCB state)
# =========================================================================
echo ""
echo "=== SECTION 27: MISC ==="

capture_root "misc_bcb.txt" "dd if=/dev/block/by-name/misc bs=64 count=1 2>/dev/null | xxd"

# =========================================================================
# SECTION 28: KS (Kickstart / EFS sync daemon) STATE
# =========================================================================
echo ""
echo "=== SECTION 28: KS DAEMON ==="

capture "ks_processes.txt" "ps -A | grep -iE 'ks_|kickstart|mhi_pipe'"
capture_root "ks_cmdline.txt" "for pid in \$(pidof ks 2>/dev/null); do echo \"PID \$pid:\"; cat /proc/\$pid/cmdline 2>/dev/null | tr '\\0' ' '; echo; cat /proc/\$pid/fd 2>/dev/null | head -20; echo '---'; done"
capture_root "ks_config.txt" "find /vendor/ -name 'ks*' -type f -exec sh -c 'echo \"=== {} ===\"; head -50 {} 2>/dev/null; echo' \\; 2>/dev/null"

# =========================================================================
# SECTION 29: CLOCKS AND REGULATORS (modem-related)
# =========================================================================
echo ""
echo "=== SECTION 29: CLOCKS / REGULATORS ==="

capture_root "clocks_pcie.txt" "cat /sys/kernel/debug/clk/clk_summary 2>/dev/null | grep -iE 'pcie|gcc_pcie'"
capture_root "regulators.txt" "cat /sys/kernel/debug/regulator/reg_dump 2>/dev/null | grep -iE 'vreg|bob|s[0-9]|l[0-9]' | head -100"
capture_root "regulators_pcie.txt" "cat /sys/kernel/debug/regulator/reg_dump 2>/dev/null | grep -iE 'pcie|modem'"

# =========================================================================
# SECTION 30: DEVICE TREE (runtime, as seen by kernel)
# =========================================================================
echo ""
echo "=== SECTION 30: DEVICE TREE ==="

# Dump modem-related DT nodes
capture_root "dt_mdm.txt" "find /proc/device-tree/soc/ -path '*mdm*' -type f -exec sh -c 'echo \"=== {} ===\"; xxd {} 2>/dev/null | head -5; echo' \\;"
capture_root "dt_pcie2.txt" "find /proc/device-tree/soc/ -path '*pcie@1c10000*' -type f -exec sh -c 'echo \"=== {} ===\"; xxd {} 2>/dev/null | head -5; echo' \\;"
capture_root "dt_esoc.txt" "find /proc/device-tree/soc/ -path '*esoc*' -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null | xxd | head -5; echo' \\; 2>/dev/null"
capture_root "dt_mhi.txt" "find /proc/device-tree/ -path '*mhi*' -type f -exec sh -c 'echo \"=== {} ===\"; cat {} 2>/dev/null | xxd | head -5; echo' \\; 2>/dev/null"

# =========================================================================
# SECTION 31: VENDOR LIBRARIES (modem-related)
# =========================================================================
echo ""
echo "=== SECTION 31: VENDOR LIBRARIES ==="

capture "vendor_libs_modem.txt" "find /vendor/lib64/ /vendor/lib/ -name '*modem*' -o -name '*ril*' -o -name '*qmi*' -o -name '*qcril*' -o -name '*esoc*' -o -name '*mdm*' -o -name '*mcfg*' -o -name '*mbn*' -o -name '*ks*' -o -name '*diag*' -o -name '*ipa*' 2>/dev/null | sort"
capture "vendor_bins_modem.txt" "find /vendor/bin/ -name '*modem*' -o -name '*ril*' -o -name '*qmi*' -o -name '*qcril*' -o -name '*esoc*' -o -name '*mdm*' -o -name '*mcfg*' -o -name '*ks*' -o -name '*diag*' -o -name '*ipa*' -o -name '*pd*' -o -name '*ssctl*' 2>/dev/null | sort"

# Pull key binaries for reverse engineering
for bin in \
    /vendor/bin/ks \
    /vendor/bin/mdm_helper \
    /vendor/bin/mdm_helper_proxy \
    /vendor/bin/subsystem_ramdump \
    /vendor/bin/pd-mapper; do
    fname=$(basename "$bin")
    if adb shell "test -f $bin" 2>/dev/null; then
        echo "[PULL] $bin"
        adb pull "$bin" "$OUTDIR/vendor_bin_${fname}" 2>/dev/null || true
    fi
done

# =========================================================================
# SECTION 32: RPMB STATE (if accessible)
# =========================================================================
echo ""
echo "=== SECTION 32: RPMB ==="

capture_root "rpmb_dev.txt" "ls -la /dev/block/mmcblk0rpmb /dev/mmcblk0rpmb 2>/dev/null || ls -la /dev/0:0:0:49476 /dev/block/sda 2>/dev/null || echo 'RPMB device not found via standard paths'"
capture_root "rpmb_ufs.txt" "find /sys/class/scsi_device/ -type l -exec sh -c 'echo \"=== {} ===\"; cat {}/device/type 2>/dev/null; cat {}/device/model 2>/dev/null; echo' \\; 2>/dev/null | head -50"

# =========================================================================
# SECTION 33: BATTERY / POWER STATE (for context)
# =========================================================================
echo ""
echo "=== SECTION 33: BATTERY ==="

capture "battery_status.txt" "cat /sys/class/power_supply/battery/status 2>/dev/null; echo; cat /sys/class/power_supply/battery/capacity 2>/dev/null"

# =========================================================================
# SECTION 34: BOOT PARTITION ANALYSIS
# =========================================================================
echo ""
echo "=== SECTION 34: BOOT ==="

capture_root "boot_cmdline.txt" "cat /proc/cmdline"
capture_root "boot_version.txt" "cat /proc/version"
capture_root "boot_config.txt" "cat /proc/config.gz 2>/dev/null | gunzip 2>/dev/null | grep -iE 'MHI|ESOC|QRTR|QCOM_MDM|MODEM|SAHARA|IPA|RMNET|QMI|DIAG' || echo 'config.gz not available'"

# =========================================================================
# SECTION 35: WWAN / RMNET INTERFACE STATE
# =========================================================================
echo ""
echo "=== SECTION 35: WWAN / RMNET ==="

capture "rmnet_interfaces.txt" "ip link show 2>/dev/null | grep -A2 -E 'rmnet|wwan'"
capture_root "rmnet_ctl.txt" "cat /sys/class/net/rmnet_data0/queues/rx-0/rps_cpus 2>/dev/null; echo '---'; find /sys/class/net/ -name 'rmnet*' -exec sh -c 'echo \"=== {} ===\"; ls {} 2>/dev/null' \\;"

# =========================================================================
# SUMMARY
# =========================================================================
echo ""
echo "============================================="
echo "Capture complete!"
echo "Output directory: $OUTDIR"
echo "File count: $(find "$OUTDIR" -type f | wc -l)"
echo "Total size: $(du -sh "$OUTDIR" | cut -f1)"
echo ""
echo "CRITICAL files to verify:"
echo "  - efs_dumps/mdm1m9kefs*.bin (should be 8 MB each)"
echo "  - dmesg_full.txt (should be non-empty)"
echo "  - logcat_radio.txt (should contain RIL/MCFG logs)"
echo "  - qrtr_lookup.txt (should list modem services)"
echo "  - props_all_radio.txt (should contain modem properties)"
echo ""
echo "Files that MUST be non-empty for a useful capture:"
ls -la "$OUTDIR/dmesg_full.txt" "$OUTDIR/logcat_radio.txt" "$OUTDIR/props_all_radio.txt" 2>/dev/null
echo ""
echo "EFS dump sizes:"
ls -la "$OUTDIR/efs_dumps/"*.bin 2>/dev/null
echo "============================================="
echo "Finished: $(date)"
