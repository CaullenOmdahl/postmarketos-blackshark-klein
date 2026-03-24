#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""
DIAG EFS2 file operations for Qualcomm modems via /dev/wwan0qcdm0.
Uses HDLC framing over the DIAG (QCDM) channel.

Usage:
  diag_efs.py mkdir <path>          - Create EFS directory
  diag_efs.py write <path> <file>   - Write local file to EFS path
  diag_efs.py read <path>           - Read EFS file
  diag_efs.py stat <path>           - Stat EFS path
  diag_efs.py deploy-mcfg <mbn>     - Deploy all EFS files from MCFG MBN
"""

import os
import struct
import sys
import time

DIAG_PORT = "/dev/wwan0qcdm0"

# DIAG subsystem dispatch
DIAG_SUBSYS_CMD_F = 0x4B
DIAG_SUBSYS_FS = 19  # EFS2 subsystem ID
DIAG_SPC_F = 0x41

# EFS2 commands (subsystem command codes — QCSuper-verified numbering)
EFS2_DIAG_HELLO    = 0x00
EFS2_DIAG_QUERY    = 0x01  # filesystem info query
EFS2_DIAG_OPEN     = 0x02
EFS2_DIAG_CLOSE    = 0x03
EFS2_DIAG_READ     = 0x04
EFS2_DIAG_WRITE    = 0x05
EFS2_DIAG_SYMLINK  = 0x06
EFS2_DIAG_MKDIR    = 0x07
EFS2_DIAG_RMDIR    = 0x08
EFS2_DIAG_OPENDIR  = 0x09
EFS2_DIAG_READDIR  = 0x0A
EFS2_DIAG_CLOSEDIR = 0x0B
EFS2_DIAG_RENAME   = 0x0C
EFS2_DIAG_STAT     = 0x0D
EFS2_DIAG_LSTAT    = 0x0E
EFS2_DIAG_FSTAT    = 0x0F
EFS2_DIAG_CHMOD    = 0x10
EFS2_DIAG_STATFS   = 0x11
EFS2_DIAG_ACCESS   = 0x12
EFS2_DIAG_STAT_V2  = 0x13  # dev info

# CRC-16 CCITT table
_crc_table = None

def _make_crc_table():
    global _crc_table
    _crc_table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
        _crc_table.append(crc)

def crc16(data):
    if _crc_table is None:
        _make_crc_table()
    crc = 0xFFFF
    for b in data:
        crc = (crc >> 8) ^ _crc_table[(crc ^ b) & 0xFF]
    return crc ^ 0xFFFF

def hdlc_encode(payload):
    crc = crc16(payload)
    payload += struct.pack('<H', crc)
    out = bytearray()
    for b in payload:
        if b in (0x7E, 0x7D):
            out.append(0x7D)
            out.append(b ^ 0x20)
        else:
            out.append(b)
    out.append(0x7E)
    return bytes(out)

def hdlc_decode(data):
    while data and data[-1] == 0x7E:
        data = data[:-1]
    while data and data[0] == 0x7E:
        data = data[1:]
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
        return None
    return payload

def diag_send_recv(fd, payload, timeout=3.0):
    encoded = hdlc_encode(payload)
    os.write(fd, encoded)
    deadline = time.monotonic() + timeout
    buf = b''
    while time.monotonic() < deadline:
        try:
            chunk = os.read(fd, 4096)
            if chunk:
                buf += chunk
                if 0x7E in buf:
                    return hdlc_decode(buf)
        except BlockingIOError:
            time.sleep(0.05)
        except OSError as e:
            if e.errno == 11:
                time.sleep(0.05)
            else:
                raise
    if buf:
        return hdlc_decode(buf)
    return None

def spc_unlock(fd, code="000000"):
    """SPC unlock — required before EFS writes."""
    payload = struct.pack('B', DIAG_SPC_F) + code.encode('ascii')
    resp = diag_send_recv(fd, payload)
    if resp and len(resp) >= 2:
        status = resp[1]
        if status == 1:
            print("SPC unlock: OK")
            return True
        print(f"SPC unlock: FAIL (status={status})")
        return False
    print("SPC unlock: no response")
    return False

def efs2_cmd(fd, cmd_code, data=b''):
    """Send EFS2 subsystem dispatch command."""
    payload = struct.pack('<BBH', DIAG_SUBSYS_CMD_F, DIAG_SUBSYS_FS, cmd_code) + data
    return diag_send_recv(fd, payload)

def efs2_open(fd, path, oflag=0x0301, mode=0o644):
    """Open EFS file. oflag: O_CREAT|O_WRONLY|O_TRUNC = 0x0301."""
    data = struct.pack('<iI', oflag, mode) + path.encode('ascii') + b'\x00'
    resp = efs2_cmd(fd, EFS2_DIAG_OPEN, data)
    if resp and len(resp) >= 8:
        fd_val = struct.unpack_from('<i', resp, 4)[0]
        errno_val = struct.unpack_from('<i', resp, 8)[0] if len(resp) >= 12 else 0
        return fd_val, errno_val
    return -1, -1

def efs2_close(fd, efs_fd):
    """Close EFS file descriptor."""
    data = struct.pack('<i', efs_fd)
    resp = efs2_cmd(fd, EFS2_DIAG_CLOSE, data)
    if resp and len(resp) >= 8:
        errno_val = struct.unpack_from('<i', resp, 4)[0]
        return errno_val
    return -1

def efs2_write(fd, efs_fd, file_data, offset=0):
    """Write data to EFS file. Returns bytes written or -1."""
    data = struct.pack('<iI', efs_fd, offset) + file_data
    resp = efs2_cmd(fd, EFS2_DIAG_WRITE, data)
    if resp and len(resp) >= 12:
        result_fd = struct.unpack_from('<i', resp, 4)[0]
        result_offset = struct.unpack_from('<I', resp, 8)[0]
        errno_val = struct.unpack_from('<i', resp, 12)[0] if len(resp) >= 16 else 0
        return result_offset, errno_val
    return -1, -1

def efs2_read(fd, efs_fd, nbyte, offset=0):
    """Read data from EFS file. Returns (data, errno)."""
    data = struct.pack('<iII', efs_fd, nbyte, offset)
    resp = efs2_cmd(fd, EFS2_DIAG_READ, data)
    if resp and len(resp) >= 16:
        result_fd = struct.unpack_from('<i', resp, 4)[0]
        result_offset = struct.unpack_from('<I', resp, 8)[0]
        bytes_read = struct.unpack_from('<I', resp, 12)[0]
        errno_val = struct.unpack_from('<i', resp, 16)[0] if len(resp) >= 20 else 0
        file_data = resp[20:20 + bytes_read] if len(resp) >= 20 + bytes_read else resp[20:]
        return file_data, errno_val
    return b'', -1

def efs2_stat(fd, path):
    """Stat EFS path. Returns (mode, size, errno) or None."""
    data = path.encode('ascii') + b'\x00'
    resp = efs2_cmd(fd, EFS2_DIAG_STAT, data)
    if resp and len(resp) >= 20:
        errno_val = struct.unpack_from('<i', resp, 4)[0]
        mode = struct.unpack_from('<I', resp, 8)[0]
        size = struct.unpack_from('<I', resp, 12)[0]
        nlink = struct.unpack_from('<I', resp, 16)[0]
        return mode, size, errno_val
    return None, None, -1

def read_efs_file(fd, path, max_size=65536):
    """Read a complete file from EFS."""
    # Open for reading (O_RDONLY = 0)
    efs_fd, errno = efs2_open(fd, path, oflag=0x0000, mode=0)
    if efs_fd < 0:
        print(f"  FAILED to open {path}: fd={efs_fd} errno={errno}")
        return None

    content = bytearray()
    offset = 0
    chunk_size = 1024
    while offset < max_size:
        data, errno = efs2_read(fd, efs_fd, chunk_size, offset)
        if errno != 0 and errno != -1:
            print(f"  READ error at offset {offset}: errno={errno}")
            break
        if not data:
            break
        content.extend(data)
        offset += len(data)
        if len(data) < chunk_size:
            break

    efs2_close(fd, efs_fd)
    return bytes(content)

def efs2_opendir(fd, path):
    """Open EFS directory. Returns (dirp, errno)."""
    data = path.encode('ascii') + b'\x00'
    resp = efs2_cmd(fd, EFS2_DIAG_OPENDIR, data)
    if resp and len(resp) >= 8:
        dirp = struct.unpack_from('<i', resp, 4)[0]
        errno_val = struct.unpack_from('<i', resp, 8)[0] if len(resp) >= 12 else 0
        return dirp, errno_val
    return -1, -1

def efs2_readdir(fd, dirp, seq_no):
    """Read next directory entry. Returns (name, entry_type, errno)."""
    data = struct.pack('<iI', dirp, seq_no)
    resp = efs2_cmd(fd, EFS2_DIAG_READDIR, data)
    if resp and len(resp) >= 12:
        result_dirp = struct.unpack_from('<i', resp, 4)[0]
        result_seq = struct.unpack_from('<I', resp, 8)[0]
        errno_val = struct.unpack_from('<i', resp, 12)[0]
        entry_type = struct.unpack_from('<I', resp, 16)[0] if len(resp) >= 20 else 0
        mode = struct.unpack_from('<I', resp, 20)[0] if len(resp) >= 24 else 0
        size = struct.unpack_from('<I', resp, 24)[0] if len(resp) >= 28 else 0
        # Name starts after fixed fields (varies by implementation)
        name_start = 40 if len(resp) > 40 else 28
        name_data = resp[name_start:]
        name = name_data.split(b'\x00')[0].decode('ascii', errors='replace') if name_data else ''
        return name, entry_type, mode, size, errno_val
    return '', 0, 0, 0, -1

def efs2_closedir(fd, dirp):
    """Close EFS directory."""
    data = struct.pack('<i', dirp)
    resp = efs2_cmd(fd, EFS2_DIAG_CLOSEDIR, data)
    if resp and len(resp) >= 8:
        errno_val = struct.unpack_from('<i', resp, 4)[0]
        return errno_val
    return -1

def list_efs_dir(fd, path):
    """List contents of an EFS directory."""
    dirp, errno = efs2_opendir(fd, path)
    if dirp < 0:
        print(f"  FAILED to open dir {path}: dirp={dirp} errno={errno}")
        return []

    entries = []
    seq = 0
    while seq < 500:  # Safety limit
        name, etype, mode, size, errno = efs2_readdir(fd, dirp, seq)
        if errno != 0 or not name:
            break
        entries.append((name, etype, mode, size))
        seq += 1

    efs2_closedir(fd, dirp)
    return entries

def efs2_mkdir(fd, path, mode=0o755):
    """Create EFS directory."""
    data = struct.pack('<H', mode) + path.encode('ascii') + b'\x00'
    resp = efs2_cmd(fd, EFS2_DIAG_MKDIR, data)
    if resp and len(resp) >= 8:
        errno_val = struct.unpack_from('<i', resp, 4)[0]
        return errno_val
    return -1

def write_efs_file(fd, path, content):
    """Write a complete file to EFS. Creates parent directories as needed."""
    # Create parent directories
    parts = path.split('/')
    for i in range(2, len(parts)):
        dirpath = '/'.join(parts[:i])
        if dirpath:
            errno = efs2_mkdir(fd, dirpath)
            # errno -17 (EEXIST) is OK
            if errno not in (0, -17, 17):
                pass  # Ignore mkdir errors, dir may exist

    # Open file (O_CREAT | O_WRONLY | O_TRUNC)
    efs_fd, errno = efs2_open(fd, path, oflag=0x0301, mode=0o644)
    if efs_fd < 0:
        print(f"  FAILED to open {path}: fd={efs_fd} errno={errno}")
        return False

    # Write in chunks (DIAG has ~4KB max payload)
    chunk_size = 1024
    offset = 0
    while offset < len(content):
        chunk = content[offset:offset + chunk_size]
        result_offset, errno = efs2_write(fd, efs_fd, chunk, offset)
        if errno != 0 and errno != -1:
            print(f"  WRITE error at offset {offset}: errno={errno}")
            efs2_close(fd, efs_fd)
            return False
        offset += len(chunk)

    efs2_close(fd, efs_fd)
    return True

def deploy_mcfg(fd, mbn_path):
    """Deploy all EFS files from an MCFG MBN to the modem."""
    try:
        from mbn_mcfg_tools.mbn import Mbn
    except ImportError:
        print("ERROR: mbn_mcfg_tools not installed")
        print("  pip3 install -e /tmp/mbn-mcfg-tools")
        return False

    with open(mbn_path, 'rb') as f:
        m = Mbn(f)
        m.parse()
        mcfg = m._values['mcfg']

    # Deploy NV items
    nv_ids = sorted(mcfg.nv_ids())
    print(f"NV items: {len(nv_ids)} (skipping — use diag_nv.py for NV writes)")

    # Deploy EFS files
    fnames = sorted(mcfg.filenames())
    print(f"EFS files: {len(fnames)}")

    success = 0
    failed = 0
    skipped = 0

    for fn_bytes in fnames:
        items = mcfg.get_file_items(fn_bytes)
        for item in items:
            h = item._header
            attr = h.get('attributes', 0)
            data = h.get('data', b'')

            # Skip delete items (attr 0x40) and empty items
            if attr == 0x40 or not data:
                skipped += 1
                continue

            path = fn_bytes.decode('ascii', errors='replace')
            print(f"  Writing {path} ({len(data)} bytes)...", end='', flush=True)

            if write_efs_file(fd, path, data):
                print(" OK")
                success += 1
            else:
                print(" FAILED")
                failed += 1

            time.sleep(0.1)  # Small delay between writes

    print(f"\nDone: {success} written, {failed} failed, {skipped} skipped")
    return failed == 0

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1

    cmd = sys.argv[1]
    fd = os.open(DIAG_PORT, os.O_RDWR | os.O_NONBLOCK)

    # Drain stale data
    try:
        while True:
            os.read(fd, 4096)
    except (BlockingIOError, OSError):
        pass

    # SPC unlock (required for EFS writes)
    spc_unlock(fd)

    try:
        if cmd == "mkdir":
            path = sys.argv[2]
            errno = efs2_mkdir(fd, path)
            print(f"mkdir {path}: errno={errno}")

        elif cmd == "write":
            path = sys.argv[2]
            local_file = sys.argv[3]
            with open(local_file, 'rb') as f:
                content = f.read()
            result = write_efs_file(fd, path, content)
            print(f"write {path}: {'OK' if result else 'FAILED'}")

        elif cmd == "read":
            path = sys.argv[2]
            content = read_efs_file(fd, path)
            if content is not None:
                print(f"Read {path}: {len(content)} bytes")
                # Try to decode as text
                try:
                    text = content.decode('utf-8')
                    print(text)
                except UnicodeDecodeError:
                    print(f"  Hex: {content.hex()}")
            else:
                print(f"Failed to read {path}")

        elif cmd == "stat":
            path = sys.argv[2]
            mode, size, errno = efs2_stat(fd, path)
            print(f"stat {path}: mode=0o{mode:o} size={size} errno={errno}" if mode is not None else f"stat {path}: errno={errno}")

        elif cmd == "ls":
            path = sys.argv[2] if len(sys.argv) > 2 else "/"
            entries = list_efs_dir(fd, path)
            if entries:
                for name, etype, mode, size in entries:
                    typechar = 'd' if etype == 1 else '-'
                    print(f"  {typechar} {mode:06o} {size:>8} {name}")
            else:
                print(f"  (empty or error)")

        elif cmd == "deploy-mcfg":
            mbn_path = sys.argv[2]
            deploy_mcfg(fd, mbn_path)

        else:
            print(f"Unknown command: {cmd}")
            print(__doc__)
            return 1

    finally:
        os.close(fd)

    return 0

if __name__ == '__main__':
    sys.exit(main())
