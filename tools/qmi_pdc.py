#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2025-2026 Caullen Omdahl
"""QMI PDC config loader via /dev/wwan0qmi0 (QMUX protocol).
Bypasses QRTR AF socket issues by using the MHI QMI wwan device directly."""

import struct
import sys
import hashlib
import time
import os
import select

DEV = '/dev/wwan0qmi0'

# QMI service IDs
QMI_CTL = 0x00
QMI_PDC = 0x24

# QMI PDC message IDs
PDC_REGISTER = 0x0020
PDC_LIST_CONFIGS = 0x0024
PDC_LOAD_CONFIG = 0x0026
PDC_SET_SELECTED = 0x0023
PDC_ACTIVATE_CONFIG = 0x0027

CHUNK_SIZE = 900

class QmuxClient:
    def __init__(self, dev_path=DEV):
        self.fd = os.open(dev_path, os.O_RDWR)
        self.ctl_txn = 1
        self.svc_txn = 1
        self.clients = {}  # service_type -> client_id

    def close(self):
        for svc, cid in self.clients.items():
            self._release_cid(svc, cid)
        os.close(self.fd)

    def _build_qmux(self, svc_type, client_id, qmi_flags, txn_id, msg_id, tlvs_data):
        """Build a QMUX message."""
        # QMI SDU
        if svc_type == QMI_CTL:
            # CTL uses 1-byte txn_id
            sdu = struct.pack('<BBhh', qmi_flags, txn_id & 0xFF, msg_id, len(tlvs_data))
        else:
            # Other services use 2-byte txn_id
            sdu = struct.pack('<BHhh', qmi_flags, txn_id, msg_id, len(tlvs_data))
        sdu += tlvs_data

        # QMUX header: IF_TYPE(1) + LENGTH(2) + CTRL_FLAGS(1) + SVC_TYPE(1) + CLIENT_ID(1)
        qmux_len = 1 + 1 + len(sdu)  # ctrl_flags + svc_type + client_id + sdu
        header = struct.pack('<BHBBb', 0x01, len(sdu) + 3, 0x00, svc_type, client_id)
        return header + sdu

    def _make_tlvs(self, tlv_list):
        """Build TLV data from list of (type, data) tuples."""
        result = b''
        for tlv_type, tlv_data in tlv_list:
            result += struct.pack('<Bh', tlv_type, len(tlv_data)) + tlv_data
        return result

    def _send(self, data):
        os.write(self.fd, data)

    def _recv(self, timeout=5.0):
        """Receive a QMUX message with timeout."""
        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r:
            return None
        data = os.read(self.fd, 4096)
        return data

    def _parse_qmux(self, data):
        """Parse QMUX response. Returns (svc_type, client_id, qmi_flags, txn_id, msg_id, msg_len, tlvs_raw)."""
        if not data or len(data) < 7:
            return None
        if_type = data[0]
        if if_type != 0x01:
            return None
        length = struct.unpack('<H', data[1:3])[0]
        ctrl_flags = data[3]
        svc_type = data[4]
        client_id = data[5]

        sdu = data[6:]
        if svc_type == QMI_CTL:
            if len(sdu) < 5:
                return None
            qmi_flags, txn_id, msg_id, msg_len = struct.unpack('<BBhh', sdu[:6])
            tlvs_raw = sdu[6:6+msg_len]
        else:
            if len(sdu) < 6:
                return None
            qmi_flags, txn_id, msg_id, msg_len = struct.unpack('<BHhh', sdu[:6])
            tlvs_raw = sdu[6:6+msg_len]

        return (svc_type, client_id, qmi_flags, txn_id, msg_id, msg_len, tlvs_raw)

    def _parse_tlvs(self, raw):
        """Parse TLV data into dict {type: data}."""
        tlvs = {}
        pos = 0
        while pos + 3 <= len(raw):
            t = raw[pos]
            l = struct.unpack('<h', raw[pos+1:pos+3])[0]
            tlvs[t] = raw[pos+3:pos+3+l]
            pos += 3 + l
        return tlvs

    def _check_result(self, tlvs):
        """Check TLV 0x02 for QMI result. Returns (result, error)."""
        if 0x02 in tlvs and len(tlvs[0x02]) >= 4:
            result, error = struct.unpack('<HH', tlvs[0x02][:4])
            return result, error
        return 0, 0

    def _alloc_cid(self, svc_type):
        """Allocate a client ID for a service via QMI CTL."""
        tlvs_data = self._make_tlvs([(0x01, struct.pack('<B', svc_type))])
        msg = self._build_qmux(QMI_CTL, 0, 0x00, self.ctl_txn, 0x0022, tlvs_data)
        self.ctl_txn += 1

        self._send(msg)

        # Wait for response
        for _ in range(10):
            resp = self._recv(timeout=3.0)
            if resp is None:
                continue
            parsed = self._parse_qmux(resp)
            if parsed is None:
                continue
            svc, cid, flags, txn, mid, mlen, raw = parsed
            if svc == QMI_CTL and mid == 0x0022:
                tlvs = self._parse_tlvs(raw)
                result, error = self._check_result(tlvs)
                if result != 0:
                    print(f"  CID alloc error: result={result} error={error}")
                    return -1
                if 0x01 in tlvs and len(tlvs[0x01]) >= 2:
                    alloc_svc = tlvs[0x01][0]
                    alloc_cid = tlvs[0x01][1]
                    print(f"  Allocated CID {alloc_cid} for service {alloc_svc}")
                    return alloc_cid
        print("  CID alloc: no response")
        return -1

    def _release_cid(self, svc_type, client_id):
        """Release a client ID."""
        tlvs_data = self._make_tlvs([(0x01, struct.pack('<BB', svc_type, client_id))])
        msg = self._build_qmux(QMI_CTL, 0, 0x00, self.ctl_txn, 0x0023, tlvs_data)
        self.ctl_txn += 1
        self._send(msg)
        self._recv(timeout=1.0)  # don't care about response

    def get_pdc_client(self):
        """Get or allocate a PDC client ID."""
        if QMI_PDC not in self.clients:
            cid = self._alloc_cid(QMI_PDC)
            if cid < 0:
                return -1
            self.clients[QMI_PDC] = cid
        return self.clients[QMI_PDC]

    def pdc_request(self, msg_id, tlv_list, timeout=5.0):
        """Send a PDC request and wait for response + optional indication."""
        cid = self.get_pdc_client()
        if cid < 0:
            return None, None

        tlvs_data = self._make_tlvs(tlv_list)
        msg = self._build_qmux(QMI_PDC, cid, 0x00, self.svc_txn, msg_id, tlvs_data)
        self.svc_txn += 1

        self._send(msg)

        response = None
        indication = None

        for _ in range(10):
            resp = self._recv(timeout=timeout)
            if resp is None:
                break
            parsed = self._parse_qmux(resp)
            if parsed is None:
                continue
            svc, rcid, flags, txn, mid, mlen, raw = parsed
            if svc != QMI_PDC:
                continue
            tlvs = self._parse_tlvs(raw)

            if flags == 0x02 and mid == msg_id:  # response
                result, error = self._check_result(tlvs)
                response = (result, error, tlvs)
                if indication:
                    break
            elif flags == 0x04 and mid == msg_id:  # indication
                indication = tlvs
                if response:
                    break

        return response, indication


