#!/bin/sh
# SDX55M external modem UIM provisioning
# The stock msm-modem-uim-selection tries qrtr://0 which is the local node.
# Our external modem is at QRTR node 3.
set -eu

QRTR_NODE="${QRTR_NODE:-3}"
QMICLI="qmicli --silent -d qrtr://${QRTR_NODE}"
SIM_WAIT_TIME="${SIM_WAIT_TIME:-8}"

# Wait for modem QRTR services
count=0
while ! $QMICLI --uim-noop > /dev/null 2>&1; do
	count=$((count + 1))
	if [ "$count" -ge 60 ]; then
		echo "Modem not available on qrtr://${QRTR_NODE} after 60s"
		exit 1
	fi
	sleep 1
done
echo "Modem found on qrtr://${QRTR_NODE} after ${count}s"

QMI_CARDS=$($QMICLI --uim-get-card-status)

# Wait for SIM card
count=0
while ! printf "%s" "$QMI_CARDS" | grep -Fq "Card state: 'present'"; do
	if [ "$count" -ge "$SIM_WAIT_TIME" ]; then
		echo "No SIM detected after ${SIM_WAIT_TIME}s"
		exit 0
	fi
	sleep 1
	count=$((count + 1))
	QMI_CARDS=$($QMICLI --uim-get-card-status)
done
echo "SIM card present"

# Extract AID from USIM application
# qmicli outputs AID on the line AFTER "Application ID:", e.g.:
#   Application ID:
#     A0:00:00:00:87:10:02:F2:30:FF:01:89:07:02:00:00
AID=$(echo "$QMI_CARDS" | grep -A1 "Application ID" | tail -1 | tr -d ' \t\n:')

if [ -z "$AID" ]; then
	echo "No USIM application found"
	exit 0
fi
echo "USIM AID: ${AID}"

# Check if provisioning session already exists
if printf "%s" "$QMI_CARDS" | grep -Fq "Primary GW:   session doesn't exist"; then
	echo "Activating primary GW provisioning session"
	$QMICLI --uim-change-provisioning-session="activate=yes,session-type=primary-gw-provisioning,slot=1,aid=${AID}"
	echo "Provisioning session activated"
	sleep 2

	# Re-check card status
	QMI_CARDS=$($QMICLI --uim-get-card-status)
fi

# Verify application is ready
if printf "%s" "$QMI_CARDS" | grep -Fq "Application state: 'ready'"; then
	echo "SIM application ready"
else
	echo "SIM application not ready, current status:"
	printf "%s" "$QMI_CARDS" | grep -E "state|Primary"
fi
