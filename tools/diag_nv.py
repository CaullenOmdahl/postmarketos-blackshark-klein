#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""
DIAG NV read/write tool for Qualcomm modems via /dev/wwan0qcdm0.
Uses HDLC framing over the DIAG (QCDM) channel.

Usage:
  diag_nv.py read <item>          - Read NV item
  diag_nv.py spc <code>           - SPC unlock (default: 000000)
  diag_nv.py write <item> <hex>   - Write NV item (hex data, max 128 bytes)
  diag_nv.py imei-read            - Read NV 550 (IMEI) and decode
  diag_nv.py imei-write <imei>    - Write 15-digit IMEI to NV 550
"""

import os
import struct
import sys
import time

DIAG_PORT = "/dev/wwan0qcdm0"

# DIAG commands
DIAG_NV_READ_F  = 0x26
DIAG_NV_WRITE_F = 0x27
DIAG_SPC_F      = 0x41
DIAG_BAD_CMD_F  = 0x13
DIAG_BAD_PARM_F = 0x14
DIAG_CONTROL_F  = 0x29  # Mode control
DIAG_VERNO_F    = 0x00  # Version number
DIAG_STATUS_F   = 0x0C  # Status
DIAG_SUBSYS_CMD_F = 0x4B  # Subsystem dispatch

# CRC-16 CCITT table (poly=0x8408, init=0xFFFF)
_crc_table = None

def _make_crc_table():
    global _crc_table
    _crc_table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8408
            else:
                crc >>= 1
        _crc_table.append(crc)

def crc16(data):
    if _crc_table is None:
        _make_crc_table()
    crc = 0xFFFF
    for b in data:
        crc = (crc >> 8) ^ _crc_table[(crc ^ b) & 0xFF]
    return crc ^ 0xFFFF

def hdlc_encode(payload):
    """HDLC-encode a DIAG payload: escape + CRC + flag."""
    crc = crc16(payload)
    payload += struct.pack('<H', crc)
    out = bytearray()
    for b in payload:
        if b == 0x7E or b == 0x7D:
            out.append(0x7D)
            out.append(b ^ 0x20)
        else:
            out.append(b)
    out.append(0x7E)
    return bytes(out)

def hdlc_decode(data):
    """HDLC-decode: unescape, verify CRC, return payload."""
    # Strip trailing 0x7E
    while data and data[-1] == 0x7E:
        data = data[:-1]
    # Strip leading 0x7E
    while data and data[0] == 0x7E:
        data = data[1:]
    # Unescape
    out = bytearray()
    i = 0
    while i < len(data):
        if data[i] == 0x7D and i + 1 < len(data):
            out.append(data[i + 1] ^ 0x20)
            i += 2
        else:
            out.append(data[i])
            i += 1
    if len(out) < 3:
        return None
    payload = bytes(out[:-2])
    got_crc = struct.unpack('<H', out[-2:])[0]
    exp_crc = crc16(payload)
    if got_crc != exp_crc:
        print(f"CRC mismatch: got 0x{got_crc:04x}, expected 0x{exp_crc:04x}")
        return None
    return payload

def diag_send_recv(fd, payload, timeout=2.0):
    """Send HDLC-encoded command and receive response."""
    encoded = hdlc_encode(payload)
    os.write(fd, encoded)

    # Read response
    deadline = time.monotonic() + timeout
    buf = b''
    while time.monotonic() < deadline:
        try:
            chunk = os.read(fd, 4096)
            if chunk:
                buf += chunk
                # Check if we have a complete frame (ends with 0x7E)
                if 0x7E in buf:
                    return hdlc_decode(buf)
        except BlockingIOError:
            time.sleep(0.05)
        except OSError as e:
            if e.errno == 11:  # EAGAIN
                time.sleep(0.05)
            else:
                raise
    if buf:
        return hdlc_decode(buf)
    return None

def nv_read(fd, item):
    """Read NV item. Returns 128-byte data or None."""
    # NV_READ_F: cmd(1) + item(2) + data(128) + status(2) = 133
    payload = struct.pack('<BH', DIAG_NV_READ_F, item) + b'\x00' * 128 + b'\x00\x00'
    resp = diag_send_recv(fd, payload)
    if resp is None:
        print("No response")
        return None
    if len(resp) < 3:
        print(f"Short response: {len(resp)} bytes")
        return None
    cmd = resp[0]
    if cmd == DIAG_BAD_CMD_F:
        print(f"Bad command (0x{cmd:02x}) — DIAG rejected")
        return None
    if cmd == DIAG_BAD_PARM_F:
        print(f"Bad parameter — NV item {item} not supported")
        return None
    if cmd != DIAG_NV_READ_F:
        print(f"Unexpected response cmd: 0x{cmd:02x}")
        print(f"Raw: {resp.hex()}")
        return None
    if len(resp) < 133:
        print(f"Short NV read response: {len(resp)} bytes (expected 133)")
        print(f"Raw: {resp.hex()}")
        return None
    resp_item = struct.unpack('<H', resp[1:3])[0]
    data = resp[3:131]
    status = struct.unpack('<H', resp[131:133])[0]
    print(f"NV item {resp_item}: status={status}")
    if status != 0:
        print(f"  NV read error: status {status} (5=inactive, 6=bad_security)")
        return None
    return data

def nv_write(fd, item, data):
    """Write NV item. data must be <= 128 bytes (zero-padded)."""
    if len(data) > 128:
        print("Data too long (max 128 bytes)")
        return False
    padded = data + b'\x00' * (128 - len(data))
    payload = struct.pack('<BH', DIAG_NV_WRITE_F, item) + padded + b'\x00\x00'
    resp = diag_send_recv(fd, payload)
    if resp is None:
        print("No response to NV write")
        return False
    cmd = resp[0]
    if cmd == DIAG_BAD_CMD_F:
        print(f"Bad command (0x{cmd:02x}) — need SPC unlock first?")
        return False
    if cmd != DIAG_NV_WRITE_F:
        print(f"Unexpected response: cmd=0x{cmd:02x}")
        print(f"Raw: {resp.hex()}")
        return False
    if len(resp) >= 133:
        status = struct.unpack('<H', resp[131:133])[0]
        print(f"NV write item {item}: status={status}")
        return status == 0
    print(f"NV write response: {resp.hex()}")
    return True

def spc_unlock(fd, code="000000"):
    """SPC unlock (cmd 0x41)."""
    if len(code) != 6:
        print("SPC must be 6 digits")
        return False
    payload = struct.pack('B', DIAG_SPC_F) + code.encode('ascii')
    resp = diag_send_recv(fd, payload)
    if resp is None:
        print("No response to SPC")
        return False
    if len(resp) >= 2:
        status = resp[1]
        print(f"SPC unlock: status={status} ({'OK' if status == 1 else 'FAIL'})")
        return status == 1
    print(f"SPC response: {resp.hex()}")
    return False

def imei_to_nv(imei_str):
    """Convert 15-digit IMEI string to NV 550 packed BCD format."""
    if len(imei_str) != 15 or not imei_str.isdigit():
        raise ValueError("IMEI must be exactly 15 digits")
    # NV format: byte[0]=length(8), byte[1..8]=packed BCD
    # byte[1]: first nibble = identity type (0xA for IMEISV, 0x0 for IMEI)
    #          actually first nibble = first digit, with type indicator
    # Standard: byte[1] = (digit1 << 4) | 0x0A  (0xA = odd number of digits indicator)
    # Then pairs: byte[2] = (digit3 << 4) | digit2, etc.
    digits = [int(c) for c in imei_str]
    result = bytearray(9)
    result[0] = 8  # length of following data
    # First byte: type indicator (0xA=odd) | first digit
    result[1] = (digits[0] << 4) | 0x0A
    # Remaining bytes: packed BCD pairs
    for i in range(7):
        d1 = digits[1 + i * 2]      # even index digit
        d2 = digits[1 + i * 2 + 1]  # odd index digit
        result[2 + i] = (d2 << 4) | d1
    return bytes(result)

def nv_to_imei(data):
    """Decode NV 550 packed BCD to IMEI string."""
    if not data or data[0] == 0:
        return None
    length = data[0]
    if length < 8:
        return None
    digits = []
    # First byte: first digit in high nibble
    digits.append((data[1] >> 4) & 0x0F)
    # Remaining: packed BCD pairs (low nibble first, then high)
    for i in range(2, min(9, len(data))):
        lo = data[i] & 0x0F
        hi = (data[i] >> 4) & 0x0F
        digits.append(lo)
        if hi != 0x0F:  # 0xF = padding
            digits.append(hi)
    return ''.join(str(d) for d in digits[:15])

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1

    cmd = sys.argv[1]

    fd = os.open(DIAG_PORT, os.O_RDWR | os.O_NONBLOCK)

    try:
        if cmd == "read":
            item = int(sys.argv[2])
            data = nv_read(fd, item)
            if data:
                # Show first 32 bytes
                print(f"  Data[0:32]: {data[:32].hex()}")
                # Show non-zero bytes
                nz = [(i, data[i]) for i in range(len(data)) if data[i] != 0]
                if nz:
                    print(f"  Non-zero bytes: {nz[:20]}")
                else:
                    print("  All zeros (empty/unprovisioned)")

        elif cmd == "spc":
            code = sys.argv[2] if len(sys.argv) > 2 else "000000"
            spc_unlock(fd, code)

        elif cmd == "write":
            item = int(sys.argv[2])
            hex_data = sys.argv[3]
            data = bytes.fromhex(hex_data)
            nv_write(fd, item, data)

        elif cmd == "imei-read":
            data = nv_read(fd, 550)
            if data:
                print(f"  Raw NV 550: {data[:16].hex()}")
                imei = nv_to_imei(data)
                if imei:
                    print(f"  IMEI: {imei}")
                else:
                    print("  IMEI: not set (empty)")

        elif cmd == "imei-write":
            imei = sys.argv[2]
            nv_data = imei_to_nv(imei)
            print(f"  IMEI: {imei}")
            print(f"  NV data: {nv_data.hex()}")
            # SPC unlock first
            if not spc_unlock(fd):
                print("SPC unlock failed, trying write anyway...")
            time.sleep(0.2)
            nv_write(fd, 550, nv_data)
            # Verify
            time.sleep(0.2)
            data = nv_read(fd, 550)
            if data:
                readback = nv_to_imei(data)
                print(f"  Readback IMEI: {readback}")

        elif cmd == "raw":
            # Send raw hex payload
            hex_data = sys.argv[2]
            payload = bytes.fromhex(hex_data)
            resp = diag_send_recv(fd, payload)
            if resp:
                print(f"Response ({len(resp)} bytes): {resp.hex()}")
            else:
                print("No response")

        elif cmd == "version":
            # DIAG version number (cmd 0x00)
            resp = diag_send_recv(fd, bytes([DIAG_VERNO_F]))
            if resp:
                print(f"Version response ({len(resp)} bytes): {resp.hex()}")
                if len(resp) >= 24:
                    print(f"  Comp date: {resp[1:12].decode('ascii', errors='replace')}")
                    print(f"  Comp time: {resp[12:20].decode('ascii', errors='replace')}")
            else:
                print("No response")

        elif cmd == "status":
            # DIAG status (cmd 0x0C)
            resp = diag_send_recv(fd, bytes([DIAG_STATUS_F]))
            if resp:
                print(f"Status response ({len(resp)} bytes): {resp.hex()}")
            else:
                print("No response")

        elif cmd == "mode":
            # Get/set operating mode via DIAG_CONTROL_F (0x29)
            if len(sys.argv) > 2:
                mode = int(sys.argv[2])
                # mode: 0=offline, 1=offline-analog, 2=offline-digital, 3=reset
                #        4=FTM, 5=online, 6=LPM
                payload = struct.pack('<BH', DIAG_CONTROL_F, mode)
                resp = diag_send_recv(fd, payload)
                if resp:
                    print(f"Mode set response: {resp.hex()}")
                else:
                    print("No response to mode change")
            else:
                # Query current mode
                resp = diag_send_recv(fd, bytes([DIAG_CONTROL_F]))
                if resp:
                    print(f"Mode query response ({len(resp)} bytes): {resp.hex()}")
                else:
                    print("No response")

        else:
            print(f"Unknown command: {cmd}")
            print(__doc__)
            return 1

    finally:
        os.close(fd)

    return 0

if __name__ == '__main__':
    sys.exit(main())