def pdc_list(client, config_type):
    """List PDC configs."""
    tlvs = [
        (0x01, struct.pack('<I', config_type)),
        (0x10, struct.pack('<I', 400)),
    ]
    resp, ind = client.pdc_request(PDC_LIST_CONFIGS, tlvs, timeout=3.0)

    if resp is None:
        print("  LIST: no response")
        return 0

    result, error, rtlvs = resp
    if result != 0:
        print(f"  LIST error: result={result} error={error}")
        return -1

    print(f"  LIST OK (sync)")
    if ind and 0x11 in ind:
        count = ind[0x11][0]
        print(f"  Configs found: {count}")
        if count > 0 and len(ind[0x11]) > 5:
            id_len = ind[0x11][5]
            config_id = ind[0x11][6:6+id_len]
            print(f"  First config ID: {config_id.hex()}")
        return count
    else:
        print("  No indication (0 configs)")
        return 0


def pdc_load(client, config_type, config_id, file_data):
    """Load MCFG config."""
    file_size = len(file_data)
    offset = 0
    frame = 0

    while offset < file_size:
        chunk_size = min(CHUNK_SIZE, file_size - offset)
        chunk = file_data[offset:offset+chunk_size]

        config_data = struct.pack('<I', config_type)
        config_data += struct.pack('B', len(config_id)) + config_id
        config_data += struct.pack('<I', file_size)
        config_data += struct.pack('<H', chunk_size) + chunk

        tlvs = [
            (0x01, config_data),
            (0x10, struct.pack('<I', frame + 1)),
        ]

        is_last = (offset + chunk_size >= file_size)
        if frame == 0 or is_last or frame % 20 == 0:
            print(f"  Frame {frame}: {offset}/{file_size}")

        resp, ind = client.pdc_request(
            PDC_LOAD_CONFIG, tlvs,
            timeout=2.0 if not is_last else 5.0
        )

        if resp is None:
            print(f"  Frame {frame}: no response")
            return -1

        result, error, rtlvs = resp
        if result != 0:
            print(f"  Frame {frame} error: result={result} error={error}")
            return -1

        if ind and 0x01 in ind:
            ierr = struct.unpack('<H', ind[0x01][:2])[0]
            if ierr != 0:
                print(f"  Frame {frame} indication error: {ierr}")
                return -1

        offset += chunk_size
        frame += 1
        time.sleep(0.05)

    print(f"  Upload complete ({frame} frames)")
    return 0


