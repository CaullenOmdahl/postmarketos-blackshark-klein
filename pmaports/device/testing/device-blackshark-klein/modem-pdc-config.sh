#!/bin/sh
# Load MCFG carrier configuration into SDX55M modem via QMI PDC over QRTR.
#
# This resolves DeviceNotReady (QMI error 52) by providing the modem with
# hardware and software carrier configurations from the modem_a partition.
#
# HW MCFG: Tells modem its hardware platform (SDX55M FUSION LA DSDS)
# SW MCFG: Tells modem which carrier network rules to use (ROW = Rest of World)
#
# WARNING: HW config activation triggers modem restart (kills PCIe link).
# The modem should recover automatically via MHI PCI reset.

set -eu

MCFG_BASE="/lib/firmware/modem_a/image/modem_pr/mcfg/configs"
PDC_TOOL="/usr/libexec/pdc-load-mcfg"
QRTR_NODE=3

# Wait for modem QRTR services (PDC is service 36)
echo "Waiting for modem PDC service on QRTR node $QRTR_NODE..."
count=0
while ! qmicli --silent -d qrtr://$QRTR_NODE --dms-get-operating-mode > /dev/null 2>&1; do
    count=$((count + 1))
    if [ "$count" -ge 90 ]; then
        echo "Modem not available after 90s, giving up"
        exit 1
    fi
    sleep 1
done
echo "Modem QMI available after ${count}s"

# Check current operating mode
MODE=$(qmicli --silent -d qrtr://$QRTR_NODE --dms-get-operating-mode 2>&1 || true)
echo "Current mode: $MODE"

# Load HW config (type=0) — tells modem its hardware platform
HW_MBN="$MCFG_BASE/mcfg_hw/generic/common/SDX55/FUSION/LA/DSDS/mcfg_hw.mbn"
if [ -f "$HW_MBN" ]; then
    echo "=== Loading HW MCFG config ==="
    $PDC_TOOL 0 "$HW_MBN" $QRTR_NODE || echo "HW config load failed (may already be loaded)"
else
    echo "WARNING: HW MCFG not found at $HW_MBN"
fi

# Brief pause for modem to process HW config
sleep 2

# Load SW config (type=1) — carrier network rules
# Use common/ROW/Commercial for global/unlocked devices
SW_MBN="$MCFG_BASE/mcfg_sw/generic/common/ROW/Commercial/mcfg_sw.mbn"
if [ -f "$SW_MBN" ]; then
    echo "=== Loading SW MCFG config ==="
    $PDC_TOOL 1 "$SW_MBN" $QRTR_NODE || echo "SW config load failed (may already be loaded)"
else
    echo "WARNING: SW MCFG not found at $SW_MBN"
fi

# Check operating mode after config loading
sleep 3
MODE=$(qmicli --silent -d qrtr://$QRTR_NODE --dms-get-operating-mode 2>&1 || true)
echo "Mode after PDC: $MODE"

echo "PDC config loading complete"
