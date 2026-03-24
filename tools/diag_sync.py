#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""
Force EFS Sync on Qualcomm modems via DIAG.
Sends the EFS Subsystem Sync command (4B 13 07 00).
"""

import os
import struct
import sys
import time

DIAG_PORT = "/dev/wwan0qcdm0"

def crc16(data):
    crc = 0xFFFF
    for b in data:
        for _ in range(8):
            if (crc ^ b) & 1:
                crc = (crc >> 1) ^ 0x8408
            else:
                crc >>= 1
            b >>= 1
    return crc ^ 0xFFFF

def hdlc_encode(payload):
    crc = crc16(payload)
    payload += struct.pack('<H', crc)
    out = bytearray()
    out.append(0x7E)
    for b in payload:
        if b == 0x7E or b == 0x7D:
            out.append(0x7D)
            out.append(b ^ 0x20)
        else:
            out.append(b)
    out.append(0x7E)
    return bytes(out)

def main():
    if not os.path.exists(DIAG_PORT):
        print(f"Error: {DIAG_PORT} not found")
        return 1

    fd = os.open(DIAG_PORT, os.O_RDWR | os.O_NONBLOCK)
    
    # 4B (Subsystem Dispatch) 13 (EFS) 07 00 (EFS_SYNC)
    payload = b"\x4b\x13\x07\x00"
    encoded = hdlc_encode(payload)
    
    print(f"Sending EFS Sync command: {payload.hex()}")
    os.write(fd, encoded)
    
    # Wait for response
    time.sleep(0.5)
    try:
        resp = os.read(fd, 4096)
        if resp:
            print(f"Response: {resp.hex()}")
    except:
        print("No response received (timed out)")
        
    os.close(fd)
    return 0

if __name__ == '__main__':
    sys.exit(main())
