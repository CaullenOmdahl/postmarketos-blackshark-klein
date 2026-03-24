#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""
PDC MCFG loader via raw QRTR sockets. Python equivalent of pdc-load-mcfg.c.
Loads MCFG config into modem via QMI PDC over QRTR.

Usage:
  pdc_mcfg.py load <hw|sw> <mcfg_file> [--activate] [--node N]
  pdc_mcfg.py list [hw|sw|both] [--node N]
  pdc_mcfg.py status [--node N]
"""

import hashlib
import os
import socket
import struct
import sys
import time

AF_QIPCRTR = 42
QRTR_PORT_CTRL = 0xFFFFFFFE  # -2 as unsigned

PDC_SERVICE_ID = 36
PDC_REGISTER = 0x0020
PDC_SET_SELECTED = 0x0023
PDC_LIST_CONFIGS = 0x0024
PDC_GET_SELECTED = 0x0025
PDC_LOAD_CONFIG = 0x0026
PDC_ACTIVATE_CONFIG = 0x0027
PDC_GET_CONFIG_INFO = 0x0028
PDC_DEACTIVATE_CONFIG = 0x002A

CHUNK_SIZE = 900


def make_qrtr_socket():
    """Create and bind a QRTR socket."""
    s = socket.socket(AF_QIPCRTR, socket.SOCK_DGRAM, 0)
    return s


def qrtr_send(s, node, port, data):
    """Send data to a QRTR node:port."""
    addr = struct.pack("HIi", AF_QIPCRTR, node, port)
    s.sendto(data, (node, port))


def qrtr_recv(s, timeout=5):
    """Receive data from QRTR with timeout."""
    s.settimeout(timeout)
    try:
        data, addr = s.recvfrom(4096)
        return data
    except socket.timeout:
        return None


def build_qmi_msg(txn_id, msg_id, tlvs):
    """Build a QMI request message with TLVs.
    tlvs: list of (type, data_bytes)
    """
    payload = b""
    for tlv_type, tlv_data in tlvs:
        payload += struct.pack("<BH", tlv_type, len(tlv_data)) + tlv_data
    hdr = struct.pack("<BHHH", 0x00, txn_id, msg_id, len(payload))
    return hdr + payload


def parse_qmi_header(data):
    """Parse QMI header, returns (type, txn_id, msg_id, msg_len)."""
    if len(data) < 7:
        return None
    return struct.unpack_from("<BHHH", data, 0)


def parse_qmi_tlvs(data):
    """Parse TLVs from QMI message body (after header)."""
    tlvs = {}
    pos = 7  # skip header
    while pos + 3 <= len(data):
        tlv_type, tlv_len = struct.unpack_from("<BH", data, pos)
        pos += 3
        if pos + tlv_len > len(data):
            break
        tlvs[tlv_type] = data[pos:pos + tlv_len]
        pos += tlv_len
    return tlvs


def check_qmi_result(data):
    """Check QMI result TLV (0x02). Returns (result, error) or None."""
    tlvs = parse_qmi_tlvs(data)
    if 0x02 in tlvs and len(tlvs[0x02]) >= 4:
        result, error = struct.unpack_from("<HH", tlvs[0x02])
        return result, error
    return None


def find_pdc_service(target_node, timeout=5):
    """Find PDC service on target node. Returns (socket, port)."""
    s = make_qrtr_socket()

    # Send lookup for PDC service
    # qrtr_ctrl_pkt: cmd(4) + service(4) + instance(4) + node(4) + port(4) = 20 bytes
    pkt = struct.pack("<IIIII", 2, PDC_SERVICE_ID, 0, 0, 0)  # QRTR_TYPE_NEW_LOOKUP=2
    try:
        s.sendto(pkt, (0, QRTR_PORT_CTRL))
    except OSError:
        s.sendto(pkt, (1, QRTR_PORT_CTRL))

    s.settimeout(timeout)
    start = time.time()

    while time.time() - start < timeout:
        try:
            data, addr = s.recvfrom(256)
        except socket.timeout:
            break

        if len(data) < 20:
            continue

        cmd = struct.unpack_from("<I", data, 0)[0]
        if cmd == 4:  # QRTR_TYPE_NEW_SERVER
            svc, inst, node, port = struct.unpack_from("<IIII", data, 4)
            if svc == PDC_SERVICE_ID and node == target_node:
                print(f"PDC service at node {node} port {port}")
                return s, port
        elif cmd == 6:  # QRTR_TYPE_DEL_SERVER (end of list)
            break

    # Fallback to known port 17
    print(f"PDC lookup failed, using default port 17 on node {target_node}")
    return s, 17


def drain_messages(s, timeout=0.2):
    """Drain stale messages from socket."""
    s.settimeout(timeout)
    count = 0
    try:
        while True:
            s.recvfrom(4096)
            count += 1
    except socket.timeout:
        pass
    if count:
        print(f"Drained {count} stale messages")
    return count


def pdc_register(s, node, port):
    """Register for PDC indications."""
    msg = build_qmi_msg(1, PDC_REGISTER, [
        (0x10, struct.pack("<B", 1)),  # enable reporting
    ])
    qrtr_send(s, node, port, msg)
    resp = qrtr_recv(s, 3)
    if resp:
        r = check_qmi_result(resp)
        if r and r[0] == 0:
            print("PDC indications registered")
            return True
    print("PDC register failed (non-fatal)")
    return False


def pdc_list(s, node, port, config_type, txn=50):
    """List PDC configs of given type. Returns list of config IDs."""
    drain_messages(s)
    msg = build_qmi_msg(txn, PDC_LIST_CONFIGS, [
        (0x11, struct.pack("<I", config_type)),
        (0x10, struct.pack("<I", 400)),  # token
    ])
    qrtr_send(s, node, port, msg)

    # Sync response
    resp = qrtr_recv(s, 3)
    if not resp:
        print("LIST_CONFIGS: no response")
        return []

    hdr = parse_qmi_header(resp)
    if hdr and hdr[0] == 0x02:
        r = check_qmi_result(resp)
        if r and r[0] != 0:
            print(f"LIST_CONFIGS failed: error {r[1]}")
            return []

    # Indication with config list
    ind = qrtr_recv(s, 3)
    if not ind:
        print("LIST_CONFIGS: no indication")
        return []

    tlvs = parse_qmi_tlvs(ind)
    configs = []
    if 0x11 in tlvs:
        data = tlvs[0x11]
        count = data[0]
        pos = 1
        for i in range(count):
            if pos + 4 >= len(data):
                break
            ct = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            id_len = data[pos]
            pos += 1
            config_id = data[pos:pos + id_len]
            pos += id_len
            configs.append((ct, config_id))
            print(f"  Config {i}: type={ct} id={config_id.hex()}")

    print(f"Total: {len(configs)} configs (type={'HW' if config_type == 0 else 'SW'})")
    return configs


def pdc_load(s, node, port, config_type, file_data, config_id):
    """Load MCFG config via PDC chunked upload."""
    drain_messages(s)

    file_size = len(file_data)
    offset = 0
    frame = 0
    txn = 10
    token = 1

    while offset < file_size:
        chunk_size = min(CHUNK_SIZE, file_size - offset)
        chunk = file_data[offset:offset + chunk_size]
        is_last = (offset + chunk_size >= file_size)

        # Build TLV 0x01: config chunk
        tlv01 = struct.pack("<I", config_type)  # type
        tlv01 += struct.pack("<B", len(config_id)) + config_id  # id
        tlv01 += struct.pack("<I", file_size)  # total_size
        tlv01 += struct.pack("<H", chunk_size) + chunk  # chunk data

        # Build TLV 0x10: token
        tlv10 = struct.pack("<I", token)

        msg = build_qmi_msg(txn, PDC_LOAD_CONFIG, [
            (0x01, tlv01),
            (0x10, tlv10),
        ])

        qrtr_send(s, node, port, msg)

        if frame == 0 or is_last:
            print(f"Frame {frame}: offset={offset} chunk={chunk_size}" +
                  (" [LAST]" if is_last else " [FIRST]"))

        # Wait for response
        got_resp = False
        got_ind = False
        ind_timeout = 1 if is_last else 3
        max_msgs = 2 if is_last else 10

        for _ in range(max_msgs):
            if got_resp and got_ind:
                break
            resp = qrtr_recv(s, ind_timeout if got_resp else 5)
            if not resp:
                if got_resp and not got_ind and not is_last:
                    continue
                break

            hdr = parse_qmi_header(resp)
            if not hdr or hdr[2] != PDC_LOAD_CONFIG:
                continue

            if hdr[0] == 0x02 and not got_resp:
                r = check_qmi_result(resp)
                if r and r[0] != 0:
                    print(f"LOAD frame {frame} failed: error {r[1]}")
                    return False
                got_resp = True
            elif hdr[0] == 0x04:
                tlvs = parse_qmi_tlvs(resp)
                if 0x01 in tlvs and len(tlvs[0x01]) >= 2:
                    ierr = struct.unpack_from("<H", tlvs[0x01])[0]
                    if ierr != 0:
                        print(f"LOAD indication error {ierr} at frame {frame}")
                        return False
                got_ind = True

        if not got_resp:
            print(f"No response to frame {frame}")
            return False

        if is_last and not got_ind:
            print("LAST FRAME: no indication (continuing - NV commit unavailable)")

        offset += chunk_size
        frame += 1
        txn += 1
        token += 1

        if not is_last and frame % 20 == 0:
            print(f"Progress: {offset}/{file_size} (frame {frame})")

        time.sleep(0.05)  # 50ms between frames

    print(f"\nUpload complete ({frame} frames, {file_size} bytes)")
    return True


def pdc_set_selected(s, node, port, config_type, config_id, txn=100):
    """Set selected PDC config."""
    drain_messages(s)

    tlv01 = struct.pack("<I", config_type)
    tlv01 += struct.pack("<B", len(config_id)) + config_id
    tlv10 = struct.pack("<I", 500)  # token
    tlv11 = struct.pack("<I", 0)    # subscription_id
    tlv12 = struct.pack("<I", 1)    # slot_id

    msg = build_qmi_msg(txn, PDC_SET_SELECTED, [
        (0x01, tlv01),
        (0x10, tlv10),
        (0x11, tlv11),
        (0x12, tlv12),
    ])

    qrtr_send(s, node, port, msg)

    for _ in range(10):
        resp = qrtr_recv(s, 5)
        if not resp:
            break

        hdr = parse_qmi_header(resp)
        if not hdr or hdr[2] != PDC_SET_SELECTED:
            continue

        if hdr[0] == 0x02:
            r = check_qmi_result(resp)
            if r and r[0] != 0:
                print(f"SET_SELECTED failed: error {r[1]}")
                return False
            print("SET_SELECTED: OK")
            return True

    print("SET_SELECTED: no response")
    return False


def pdc_activate(s, node, port, config_type, txn=200):
    """Activate selected PDC config. HW type triggers modem restart!"""
    drain_messages(s)

    msg = build_qmi_msg(txn, PDC_ACTIVATE_CONFIG, [
        (0x01, struct.pack("<I", config_type)),
        (0x10, struct.pack("<I", 600)),  # token
    ])

    qrtr_send(s, node, port, msg)

    got_resp = False
    got_ind = False

    for _ in range(10):
        resp = qrtr_recv(s, 5)
        if not resp:
            break

        hdr = parse_qmi_header(resp)
        if not hdr or hdr[2] != PDC_ACTIVATE_CONFIG:
            continue

        if hdr[0] == 0x02:
            r = check_qmi_result(resp)
            if r and r[0] != 0:
                print(f"ACTIVATE failed: error {r[1]}")
                return False
            got_resp = True
            print("ACTIVATE: sync OK")
        elif hdr[0] == 0x04:
            tlvs = parse_qmi_tlvs(resp)
            if 0x01 in tlvs and len(tlvs[0x01]) >= 2:
                ierr = struct.unpack_from("<H", tlvs[0x01])[0]
                if ierr != 0:
                    print(f"ACTIVATE indication error {ierr}")
                    return False
            got_ind = True
            print("ACTIVATE: indication received")

    if got_resp or got_ind:
        print("Activation requested (modem may restart for HW type)")
        return True

    print("ACTIVATE: no response")
    return False


def pdc_get_selected(s, node, port, config_type, txn=150):
    """Get currently selected config."""
    drain_messages(s)

    msg = build_qmi_msg(txn, PDC_GET_SELECTED, [
        (0x01, struct.pack("<I", config_type)),
        (0x10, struct.pack("<I", 700)),  # token
        (0x11, struct.pack("<I", 0)),    # subscription_id
        (0x12, struct.pack("<I", 1)),    # slot_id
    ])

    qrtr_send(s, node, port, msg)

    for _ in range(5):
        resp = qrtr_recv(s, 3)
        if not resp:
            break

        hdr = parse_qmi_header(resp)
        if not hdr:
            continue

        if hdr[2] == PDC_GET_SELECTED and hdr[0] == 0x02:
            r = check_qmi_result(resp)
            if r and r[0] != 0:
                print(f"GET_SELECTED failed: error {r[1]}")
                return None

        if hdr[2] == PDC_GET_SELECTED and hdr[0] == 0x04:
            tlvs = parse_qmi_tlvs(resp)
            if 0x11 in tlvs:
                data = tlvs[0x11]
                id_len = data[0]
                config_id = data[1:1 + id_len]
                pending = None
                if 0x12 in tlvs and len(tlvs[0x12]) >= 1:
                    pending = tlvs[0x12][0]
                return config_id, pending
            else:
                print("No config selected")
                return None

    print("GET_SELECTED: no indication")
    return None


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1

    cmd = sys.argv[1]
    node = 3

    # Parse --node
    for i, arg in enumerate(sys.argv):
        if arg == "--node" and i + 1 < len(sys.argv):
            node = int(sys.argv[i + 1])

    if cmd == "list":
        config_type_str = sys.argv[2] if len(sys.argv) > 2 else "both"
        s, port = find_pdc_service(node)
        pdc_register(s, node, port)

        if config_type_str in ("hw", "both", "0"):
            print("\n=== Hardware (Platform) Configs ===")
            pdc_list(s, node, port, 0)
        if config_type_str in ("sw", "both", "1"):
            print("\n=== Software Configs ===")
            pdc_list(s, node, port, 1)
        s.close()
        return 0

    elif cmd == "status":
        s, port = find_pdc_service(node)
        pdc_register(s, node, port)

        print("=== HW (Platform) ===")
        print("Loaded:", end=" ")
        hw_configs = pdc_list(s, node, port, 0, txn=51)
        result = pdc_get_selected(s, node, port, 0)
        if result:
            cid, pending = result
            print(f"Selected: {cid.hex()}" +
                  (f" (pending={pending})" if pending is not None else ""))
        else:
            print("Selected: none")

        print("\n=== SW ===")
        print("Loaded:", end=" ")
        sw_configs = pdc_list(s, node, port, 1, txn=52)
        result = pdc_get_selected(s, node, port, 1)
        if result:
            cid, pending = result
            print(f"Selected: {cid.hex()}" +
                  (f" (pending={pending})" if pending is not None else ""))
        else:
            print("Selected: none")

        s.close()
        return 0

    elif cmd == "load":
        if len(sys.argv) < 4:
            print("Usage: pdc_mcfg.py load <hw|sw> <mcfg_file> [--activate]")
            return 1

        type_str = sys.argv[2]
        mcfg_path = sys.argv[3]
        do_activate = "--activate" in sys.argv

        if type_str in ("hw", "0", "hardware", "platform"):
            config_type = 0
        elif type_str in ("sw", "1", "software"):
            config_type = 1
        else:
            print(f"Unknown config type: {type_str}")
            return 1

        # Read file and compute SHA1 config ID
        with open(mcfg_path, "rb") as f:
            file_data = f.read()

        config_id = hashlib.sha1(file_data).digest()  # 20 bytes

        print(f"File: {mcfg_path} ({len(file_data)} bytes)")
        print(f"Type: {'HW/platform' if config_type == 0 else 'SW'} ({config_type})")
        print(f"SHA1: {config_id.hex()}")
        print(f"Chunks: {(len(file_data) + CHUNK_SIZE - 1) // CHUNK_SIZE}")

        s, port = find_pdc_service(node)
        pdc_register(s, node, port)

        # Check if already loaded
        print("\n=== Checking existing configs ===")
        existing = pdc_list(s, node, port, config_type)
        already_loaded = any(cid == config_id for _, cid in existing)

        if already_loaded:
            print("Config already loaded, skipping upload")
        else:
            print("\n=== Loading config ===")
            if not pdc_load(s, node, port, config_type, file_data, config_id):
                s.close()
                return 1

        # Verify
        print("\n=== Verify ===")
        pdc_list(s, node, port, config_type, txn=55)

        # Select
        print("\n=== SET_SELECTED ===")
        if not pdc_set_selected(s, node, port, config_type, config_id):
            print("Retrying SET_SELECTED...")
            time.sleep(1)
            pdc_set_selected(s, node, port, config_type, config_id)

        if do_activate:
            if config_type == 0:
                print("\n*** WARNING: HW ACTIVATE triggers modem restart! ***")
                print("*** PCIe link will drop. Recovery patch must be active. ***")
            print("\n=== ACTIVATE ===")
            if not pdc_activate(s, node, port, config_type):
                print("Retrying ACTIVATE...")
                time.sleep(1)
                pdc_activate(s, node, port, config_type)
        else:
            print("\n=== SKIPPING ACTIVATE (use --activate flag) ===")

        s.close()
        return 0

    else:
        print(f"Unknown command: {cmd}")
        print(__doc__)
        return 1


if __name__ == "__main__":
    sys.exit(main() or 0)
