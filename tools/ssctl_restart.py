#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""SSCTL (Subsystem Control) QMI client via QRTR.

Connects to SSCTL service 43 (instance 16) on node 2 and sends
subsystem events to signal AP readiness. This may be required for
the modem to transition from DeviceNotReady to online-capable.

Stock Android's sysmon-qmi driver makes this connection automatically.
Without it, the modem may not complete initialization.

Usage:
  ssctl_restart.py ready     - Send AFTER_POWERUP event (signal AP ready)
  ssctl_restart.py shutdown  - Send SHUTDOWN_REQ
  ssctl_restart.py listen    - Listen for indications
  ssctl_restart.py restart   - Send RESTART_REQ (SSR)
  ssctl_restart.py full      - Full sequence: BEFORE_POWERUP + AFTER_POWERUP
"""
import socket
import struct
import sys
import time

AF_QIPCRTR = 42

# SSCTL QMI message IDs (from kernel qmi_encdec.c / sysmon_qmi.c)
SSCTL_READY_IND        = 0x0020
SSCTL_SHUTDOWN_REQ     = 0x0021
SSCTL_SHUTDOWN_RESP    = 0x0021
SSCTL_SHUTDOWN_IND     = 0x0022
SSCTL_FAILURE_REASON   = 0x0023
SSCTL_SUBSYS_EVENT_REQ = 0x0024
SSCTL_SUBSYS_EVENT_RESP= 0x0024
SSCTL_RESTART_REQ      = 0x0025
SSCTL_RESTART_RESP     = 0x0025
SSCTL_RESTART_IND      = 0x0026

# Subsystem event types
SSCTL_EVT_BEFORE_POWERUP  = 0
SSCTL_EVT_AFTER_POWERUP   = 1
SSCTL_EVT_BEFORE_SHUTDOWN = 2
SSCTL_EVT_AFTER_SHUTDOWN  = 3

def make_qmi_request(msg_id, txn_id=1, tlvs=b''):
    """Build a QMI request message (type=0x00)."""
    msg_len = len(tlvs)
    hdr = struct.pack('<BHHH', 0x00, txn_id, msg_id, msg_len)
    return hdr + tlvs

def make_tlv(tlv_type, data):
    """Build a single TLV."""
    return struct.pack('<BH', tlv_type, len(data)) + data

def parse_response(data):
    """Parse QMI response, return (msg_type, txn_id, msg_id, tlvs_dict)."""
    if len(data) < 7:
        return None
    msg_type, txn_id, msg_id, msg_len = struct.unpack('<BHHH', data[:7])
    tlvs = {}
    offset = 7
    while offset + 3 <= len(data):
        t, l = struct.unpack('<BH', data[offset:offset+3])
        v = data[offset+3:offset+3+l]
        tlvs[t] = v
        offset += 3 + l
    return msg_type, txn_id, msg_id, tlvs

def recv_responses(sock, timeout=5.0, max_msgs=3):
    """Receive and parse QMI response/indications."""
    sock.settimeout(timeout)
    results = []
    try:
        while len(results) < max_msgs:
            data, addr = sock.recvfrom(65536)
            print(f"Recv from node={addr[0]} port={addr[1]} ({len(data)} bytes): {data.hex()}")
            parsed = parse_response(data)
            if parsed:
                msg_type, txn_id, msg_id, tlvs = parsed
                type_names = {0x00: "REQ", 0x02: "RESP", 0x04: "IND"}
                msg_names = {
                    0x0020: "READY_IND",
                    0x0021: "SHUTDOWN_REQ/RESP",
                    0x0022: "SHUTDOWN_IND",
                    0x0024: "SUBSYS_EVENT_RESP",
                    0x0025: "RESTART_RESP",
                    0x0026: "RESTART_IND",
                }
                print(f"  {type_names.get(msg_type, hex(msg_type))} "
                      f"msg_id=0x{msg_id:04x} ({msg_names.get(msg_id, 'unknown')}) "
                      f"txn={txn_id}")
                if 0x02 in tlvs:
                    result, error = struct.unpack('<HH', tlvs[0x02][:4])
                    print(f"  Result: {result}, Error: {error}")
                for t, v in tlvs.items():
                    if t != 0x02:
                        print(f"  TLV 0x{t:02x}: {v.hex()}")
                results.append(parsed)
                # Stop after response (not indication)
                if msg_type == 0x02:
                    break
    except socket.timeout:
        if not results:
            print("  No response (timeout)")
    return results

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    cmd = sys.argv[1]

    # SSCTL service 43, instance 16 at node 2, port 1
    node, port = 2, 1
    if len(sys.argv) > 2:
        node = int(sys.argv[2])
    if len(sys.argv) > 3:
        port = int(sys.argv[3])

    print(f"SSCTL target: node={node} port={port}")

    sock = socket.socket(AF_QIPCRTR, socket.SOCK_DGRAM)

    if cmd == 'ready' or cmd == 'after-powerup':
        print("\n=== Sending AFTER_POWERUP ===")
        tlvs = make_tlv(0x01, struct.pack('<B', SSCTL_EVT_AFTER_POWERUP))
        req = make_qmi_request(SSCTL_SUBSYS_EVENT_REQ, txn_id=1, tlvs=tlvs)
        print(f"  Raw: {req.hex()}")
        sock.sendto(req, (node, port))
        recv_responses(sock)

    elif cmd == 'full':
        print("\n=== Sending BEFORE_POWERUP ===")
        tlvs = make_tlv(0x01, struct.pack('<B', SSCTL_EVT_BEFORE_POWERUP))
        req = make_qmi_request(SSCTL_SUBSYS_EVENT_REQ, txn_id=1, tlvs=tlvs)
        print(f"  Raw: {req.hex()}")
        sock.sendto(req, (node, port))
        recv_responses(sock, timeout=3.0)

        time.sleep(0.5)

        print("\n=== Sending AFTER_POWERUP ===")
        tlvs = make_tlv(0x01, struct.pack('<B', SSCTL_EVT_AFTER_POWERUP))
        req = make_qmi_request(SSCTL_SUBSYS_EVENT_REQ, txn_id=2, tlvs=tlvs)
        print(f"  Raw: {req.hex()}")
        sock.sendto(req, (node, port))
        recv_responses(sock, timeout=3.0)

    elif cmd == 'shutdown':
        print("\n=== Sending SHUTDOWN_REQ ===")
        req = make_qmi_request(SSCTL_SHUTDOWN_REQ, txn_id=1)
        print(f"  Raw: {req.hex()}")
        sock.sendto(req, (node, port))
        recv_responses(sock, timeout=10.0, max_msgs=5)

    elif cmd == 'restart':
        print("\n=== Sending RESTART_REQ (SSR) ===")
        req = make_qmi_request(SSCTL_RESTART_REQ, txn_id=1)
        print(f"  Raw: {req.hex()}")
        sock.sendto(req, (node, port))
        recv_responses(sock, timeout=10.0, max_msgs=5)

    elif cmd == 'listen':
        print(f"Listening for SSCTL indications (30s timeout)...")
        sock.settimeout(30)
        try:
            while True:
                data, addr = sock.recvfrom(65536)
                print(f"Recv from node={addr[0]} port={addr[1]} ({len(data)} bytes): {data.hex()}")
                parsed = parse_response(data)
                if parsed:
                    msg_type, txn_id, msg_id, tlvs = parsed
                    print(f"  type=0x{msg_type:02x} msg_id=0x{msg_id:04x} txn={txn_id}")
                    for t, v in tlvs.items():
                        print(f"  TLV 0x{t:02x}: {v.hex()}")
        except socket.timeout:
            print("Listen timeout")

    elif cmd == 'failure':
        print("\n=== Sending GET_FAILURE_REASON ===")
        req = make_qmi_request(SSCTL_FAILURE_REASON, txn_id=1)
        sock.sendto(req, (node, port))
        recv_responses(sock)

    else:
        print(f"Unknown command: {cmd}")
        print(__doc__)
        sys.exit(1)

    sock.close()

if __name__ == '__main__':
    main()
