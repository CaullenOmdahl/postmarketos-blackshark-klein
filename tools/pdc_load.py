#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""PDC MCFG loader via QRTR AF sockets (Python, no qmicli dependency)."""

import socket
import struct
import sys
import hashlib
import time
import os

AF_QIPCRTR = 42
QRTR_PORT_CTRL = 0xFFFFFFFE

# QMI PDC message IDs
PDC_REGISTER = 0x0020
PDC_LIST_CONFIGS = 0x0024
PDC_LOAD_CONFIG = 0x0026
PDC_SET_SELECTED = 0x0023
PDC_ACTIVATE_CONFIG = 0x0027
PDC_REFRESH = 0x002E

CHUNK_SIZE = 900

def make_sockaddr(node, port):
    # struct sockaddr_qrtr: family(u16) + node(u32) + port(u32)
    return struct.pack('HII', AF_QIPCRTR, node, port)

def qrtr_socket():
    s = socket.socket(AF_QIPCRTR, socket.SOCK_DGRAM, 0)
    return s

def qrtr_lookup(s, service_id, target_node, timeout=5):
    """Look up a QRTR service on a specific node."""
    # Send NEW_LOOKUP
    # struct qrtr_ctrl_pkt: cmd(u32) + server.service(u32) + server.instance(u32) + server.node(u32) + server.port(u32)
    pkt = struct.pack('<IIIII', 2, service_id, 0, 0, 0)  # cmd=2 = NEW_LOOKUP
    addr = make_sockaddr(0, QRTR_PORT_CTRL)  # local node, ctrl port

    # Need to get our local node first
    local_addr = s.getsockname()
    # getsockname returns (node, port) for AF_QIPCRTR
    print(f"Local QRTR addr: node={local_addr[0]} port={local_addr[1]}")

    ctrl_addr = (local_addr[0], QRTR_PORT_CTRL)
    s.sendto(pkt, ctrl_addr)

    s.settimeout(timeout)
    while True:
        try:
            data, addr = s.recvfrom(256)
            if len(data) < 20:
                continue
            cmd, svc, inst, node, port = struct.unpack('<IIIII', data[:20])
            if cmd == 4 and svc == service_id and node == target_node:  # NEW_SERVER
                print(f"Found service {service_id} at node={node} port={port}")
                return port
            if cmd == 5:  # DEL_SERVER / end of list
                break
        except socket.timeout:
            break
    return None

def qmi_request(msg_id, tlvs, txn_id=1):
    """Build a QMI request message."""
    payload = b''
    for tlv_type, tlv_data in tlvs:
        payload += struct.pack('<BH', tlv_type, len(tlv_data)) + tlv_data
    header = struct.pack('<BHHh', 0x00, txn_id, msg_id, len(payload))
    return header + payload

def qmi_parse_response(data):
    """Parse QMI response, return (msg_id, result, error, tlvs_dict)."""
    if len(data) < 7:
        return None, -1, -1, {}
    msg_type, txn_id, msg_id, msg_len = struct.unpack('<BHHh', data[:7])

    tlvs = {}
    pos = 7
    result = 0
    error = 0
    while pos + 3 <= len(data):
        tlv_type, tlv_len = struct.unpack('<BH', data[pos:pos+3])
        tlv_data = data[pos+3:pos+3+tlv_len]
        tlvs[tlv_type] = tlv_data
        if tlv_type == 0x02 and tlv_len >= 4:
            result, error = struct.unpack('<HH', tlv_data[:4])
        pos += 3 + tlv_len

    return msg_id, result, error, tlvs

def send_recv(s, node, port, msg, timeout=5, expect_indication=False):
    """Send QMI message and receive response(s)."""
    s.sendto(msg, (node, port))
    s.settimeout(timeout)

    responses = []
    indications = []

    for _ in range(10):
        try:
            data, addr = s.recvfrom(4096)
            if len(data) < 7:
                continue
            msg_type = data[0]
            if msg_type == 0x02:  # response
                responses.append(data)
                if not expect_indication:
                    break
            elif msg_type == 0x04:  # indication
                indications.append(data)
                if responses:
                    break
        except socket.timeout:
            break

    return responses, indications

def pdc_list(s, node, port, config_type):
    """List PDC configs."""
    tlvs = [
        (0x01, struct.pack('<I', config_type)),  # config type (TLV 0x01, not 0x11!)
        (0x10, struct.pack('<I', 400)),  # token
    ]
    msg = qmi_request(PDC_LIST_CONFIGS, tlvs, txn_id=50)
    responses, indications = send_recv(s, node, port, msg, timeout=3, expect_indication=True)

    if not responses:
        print("  LIST_CONFIGS: no response")
        return 0

    mid, result, error, rtlvs = qmi_parse_response(responses[0])
    if result != 0:
        print(f"  LIST_CONFIGS error: result={result} error={error}")
        return -1

    # Parse indication for config list
    if indications:
        mid, _, _, itlvs = qmi_parse_response(indications[0])
        if 0x11 in itlvs:
            count = itlvs[0x11][0]
            print(f"  Configs found: {count}")
            if count > 0 and len(itlvs[0x11]) > 5:
                # Parse first config ID
                data = itlvs[0x11]
                # config_type(4) + id_len(1) + id(id_len)
                id_len = data[5]
                config_id = data[6:6+id_len]
                print(f"  Config ID: {config_id.hex()}")
            return count
        return 0
    else:
        print("  LIST_CONFIGS: no indication (configs likely 0)")
        return 0