def pdc_set_selected(client, config_type, config_id):
    """Set selected config."""
    sel_data = struct.pack('<I', config_type)
    sel_data += struct.pack('B', len(config_id)) + config_id

    tlvs = [
        (0x01, sel_data),
        (0x10, struct.pack('<I', 500)),
        (0x11, struct.pack('<I', 0)),    # subscription 0
        (0x12, struct.pack('<I', 1)),    # slot 1
    ]
    resp, ind = client.pdc_request(PDC_SET_SELECTED, tlvs, timeout=5.0)

    if resp is None:
        print("  SET_SELECTED: no response")
        return -1

    result, error, _ = resp
    if result != 0:
        print(f"  SET_SELECTED error: result={result} error={error}")
        return -1

    print("  Config selected OK")
    return 0


def pdc_activate(client, config_type):
    """Activate config."""
    tlvs = [
        (0x01, struct.pack('<I', config_type)),
        (0x10, struct.pack('<I', 600)),
    ]
    resp, ind = client.pdc_request(PDC_ACTIVATE_CONFIG, tlvs, timeout=10.0)

    if resp:
        result, error, _ = resp
        if result != 0:
            print(f"  ACTIVATE error: result={result} error={error}")
            return -1
        print("  ACTIVATE sync OK")

    if ind and 0x01 in ind:
        ierr = struct.unpack('<H', ind[0x01][:2])[0]
        if ierr != 0:
            print(f"  ACTIVATE indication error: {ierr}")
            return -1
        print("  ACTIVATE indication OK")

    if not resp and not ind:
        print("  ACTIVATE: no response (modem may have restarted)")
        return 1

    return 0


def main():
    if len(sys.argv) < 2:
        print("Usage: qmi_pdc.py <command> [args...]")
        print("  list [type]          - List PDC configs (0=hw, 1=sw)")
        print("  load <type> <file>   - Load MCFG config")
        print("  activate <type>      - Activate config")
        print("  full <hw.mbn> <sw.mbn> - Load+select+activate both")
        sys.exit(1)

    client = QmuxClient()
    cmd = sys.argv[1]

    try:
        if cmd == 'list':
            config_type = int(sys.argv[2]) if len(sys.argv) > 2 else 0
            print(f"\n=== Listing {'HW' if config_type == 0 else 'SW'} configs ===")
            pdc_list(client, config_type)

        elif cmd == 'load':
            config_type = int(sys.argv[2])
            path = sys.argv[3]
            with open(path, 'rb') as f:
                file_data = f.read()
            config_id = hashlib.sha1(file_data).digest()
            print(f"File: {path} ({len(file_data)} bytes)")
            print(f"SHA1: {config_id.hex()}")

            print("\n=== Loading ===")
            ret = pdc_load(client, config_type, config_id, file_data)
            if ret == 0:
                print("\n=== SET_SELECTED ===")
                pdc_set_selected(client, config_type, config_id)

        elif cmd == 'activate':
            config_type = int(sys.argv[2])
            print(f"\n=== ACTIVATE {'HW' if config_type == 0 else 'SW'} ===")
            pdc_activate(client, config_type)

        elif cmd == 'full':
            hw_path = sys.argv[2]
            sw_path = sys.argv[3]

            for label, ctype, path in [('SW', 1, sw_path), ('HW', 0, hw_path)]:
                with open(path, 'rb') as f:
                    file_data = f.read()
                config_id = hashlib.sha1(file_data).digest()
                print(f"\n{'='*40}")
                print(f"{label}: {path} ({len(file_data)} bytes)")
                print(f"SHA1: {config_id.hex()}")

                existing = pdc_list(client, ctype)
                if existing and existing > 0:
                    print(f"  {label} already loaded, skipping upload")
                else:
                    ret = pdc_load(client, ctype, config_id, file_data)
                    if ret != 0:
                        print(f"  {label} LOAD FAILED")
                        continue

                print(f"\n=== SET_SELECTED {label} ===")
                pdc_set_selected(client, ctype, config_id)

                print(f"\n=== ACTIVATE {label} ===")
                ret = pdc_activate(client, ctype)
                if ret != 0 and label == 'HW':
                    print("  HW ACTIVATE may trigger modem restart")

    finally:
        client.close()


if __name__ == '__main__':
    main()
