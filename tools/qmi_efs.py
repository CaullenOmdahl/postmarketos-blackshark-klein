#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""
QMI MFS (Modem Filesystem) tool for reading/writing EFS files via QRTR.
Uses QMI service 21 (MFS) — bypasses disabled DIAG subsystem dispatch.
No SPC unlock needed.

Usage:
  qmi_efs.py get <efs_path>                  - Read file from modem EFS
  qmi_efs.py put <efs_path> <local_file>     - Write file to modem EFS
  qmi_efs.py put-data <efs_path> <hex_data>  - Write hex data to modem EFS
  qmi_efs.py test                            - Test connectivity (GET_SUPPORTED_MSGS)
  qmi_efs.py deploy-mcfg <mbn_path>          - Deploy all EFS items from MCFG MBN
  qmi_efs.py deploy-nv <mbn_path>            - List NV items from MCFG MBN (write via diag_nv.py)
"""

import os
import socket
import struct
import sys
import time

AF_QIPCRTR = 42
QRTR_PORT_CTRL = 0xFFFFFFFE

MFS_SERVICE_ID = 21
MFS_GET_SUPPORTED_MSGS = 0x001E
MFS_PUT = 0x0020
MFS_GET = 0x0021

# MFS open flags (NOT POSIX — Qualcomm-specific)
MFS_O_RDONLY  = 0x00002
MFS_O_WRONLY  = 0x00004
MFS_O_RDWR    = 0x00008
MFS_O_CREAT   = 0x00010
MFS_O_EXCL    = 0x00020
MFS_O_TRUNC   = 0x00080
MFS_O_APPEND  = 0x00100
MFS_O_ITEMFILE = 0x10000
MFS_O_AUTODIR  = 0x20000

# Standard write flags: create + truncate + auto-create parent dirs
MFS_WRITE_FLAGS = MFS_O_WRONLY | MFS_O_CREAT | MFS_O_TRUNC | MFS_O_AUTODIR  # 0x20094

# File permissions (standard POSIX-style)
MFS_MODE_DEFAULT = 0o644

# MFS error codes
MFS_ERRORS = {
    0: "ENOERR", 1: "EPERM", 2: "ENOENT", 3: "EEXIST", 4: "EBADF",
    5: "ENOMEM", 6: "EACCES", 7: "EBUSY", 8: "EXDEV", 9: "ENODEV",
    10: "ENOTDIR", 11: "EISDIR", 12: "EINVAL", 13: "EMFILE",
    14: "ETXTBSY", 15: "ENOSPC", 16: "ESPIPE", 17: "ENAMETOOLONG",
    18: "ENOTEMPTY", 19: "ELOOP", 20: "EILSEQ", 21: "ESTALE",
    22: "EDQUOT", 23: "ENOCARD", 24: "EBADFMT", 25: "ENOTITM",
    26: "EROLLBACK", 27: "FS_ERANGE", 28: "EEOF",
}


def make_qrtr_socket():
    s = socket.socket(AF_QIPCRTR, socket.SOCK_DGRAM, 0)
    return s


def build_qmi_msg(txn_id, msg_id, tlvs):
    """Build QMI request. tlvs: list of (type, data_bytes)."""
    payload = b""
    for tlv_type, tlv_data in tlvs:
        payload += struct.pack("<BH", tlv_type, len(tlv_data)) + tlv_data
    hdr = struct.pack("<BHHH", 0x00, txn_id, msg_id, len(payload))
    return hdr + payload


def parse_qmi_header(data):
    if len(data) < 7:
        return None
    return struct.unpack_from("<BHHH", data, 0)


def parse_qmi_tlvs(data):
    tlvs = {}
    pos = 7
    while pos + 3 <= len(data):
        tlv_type, tlv_len = struct.unpack_from("<BH", data, pos)
        pos += 3
        if pos + tlv_len > len(data):
            break
        tlvs[tlv_type] = data[pos:pos + tlv_len]
        pos += tlv_len
    return tlvs


def find_mfs_service(target_node=3, timeout=5):
    """Find MFS service on target node. Returns (socket, node, port)."""
    s = make_qrtr_socket()
    pkt = struct.pack("<IIIII", 2, MFS_SERVICE_ID, 0, 0, 0)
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
        if cmd == 4:  # NEW_SERVER
            svc, inst, node, port = struct.unpack_from("<IIII", data, 4)
            if svc == MFS_SERVICE_ID and node == target_node:
                print(f"MFS service at node {node} port {port}")
                return s, node, port
        elif cmd == 6:  # DEL_SERVER
            break

    # Fallback to known port
    print(f"MFS lookup failed, using default port 10 on node {target_node}")
    return s, target_node, 10


def drain_messages(s, timeout=0.2):
    s.settimeout(timeout)
    while True:
        try:
            s.recvfrom(4096)
        except socket.timeout:
            break


def send_recv(s, node, port, msg, timeout=5):
    """Send QMI message and receive response."""
    drain_messages(s)
    s.sendto(msg, (node, port))
    s.settimeout(timeout)
    try:
        data, addr = s.recvfrom(65536)
        return data
    except socket.timeout:
        return None


def check_result(data):
    """Check QMI result TLV. Returns (result, error, efs_errno)."""
    tlvs = parse_qmi_tlvs(data)
    result = error = 0
    if 0x02 in tlvs and len(tlvs[0x02]) >= 4:
        result, error = struct.unpack_from("<HH", tlvs[0x02])
    efs_errno = 0
    if 0x10 in tlvs and len(tlvs[0x10]) >= 4:
        efs_errno = struct.unpack_from("<I", tlvs[0x10])[0]
    return result, error, efs_errno


def mfs_test(s, node, port):
    """Test connectivity with GET_SUPPORTED_MSGS."""
    msg = build_qmi_msg(1, MFS_GET_SUPPORTED_MSGS, [])
    resp = send_recv(s, node, port, msg)
    if resp is None:
        print("ERROR: No response from MFS service")
        return False
    hdr = parse_qmi_header(resp)
    if hdr is None:
        print("ERROR: Invalid response")
        return False
    result, error, efs_err = check_result(resp)
    if result != 0:
        print(f"ERROR: result={result} error={error}")
        return False
    print("MFS service responding OK")
    tlvs = parse_qmi_tlvs(resp)
    if 0x10 in tlvs:
        # Bitmap of supported messages
        supported = tlvs[0x10]
        print(f"Supported message bitmap: {len(supported)} bytes")
        # Check if PUT (0x0020=32) and GET (0x0021=33) are supported
        for msg_id, name in [(0x0020, "PUT"), (0x0021, "GET")]:
            byte_idx = msg_id // 8
            bit_idx = msg_id % 8
            if byte_idx < len(supported) and (supported[byte_idx] & (1 << bit_idx)):
                print(f"  {name} (0x{msg_id:04x}): SUPPORTED")
            else:
                print(f"  {name} (0x{msg_id:04x}): NOT SUPPORTED")
    return True


def mfs_get(s, node, port, path, max_len=32768):
    """Read file from modem EFS. Returns data bytes or None."""
    # TLV 0x01: path (uint32 path_len + null-terminated path)
    path_bytes = path.encode() + b'\x00'
    tlv_path = struct.pack("<I", len(path_bytes)) + path_bytes
    # TLV 0x10: optional max data length
    tlv_len = struct.pack("<I", max_len)
    msg = build_qmi_msg(1, MFS_GET, [(0x01, tlv_path), (0x10, tlv_len)])
    resp = send_recv(s, node, port, msg, timeout=10)
    if resp is None:
        print(f"ERROR: No response for GET {path}")
        return None
    result, error, efs_err = check_result(resp)
    if result != 0:
        err_name = MFS_ERRORS.get(efs_err, f"unknown({efs_err})")
        print(f"GET {path}: FAILED result={result} error={error} efs_errno={efs_err} ({err_name})")
        return None
    tlvs = parse_qmi_tlvs(resp)
    if 0x11 in tlvs:
        # Data TLV: uint16 data_len + data
        raw = tlvs[0x11]
        if len(raw) >= 2:
            data_len = struct.unpack_from("<H", raw, 0)[0]
            data = raw[2:2 + data_len]
            print(f"GET {path}: OK, {len(data)} bytes")
            return data
    print(f"GET {path}: OK but no data TLV")
    return b""


def mfs_put(s, node, port, path, data, oflag=None, mode=MFS_MODE_DEFAULT):
    """Write file to modem EFS. Returns True on success."""
    if oflag is None:
        oflag = MFS_WRITE_FLAGS
    # TLV 0x01: path
    path_bytes = path.encode() + b'\x00'
    tlv_path = struct.pack("<I", len(path_bytes)) + path_bytes
    # TLV 0x02: data (uint16 data_len + data)
    tlv_data = struct.pack("<H", len(data)) + data
    # TLV 0x03: oflag
    tlv_oflag = struct.pack("<I", oflag)
    # TLV 0x04: mode
    tlv_mode = struct.pack("<i", mode)
    msg = build_qmi_msg(1, MFS_PUT, [
        (0x01, tlv_path), (0x02, tlv_data),
        (0x03, tlv_oflag), (0x04, tlv_mode),
    ])
    resp = send_recv(s, node, port, msg, timeout=10)
    if resp is None:
        print(f"ERROR: No response for PUT {path}")
        return False
    result, error, efs_err = check_result(resp)
    if result != 0:
        err_name = MFS_ERRORS.get(efs_err, f"unknown({efs_err})")
        print(f"PUT {path}: FAILED result={result} error={error} efs_errno={efs_err} ({err_name})")
        return False
    print(f"PUT {path}: OK ({len(data)} bytes written)")
    return True


def parse_mcfg_mbn(mbn_path):
    """Parse MCFG MBN and extract NV items + EFS files.
    Returns (nv_items, efs_files) where:
      nv_items = [(nv_id, data), ...]
      efs_files = [(path, data), ...]
    """
    try:
        from mbn_mcfg_tools import mbn as mbn_mod
    except ImportError:
        print("ERROR: mbn-mcfg-tools not installed. Install with:")
        print("  pip install mbn-mcfg-tools")
        return None, None

    with open(mbn_path, 'rb') as f:
        raw = f.read()

    mcfg = mbn_mod.parse_mbn(raw)
    if mcfg is None:
        print(f"ERROR: Failed to parse {mbn_path}")
        return None, None

    nv_items = []
    efs_files = []

    for item in mcfg.items:
        # Check for 0x07 version prefix that needs stripping
        data = item.data
        if hasattr(item, 'attribs') and (item.attribs & 0x10) and data and data[0] == 0x07:
            data = data[1:]  # Strip version prefix byte

        if hasattr(item, 'nv_id') and item.nv_id is not None:
            nv_items.append((item.nv_id, data))
        elif hasattr(item, 'filepath') and item.filepath:
            # Check for delete operations (attrib 0x40 or 0x50)
            if hasattr(item, 'attribs') and (item.attribs & 0x40):
                continue  # Skip delete operations
            efs_files.append((item.filepath, data))

    return nv_items, efs_files


def cmd_test():
    s, node, port = find_mfs_service()
    mfs_test(s, node, port)
    s.close()


def cmd_get(efs_path):
    s, node, port = find_mfs_service()
    data = mfs_get(s, node, port, efs_path)
    s.close()
    if data is not None:
        if all(0x20 <= b < 0x7f or b in (0x0a, 0x0d, 0x09) for b in data):
            print(f"--- Content (text) ---")
            print(data.decode('ascii', errors='replace'))
        else:
            print(f"--- Content (hex) ---")
            for i in range(0, len(data), 16):
                hex_part = ' '.join(f'{b:02x}' for b in data[i:i+16])
                ascii_part = ''.join(chr(b) if 0x20 <= b < 0x7f else '.' for b in data[i:i+16])
                print(f"  {i:04x}: {hex_part:<48s} {ascii_part}")


def cmd_put(efs_path, local_file):
    with open(local_file, 'rb') as f:
        data = f.read()
    if len(data) > 32768:
        print(f"ERROR: File too large ({len(data)} bytes, max 32768)")
        return
    s, node, port = find_mfs_service()
    mfs_put(s, node, port, efs_path, data)
    s.close()


def cmd_put_data(efs_path, hex_data):
    data = bytes.fromhex(hex_data)
    if len(data) > 32768:
        print(f"ERROR: Data too large ({len(data)} bytes, max 32768)")
        return
    s, node, port = find_mfs_service()
    mfs_put(s, node, port, efs_path, data)
    s.close()


def cmd_deploy_mcfg(mbn_path):
    nv_items, efs_files = parse_mcfg_mbn(mbn_path)
    if nv_items is None:
        return

    print(f"\n=== MCFG contents: {len(nv_items)} NV items, {len(efs_files)} EFS files ===\n")

    # Show NV items (can't write via MFS — need DIAG NV_WRITE)
    if nv_items:
        print("NV items (use diag_nv.py to write these):")
        for nv_id, data in nv_items:
            print(f"  NV {nv_id}: {len(data)} bytes — {data[:32].hex()}")
        print()

    # Write EFS files via MFS
    if not efs_files:
        print("No EFS files to deploy")
        return

    s, node, port = find_mfs_service()

    # Test connectivity first
    if not mfs_test(s, node, port):
        s.close()
        return

    print(f"\nDeploying {len(efs_files)} EFS files...\n")
    ok = 0
    fail = 0
    for path, data in efs_files:
        if len(data) > 32768:
            print(f"SKIP {path}: too large ({len(data)} bytes)")
            fail += 1
            continue
        if mfs_put(s, node, port, path, data):
            ok += 1
        else:
            fail += 1
        time.sleep(0.05)  # Small delay between writes

    s.close()
    print(f"\n=== Deploy complete: {ok} OK, {fail} failed ===")


def cmd_deploy_nv(mbn_path):
    nv_items, efs_files = parse_mcfg_mbn(mbn_path)
    if nv_items is None:
        return
    print(f"NV items from {mbn_path}:")
    for nv_id, data in nv_items:
        hex_str = data.hex() if len(data) <= 64 else data[:64].hex() + "..."
        print(f"  NV {nv_id}: {len(data)} bytes — {hex_str}")
    print(f"\nTo write: doas python3 diag_nv.py nv-write <item> <hex_data>")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return

    cmd = sys.argv[1]
    if cmd == "test":
        cmd_test()
    elif cmd == "get" and len(sys.argv) >= 3:
        cmd_get(sys.argv[2])
    elif cmd == "put" and len(sys.argv) >= 4:
        cmd_put(sys.argv[2], sys.argv[3])
    elif cmd == "put-data" and len(sys.argv) >= 4:
        cmd_put_data(sys.argv[2], sys.argv[3])
    elif cmd == "deploy-mcfg" and len(sys.argv) >= 3:
        cmd_deploy_mcfg(sys.argv[2])
    elif cmd == "deploy-nv" and len(sys.argv) >= 3:
        cmd_deploy_nv(sys.argv[2])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