def pdc_load(s, node, port, config_type, config_id, file_data):
    """Load MCFG config via PDC."""
    file_size = len(file_data)
    offset = 0
    frame = 0
    txn = 10
    token = 1

    while offset < file_size:
        chunk_size = min(CHUNK_SIZE, file_size - offset)
        chunk = file_data[offset:offset+chunk_size]

        # TLV 0x01: config chunk
        # type(u32) + id_len(u8) + id(20) + total_size(u32) + chunk_len(u16) + chunk
        config_data = struct.pack('<I', config_type)
        config_data += struct.pack('B', len(config_id)) + config_id
        config_data += struct.pack('<I', file_size)
        config_data += struct.pack('<H', chunk_size) + chunk

        tlvs = [
            (0x01, config_data),
            (0x10, struct.pack('<I', token)),  # token
        ]
        msg = qmi_request(PDC_LOAD_CONFIG, tlvs, txn_id=txn)

        is_last = (offset + chunk_size >= file_size)

        if frame == 0 or is_last:
            print(f"  Frame {frame}: offset={offset} chunk={chunk_size} msg_len={len(msg)}")
        elif frame % 20 == 0:
            print(f"  Frame {frame}: {offset}/{file_size}")

        s.sendto(msg, (node, port))
        s.settimeout(5)

        # Wait for response
        got_resp = False
        got_ind = False
        for _ in range(5):
            try:
                data, addr = s.recvfrom(4096)
                if len(data) < 7:
                    continue
                msg_type = data[0]
                if msg_type == 0x02:
                    mid, result, error, rtlvs = qmi_parse_response(data)
                    if result != 0:
                        print(f"  LOAD frame {frame} error: result={result} error={error}")
                        return -1
                    got_resp = True
                elif msg_type == 0x04:
                    mid, _, _, itlvs = qmi_parse_response(data)
                    if 0x01 in itlvs and len(itlvs[0x01]) >= 2:
                        ierr = struct.unpack('<H', itlvs[0x01][:2])[0]
                        if ierr != 0:
                            print(f"  LOAD indication error {ierr} at frame {frame}")
                            return -1
                    got_ind = True

                if got_resp and (got_ind or is_last):
                    break
            except socket.timeout:
                break

        if not got_resp:
            print(f"  No response to frame {frame}")
            return -1

        offset += chunk_size
        frame += 1
        txn += 1
        token += 1
        time.sleep(0.05)  # 50ms between frames

    print(f"  Upload complete ({frame} frames)")
    return 0

def pdc_set_selected(s, node, port, config_type, config_id):
    """Set selected PDC config."""
    # TLV 0x01: type + id
    sel_data = struct.pack('<I', config_type)
    sel_data += struct.pack('B', len(config_id)) + config_id

    tlvs = [
        (0x01, sel_data),
        (0x10, struct.pack('<I', 500)),  # token
        (0x11, struct.pack('<I', 0)),    # subscription_id
        (0x12, struct.pack('<I', 1)),    # slot_id
    ]
    msg = qmi_request(PDC_SET_SELECTED, tlvs, txn_id=100)

    # Drain stale messages
    s.settimeout(0.2)
    while True:
        try:
            s.recvfrom(4096)
        except socket.timeout:
            break

    responses, indications = send_recv(s, node, port, msg, timeout=5, expect_indication=True)

    if not responses:
        print("  SET_SELECTED: no response")
        return -1

    mid, result, error, rtlvs = qmi_parse_response(responses[0])
    if result != 0:
        print(f"  SET_SELECTED error: result={result} error={error}")
        return -1

    print("  Config selected OK")
    return 0

def pdc_activate(s, node, port, config_type):
    """Activate PDC config."""
    tlvs = [
        (0x01, struct.pack('<I', config_type)),
        (0x10, struct.pack('<I', 600)),  # token
    ]
    msg = qmi_request(PDC_ACTIVATE_CONFIG, tlvs, txn_id=200)

    # Drain stale
    s.settimeout(0.2)
    while True:
        try:
            s.recvfrom(4096)
        except socket.timeout:
            break

    responses, indications = send_recv(s, node, port, msg, timeout=10, expect_indication=True)

    if responses:
        mid, result, error, rtlvs = qmi_parse_response(responses[0])
        if result != 0:
            print(f"  ACTIVATE error: result={result} error={error}")
            return -1
        print("  ACTIVATE sync OK")

    if indications:
        mid, _, _, itlvs = qmi_parse_response(indications[0])
        if 0x01 in itlvs and len(itlvs[0x01]) >= 2:
            ierr = struct.unpack('<H', itlvs[0x01][:2])[0]
            if ierr != 0:
                print(f"  ACTIVATE indication error: {ierr}")
                return -1
        print("  ACTIVATE indication OK")

    if not responses and not indications:
        print("  ACTIVATE: no response (modem may have restarted)")
        return 1  # partial success — modem restarted

    return 0

