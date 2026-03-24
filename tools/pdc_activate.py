#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""Send PDC ACTIVATE_CONFIG via QRTR to activate a loaded MCFG config."""
import socket
import struct
import sys
import time

AF_QIPCRTR = 42
PDC_SERVICE = 36

# PDC message IDs
PDC_ACTIVATE_CONFIG = 0x0027

def make_qmi_request(msg_id, txn_id=1, tlvs=b''):
    """Build a QMI request message."""
    msg_len = len(tlvs)
    hdr = struct.pack('<BHHH', 0x00, txn_id, msg_id, msg_len)
    return hdr + tlvs

def make_tlv(tlv_type, data):
    """Build a single TLV."""
    return struct.pack('<BH', tlv_type, len(data)) + data

def main():
    if len(sys.argv) < 2:
        print("Usage: pdc_activate.py <hw|sw>")
        print("  hw = activate hardware config (type 0) — triggers modem restart!")
        print("  sw = activate software config (type 1) — hot-swap, no restart")
        sys.exit(1)

    if sys.argv[1] == 'hw':
        config_type = 0
    elif sys.argv[1] == 'sw':
        config_type = 1
    else:
        config_type = int(sys.argv[1])

    print(f"PDC ACTIVATE config_type={config_type} ({'HW' if config_type == 0 else 'SW'})")

    sock = socket.socket(AF_QIPCRTR, socket.SOCK_DGRAM)

    # Find PDC service (service 36) on node 3
    node, port = 3, 17  # default from qrtr-lookup
    if len(sys.argv) > 2:
        port = int(sys.argv[2])

    print(f"Target: node={node} port={port}")

    # Build ACTIVATE request
    # TLV 0x01: config_type (4 bytes LE)
    tlvs = make_tlv(0x01, struct.pack('<I', config_type))

    req = make_qmi_request(PDC_ACTIVATE_CONFIG, txn_id=1, tlvs=tlvs)
    print(f"Sending ACTIVATE ({len(req)} bytes): {req.hex()}")

    sock.sendto(req, (node, port))

    # Wait for response + indication
    sock.settimeout(15)
    got_resp = False
    got_ind = False

    try:
        while True:
            data, addr = sock.recvfrom(65536)
            print(f"Recv from node={addr[0]} port={addr[1]} ({len(data)} bytes): {data.hex()}")

            if len(data) < 7:
                continue

            msg_type, txn_id, msg_id, msg_len = struct.unpack('<BHHH', data[:7])
            print(f"  type={msg_type} txn={txn_id} msg_id=0x{msg_id:04x} len={msg_len}")

            if msg_id == PDC_ACTIVATE_CONFIG:
                # Parse TLVs
                tlv_data = data[7:]
                offset = 0
                while offset + 3 <= len(tlv_data):
                    t, l = struct.unpack('<BH', tlv_data[offset:offset+3])
                    v = tlv_data[offset+3:offset+3+l]
                    print(f"  TLV 0x{t:02x} len={l}: {v.hex()}")
                    if t == 0x02 and l >= 4:
                        result, error = struct.unpack('<HH', v[:4])
                        print(f"    Result: {result}, Error: {error}")
                    if t == 0x01 and l >= 2:
                        ierr = struct.unpack('<H', v[:2])[0]
                        print(f"    Indication error: {ierr}")
                    offset += 3 + l

                if msg_type == 0x02:
                    got_resp = True
                    print("  >>> RESPONSE received")
                elif msg_type == 0x04:
                    got_ind = True
                    print("  >>> INDICATION received")

                if got_resp and got_ind:
                    break
            else:
                print(f"  (skipping msg_id 0x{msg_id:04x})")

    except socket.timeout:
        if got_resp:
            print("Timeout waiting for indication (response was OK)")
        else:
            print("Timeout — no response received")

    sock.close()

    if got_resp:
        print("\nACTIVATE command accepted by modem")
        if config_type == 0:
            print("HW config — modem may restart. Watch dmesg.")
        else:
            print("SW config — should be active immediately.")
    else:
        print("\nACTIVATE failed — no response from modem")

if __name__ == '__main__':
    main()
