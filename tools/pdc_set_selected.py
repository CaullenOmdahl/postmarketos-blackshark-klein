#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""
Send PDC SET_SELECTED_CONFIG via QRTR to mark a config as 'selected'
without activating it (no modem restart).

Usage: python3 pdc_set_selected.py <config_type> <config_id_hex> [node]
  config_type: 0=platform(hardware), 1=software
  config_id_hex: hex config ID from qmicli --pdc-list-configs (colon-separated)
  node: QRTR node (default 3)

Example:
  python3 pdc_set_selected.py 0 ED:02:D1:E7:E7:24:65:CB:31:91:B3:83:46:75:8B:50:A4:BD:1D:9B
"""
import socket
import struct
import sys
import time

AF_QIPCRTR = 42
PDC_SET_SELECTED = 0x0023
PDC_REGISTER = 0x0020
PDC_LIST_CONFIGS = 0x0024
PDC_ACTIVATE_CONFIG = 0x0027
PDC_DEACTIVATE_CONFIG = 0x0028
PDC_GET_SELECTED = 0x0025
PDC_GET_CONFIG_INFO = 0x0029

def make_qmi(msg_id, txn_id, tlvs):
    """Build a QMI request (type=0x00)."""
    body = b''
    for tlv_type, tlv_data in tlvs:
        body += struct.pack('<BH', tlv_type, len(tlv_data)) + tlv_data
    hdr = struct.pack('<BHHH', 0x00, txn_id, msg_id, len(body))
    return hdr + body

def parse_qmi(data):
    """Parse QMI header and TLVs."""
    if len(data) < 7:
        return None, {}
    msg_type, txn_id, msg_id, msg_len = struct.unpack_from('<BHHH', data, 0)
    tlvs = {}
    pos = 7
    while pos + 3 <= len(data):
        t, l = struct.unpack_from('<BH', data, pos)
        pos += 3
        if pos + l > len(data):
            break
        tlvs[t] = data[pos:pos+l]
        pos += l
    return {'type': msg_type, 'txn': txn_id, 'msg_id': msg_id}, tlvs

def qrtr_send(sock, node, port, data):
    addr = struct.pack('HiII', AF_QIPCRTR, node, port, 0)
    sock.sendto(data, (node, port))

def check_result(tlvs):
    if 0x02 in tlvs and len(tlvs[0x02]) >= 4:
        result, error = struct.unpack_from('<HH', tlvs[0x02], 0)
        return result == 0, error
    return False, -1

def recv_msg(sock, timeout=5):
    sock.settimeout(timeout)
    try:
        data, addr = sock.recvfrom(4096)
        return data
    except socket.timeout:
        return None

def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)

    config_type = int(sys.argv[1])
    config_id = bytes.fromhex(sys.argv[2].replace(':', ''))
    node = int(sys.argv[3]) if len(sys.argv) > 3 else 3

    # We need to find the PDC port. Use qrtr-lookup or hardcode.
    # Try to find via QRTR service lookup
    sock = socket.socket(AF_QIPCRTR, socket.SOCK_DGRAM, 0)

    # Use qrtr-ns lookup: send NEW_LOOKUP for service 36 (PDC)
    # QRTR_TYPE_NEW_LOOKUP = 4, service=36
    lookup = struct.pack('<IIII', 4, 36, 0, 0)  # cmd, service, instance, unused
    ctrl_addr = (1, 0)  # node 1, port 0 (QRTR control)

    # Actually, let's just try port 17 first (observed default for PDC)
    pdc_port = None

    # Try service lookup
    try:
        sock.sendto(lookup, ctrl_addr)
        sock.settimeout(2)
        while True:
            data, addr = sock.recvfrom(256)
            if len(data) >= 16:
                cmd, svc, inst, snode = struct.unpack_from('<IIII', data, 0)
                # NEW_SERVER = 2
                if cmd == 2 and svc == 36 and snode == node:
                    # port is in the address
                    pdc_port = addr[1]  # This might not be right
                    # Actually for QRTR, port comes from inst or next field
                    if len(data) >= 20:
                        pdc_port_raw = struct.unpack_from('<I', data, 16)[0]
                        if pdc_port_raw > 0:
                            pdc_port = pdc_port_raw
                    print(f"Found PDC service on node {snode} port {pdc_port}")
                    break
    except (socket.timeout, OSError):
        pass

    if pdc_port is None:
        pdc_port = 17
        print(f"PDC lookup failed, using default port {pdc_port}")

    print(f"Target: node={node} port={pdc_port}")
    print(f"Config type: {'platform/HW' if config_type == 0 else 'software'}")
    print(f"Config ID: {config_id.hex(':')}")

    # Step 1: Register for indications
    tlvs = [(0x10, struct.pack('<B', 1))]
    pkt = make_qmi(PDC_REGISTER, 1, tlvs)
    sock.sendto(pkt, (node, pdc_port))
    resp = recv_msg(sock, 3)
    if resp:
        hdr, tlvs = parse_qmi(resp)
        if hdr and hdr['msg_id'] == PDC_REGISTER:
            ok, err = check_result(tlvs)
            print(f"REGISTER: {'OK' if ok else f'FAIL err={err}'}")

    # Drain any stale messages
    while recv_msg(sock, 0.2):
        pass

    # Step 2: List configs (to verify what exists)
    print(f"\n=== Listing {('platform' if config_type == 0 else 'software')} configs ===")
    tlvs_list = [
        (0x11, struct.pack('<I', config_type)),
        (0x10, struct.pack('<I', 400)),
    ]
    pkt = make_qmi(PDC_LIST_CONFIGS, 50, tlvs_list)
    sock.sendto(pkt, (node, pdc_port))

    # Read responses (sync + indication)
    configs_found = 0
    for _ in range(5):
        resp = recv_msg(sock, 3)
        if not resp:
            break
        hdr, tlvs = parse_qmi(resp)
        if not hdr:
            continue
        if hdr['msg_id'] == PDC_LIST_CONFIGS:
            if hdr['type'] == 0x02:  # sync response
                ok, err = check_result(tlvs)
                print(f"LIST sync: {'OK' if ok else f'FAIL err={err}'}")
            elif hdr['type'] == 0x04:  # indication
                if 0x11 in tlvs:
                    count = tlvs[0x11][0]
                    configs_found = count
                    print(f"LIST indication: {count} configs")
                    # Parse config entries
                    data = tlvs[0x11]
                    pos = 1  # skip count byte
                    for i in range(count):
                        if pos + 4 >= len(data):
                            break
                        ctype = struct.unpack_from('<I', data, pos)[0]
                        pos += 4
                        id_len = data[pos]
                        pos += 1
                        cid = data[pos:pos+id_len]
                        pos += id_len
                        print(f"  Config {i+1}: type={ctype} id={cid.hex(':')}")
                        if cid == config_id:
                            print(f"    ^^^ MATCHES our target config ID")
        elif hdr['msg_id'] == PDC_REGISTER:
            print(f"(late REGISTER response, skipping)")
            continue

    # Step 3: GET_SELECTED_CONFIG to see current state
    print(f"\n=== Getting selected config ===")
    tlvs_get = [
        (0x01, struct.pack('<I', config_type)),
        (0x10, struct.pack('<I', 450)),
        (0x11, struct.pack('<I', 0)),  # subscription_id
    ]
    pkt = make_qmi(PDC_GET_SELECTED, 60, tlvs_get)
    sock.sendto(pkt, (node, pdc_port))

    for _ in range(5):
        resp = recv_msg(sock, 3)
        if not resp:
            break
        hdr, tlvs = parse_qmi(resp)
        if not hdr:
            continue
        if hdr['msg_id'] == PDC_GET_SELECTED:
            if hdr['type'] == 0x02:
                ok, err = check_result(tlvs)
                print(f"GET_SELECTED sync: {'OK' if ok else f'FAIL err={err}'}")
            elif hdr['type'] == 0x04:
                if 0x11 in tlvs:
                    sel_id = tlvs[0x11]
                    print(f"Currently selected: {sel_id.hex(':')}")
                    if sel_id == config_id:
                        print("  Already selected!")
                else:
                    print("No config currently selected")
                if 0x12 in tlvs:
                    pending = struct.unpack_from('<H', tlvs[0x12], 0)[0]
                    print(f"Pending: {pending}")
                break

    # Step 4: SET_SELECTED_CONFIG
    print(f"\n=== Setting selected config (NO activate) ===")
    tlvs_set = [
        (0x01, struct.pack('<I', config_type) + struct.pack('<B', len(config_id)) + config_id),
        (0x10, struct.pack('<I', 500)),
        (0x11, struct.pack('<I', 0)),  # subscription_id
        (0x12, struct.pack('<I', 1)),  # slot_id
    ]
    pkt = make_qmi(PDC_SET_SELECTED, 100, tlvs_set)
    sock.sendto(pkt, (node, pdc_port))

    set_ok = False
    for _ in range(5):
        resp = recv_msg(sock, 5)
        if not resp:
            break
        hdr, tlvs = parse_qmi(resp)
        if not hdr:
            continue
        if hdr['msg_id'] == PDC_SET_SELECTED:
            if hdr['type'] == 0x02:
                ok, err = check_result(tlvs)
                print(f"SET_SELECTED sync: {'OK' if ok else f'FAIL err={err}'}")
                if ok:
                    set_ok = True
            elif hdr['type'] == 0x04:
                if 0x01 in tlvs:
                    ind_err = struct.unpack_from('<H', tlvs[0x01], 0)[0]
                    print(f"SET_SELECTED indication: err={ind_err}")
                    if ind_err == 0:
                        set_ok = True
                else:
                    print(f"SET_SELECTED indication (no error TLV)")
                    set_ok = True

    if set_ok:
        print("\nSUCCESS: HW config marked as selected (not activated)")
        print("Reboot the device — modem should auto-activate on cold boot")
    else:
        print("\nFAILED: Could not set selected config")
        sys.exit(1)

    # Step 5: Verify with GET_SELECTED
    print(f"\n=== Verifying selection ===")
    while recv_msg(sock, 0.2):
        pass  # drain

    tlvs_get = [
        (0x01, struct.pack('<I', config_type)),
        (0x10, struct.pack('<I', 460)),
        (0x11, struct.pack('<I', 0)),
    ]
    pkt = make_qmi(PDC_GET_SELECTED, 70, tlvs_get)
    sock.sendto(pkt, (node, pdc_port))

    for _ in range(5):
        resp = recv_msg(sock, 3)
        if not resp:
            break
        hdr, tlvs = parse_qmi(resp)
        if not hdr:
            continue
        if hdr['msg_id'] == PDC_GET_SELECTED:
            if hdr['type'] == 0x04:
                if 0x11 in tlvs:
                    sel_id = tlvs[0x11]
                    print(f"Now selected: {sel_id.hex(':')}")
                    if sel_id == config_id:
                        print("CONFIRMED: target config is selected")
                else:
                    print("No config selected after SET_SELECTED")
                break

    sock.close()

if __name__ == '__main__':
    main()