def pdc_refresh(s, node, port):
    """Send PDC REFRESH to trigger re-scan of embedded configs."""
    tlvs = [
        (0x10, struct.pack('<I', 700)),  # token
    ]
    msg = qmi_request(PDC_REFRESH, tlvs, txn_id=300)
    responses, indications = send_recv(s, node, port, msg, timeout=5, expect_indication=True)

    if responses:
        mid, result, error, rtlvs = qmi_parse_response(responses[0])
        print(f"  REFRESH: result={result} error={error}")
        return 0 if result == 0 else -1
    print("  REFRESH: no response")
    return -1

def main():
    if len(sys.argv) < 2:
        print("Usage: pdc_load.py <command> [args...]")
        print("  list [type]        - List PDC configs (0=hw, 1=sw)")
        print("  load <type> <file> - Load MCFG config")
        print("  activate <type>    - Activate config")
        print("  refresh            - Trigger config refresh")
        print("  full <hw.mbn> <sw.mbn> - Load+select+activate both")
        sys.exit(1)

    target_node = 3

    # Create QRTR socket
    s = qrtr_socket()

    # Find PDC service
    port = qrtr_lookup(s, 36, target_node, timeout=3)
    if port is None:
        # PDC is at well-known port 17 on modem node 3
        # (confirmed via qmicli --verbose service lookup)
        port = 17
        print(f"QRTR lookup failed (no qrtr-ns), using known PDC port {port}")


    cmd = sys.argv[1]

    if cmd == 'list':
        config_type = int(sys.argv[2]) if len(sys.argv) > 2 else 0
        print(f"\n=== Listing {'HW' if config_type == 0 else 'SW'} configs ===")
        pdc_list(s, target_node, port, config_type)

    elif cmd == 'refresh':
        print("\n=== PDC REFRESH ===")
        pdc_refresh(s, target_node, port)
        time.sleep(2)
        print("\n=== HW configs after refresh ===")
        pdc_list(s, target_node, port, 0)
        print("\n=== SW configs after refresh ===")
        pdc_list(s, target_node, port, 1)

    elif cmd == 'load':
        config_type = int(sys.argv[2])
        mcfg_path = sys.argv[3]

        with open(mcfg_path, 'rb') as f:
            file_data = f.read()

        config_id = hashlib.sha1(file_data).digest()
        print(f"File: {mcfg_path} ({len(file_data)} bytes)")
        print(f"Type: {'HW' if config_type == 0 else 'SW'}")
        print(f"SHA1: {config_id.hex()}")

        print(f"\n=== Loading config ===")
        ret = pdc_load(s, target_node, port, config_type, config_id, file_data)
        if ret == 0:
            print("\n=== SET_SELECTED ===")
            pdc_set_selected(s, target_node, port, config_type, config_id)

    elif cmd == 'activate':
        config_type = int(sys.argv[2])
        print(f"\n=== ACTIVATE {'HW' if config_type == 0 else 'SW'} ===")
        pdc_activate(s, target_node, port, config_type)

    elif cmd == 'full':
        hw_path = sys.argv[2]
        sw_path = sys.argv[3]

        for label, ctype, path in [('SW', 1, sw_path), ('HW', 0, hw_path)]:
            with open(path, 'rb') as f:
                file_data = f.read()
            config_id = hashlib.sha1(file_data).digest()
            print(f"\n{'='*40}")
            print(f"Loading {label}: {path} ({len(file_data)} bytes)")
            print(f"SHA1: {config_id.hex()}")

            # Check if already loaded
            existing = pdc_list(s, target_node, port, ctype)
            if existing and existing > 0:
                print(f"  {label} config already loaded, skipping upload")
            else:
                ret = pdc_load(s, target_node, port, ctype, config_id, file_data)
                if ret != 0:
                    print(f"  {label} LOAD FAILED")
                    continue

            print(f"\n=== SET_SELECTED {label} ===")
            pdc_set_selected(s, target_node, port, ctype, config_id)

            print(f"\n=== ACTIVATE {label} ===")
            ret = pdc_activate(s, target_node, port, ctype)
            if ret != 0 and label == 'HW':
                print("  HW ACTIVATE may have triggered modem restart")
                print("  Waiting 30s for modem to come back...")
                time.sleep(30)

    s.close()

if __name__ == '__main__':
    main()
