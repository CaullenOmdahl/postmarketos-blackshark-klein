#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
import os
import mmap
import struct
import sys

def main():
    if len(sys.argv) < 3:
        print("Usage: mem_tool.py read <addr> [len]")
        print("       mem_tool.py write <addr> <val>")
        return 1

    cmd = sys.argv[1]
    addr = int(sys.argv[2], 0)
    
    # Page size alignment
    page_size = os.sysconf('SC_PAGE_SIZE')
    page_addr = addr & ~(page_size - 1)
    offset = addr - page_addr

    fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
    try:
        if cmd == "read":
            count = int(sys.argv[3], 0) if len(sys.argv) > 3 else 1
            mem = mmap.mmap(fd, page_size + (count-1)*4, mmap.MAP_SHARED, mmap.PROT_READ, offset=page_addr)
            for i in range(count):
                val = struct.unpack("<I", mem[offset + i*4 : offset + i*4 + 4])[0]
                print(f"0x{addr + i*4:08x}: 0x{val:08x}")
            mem.close()
        elif cmd == "write":
            val = int(sys.argv[3], 0)
            mem = mmap.mmap(fd, page_size, mmap.MAP_SHARED, mmap.PROT_WRITE, offset=page_addr)
            mem[offset:offset+4] = struct.pack("<I", val)
            print(f"Wrote 0x{val:08x} to 0x{addr:08x}")
            mem.close()
    finally:
        os.close(fd)

if __name__ == "__main__":
    sys.exit(main())
