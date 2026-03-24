# EFS Architecture

The SDX55M modem stores its persistent state — IMEI, RF calibration data, carrier
configuration, NV (Non-Volatile) items, and MCFG activation state — in EFS (Embedded
File System) partitions. Because the SDX55M has no independent flash storage, these
partitions reside on the host's UFS storage and are served to the modem over MHI channels
during boot and at periodic runtime intervals.

## Partitions

Three EFS partitions exist on the UFS storage:

| Partition | UFS Device | Size | IMGEFS Magic | Contents |
|-----------|-----------|------|--------------|----------|
| mdm1m9kefs1 | sdf7 | 8 MB | IMGEFS1 at offset 0x28 | Primary NV database, IMEI, RF cal |
| mdm1m9kefs2 | sdf8 | 8 MB | IMGEFS2 at offset 0x28 | Backup/mirror of efs1 |
| mdm1m9kefs3 | sdf6 | 8 MB | (none) | Extended NV items, carrier config |

These partitions are distinct from `modemst1` and `modemst2`, which belong to the internal
SoC modem (unused on this device and zeroed out). The naming can be confusing:

- `mdm1m9kefs*` = external SDX55M modem EFS (the partitions that matter)
- `modemst*` = internal SoC modem (irrelevant, all zeros)

## EFS Serving During Boot

During the cold-boot SAHARA sequence, the modem SBL requests all three EFS partitions as
images 16, 17, and 20 (see [sahara-protocol.md](sahara-protocol.md)). The host must serve
the full 8 MB partition images. The modem SBL validates the EFS data during load:

- **512-byte dummy files cause a fatal crash**: If the EFS images are placeholder files
  rather than real 8 MB partition dumps, the modem crashes approximately 164 seconds into
  boot during SBL EFS validation.
- **Corrupted EFS causes QRTR death**: If EFS data is corrupted (e.g., by the EFS writeback
  bug described below), the modem AMSS crashes with a NULL pointer dereference in
  `rf_wcdma_nv.c` during NV database initialization.
- **Mismatched EFS1/EFS2**: The modem expects efs1 and efs2 to be consistent (primary and
  backup). A mismatch can cause unpredictable behavior.

## Runtime EFS Synchronization

After reaching AMSS, the modem periodically syncs its EFS state back to the host via the
SAHARA Memory Debug protocol on MHI channels 10 and 11. This occurs approximately every
2 minutes. The protocol is described in detail in [sahara-protocol.md](sahara-protocol.md).

The sync dumps approximately 2 MB of EFS data from modem memory. The IMGEFS magic at
offset 0x28 in the dump data identifies which partition it corresponds to.

### EFS Writeback: Disabled

EFS writeback (writing SAHARA dump data back to the UFS partitions) is **disabled** in
the current driver configuration (`efs_writeback=false`).

The writeback feature was enabled in earlier versions and caused catastrophic EFS
corruption. The SAHARA dump is approximately 2 MB, but the EFS partitions are 8 MB.
The writeback code opened the partition file with `O_WRONLY` (no truncation) and wrote
the 2 MB dump at offset 0, leaving the remaining 6 MB of the original partition intact
but creating an inconsistent image. This destroyed factory RF calibration data stored
beyond the 2 MB boundary.

The corruption manifested as:
- QRTR service death (`rf_wcdma_nv.c` NULL pointer crash)
- MCFG activation state loss
- IMEI becoming unreadable
- DMS reporting empty band capabilities

Recovery required restoring EFS partitions from backup images captured while stock Android
had the modem in a working state.

### Stock Android EFS Management

Stock Android handles EFS differently:

- The `rmt_storage` service (class core, root, shutdown-critical, ioprio rt 0) manages
  EFS writeback to the raw block devices
- The `ks` daemon handles SAHARA EFS sync on `/dev/mhi_pipe_10`
- Stock serves EFS directly from block devices, not files
- Stock EFS writeback is reliable because `rmt_storage` properly manages the full
  8 MB partition images with correct write semantics

## DIAG NV Operations

NV (Non-Volatile) items can be read and written via the DIAG protocol (HDLC-framed
commands on MHI channel 4/5). The DIAG interface provides the only host-accessible path
to modem NV storage.

### SPC Unlock Requirement

Before writing NV items, the DIAG interface must be unlocked with the SPC (Service
Programming Code). The default SPC is `000000` (six ASCII zero characters):

```
Command: DIAG_SPC_F (0x41)
Payload: 6 bytes ASCII "000000"
Response: status=1 (OK) or status=0 (BAD_SPC)
```

Without SPC unlock, NV writes return cmd=0x13 (BAD_SPC_MODE).

### NV Read/Write Commands

| Command | ID | Description |
|---------|----|-------------|
| NV_READ_F | 0x26 | Read NV item by ID |
| NV_WRITE_F | 0x27 | Write NV item by ID |
| DIAG_SPC_F | 0x41 | SPC unlock |

NV items are identified by a 16-bit item number. The payload format is:
`[cmd_id (1 byte)] [nv_item (2 bytes LE)] [data (128 bytes)]`

### Write-Protected NV Items

Several critical NV items are firmware-write-only. The modem firmware rejects host writes
regardless of SPC unlock status:

| NV Item | Name | Status | Notes |
|---------|------|--------|-------|
| 441 | band_pref | BAD_SECURITY (status=6) | Band preference bitmask |
| 946 | mode_pref | Accepts write, no effect | Network mode preference |

NV 441 is the key item that controls band capabilities reported by DMS. It can only be
written by the modem firmware during HW MCFG activation. Host attempts always fail with
status=6 (BAD_SECURITY), even after SPC unlock and in FTM (Factory Test Mode).

NV 946 accepts write commands (status=0) but the written data reads back as all zeros
and has no observable effect on modem behavior.

### IMEI NV Item

NV item 550 stores the device IMEI. On this device, the IMEI becomes inactive (reads
back as empty) after each reboot. It must be re-written via DIAG on every boot:

```
NV item: 550
Format: BCD-encoded IMEI (9 bytes in 128-byte NV payload)
Tool: diag_nv.py imei-write <IMEI>
```

### DIAG Subsystem Dispatch

DIAG subsystem dispatch (command 0x4B), which provides access to advanced diagnostic
functions like EFS2 operations, WCDMA diagnostics, and NAS control, is entirely disabled
on this firmware. All subsystem dispatch commands return either 0x13 (BAD_MODE) or
0x15 (BAD_CMD).

This means:
- EFS2 filesystem operations via DIAG are not available
- WCDMA and NAS diagnostic commands cannot be issued
- Factory mode NV provisioning via subsystem dispatch is blocked

### DIAG Protocol Framing

DIAG uses HDLC framing:

| Component | Description |
|-----------|-------------|
| Frame delimiter | 0x7E at start and end |
| Escape byte | 0x7D, followed by XOR 0x20 of escaped byte |
| CRC | CRC-16/CCITT, appended before trailing 0x7E |
| Transport | MHI channel 4 (TX) and 5 (RX) |

## EFS Backup and Recovery

Given the fragility of EFS data and the inability to restore it from the modem side,
maintaining EFS backups is critical.

### Backup Procedure

```bash
# Read EFS partitions from UFS
dd if=/dev/disk/by-partlabel/mdm1m9kefs1 of=efs1_backup.img bs=1M
dd if=/dev/disk/by-partlabel/mdm1m9kefs2 of=efs2_backup.img bs=1M
dd if=/dev/disk/by-partlabel/mdm1m9kefs3 of=efs3_backup.img bs=1M
```

### Restore Procedure

```bash
# Write EFS backups to UFS partitions
dd if=efs1_backup.img of=/dev/disk/by-partlabel/mdm1m9kefs1 bs=1M
dd if=efs2_backup.img of=/dev/disk/by-partlabel/mdm1m9kefs2 bs=1M
dd if=efs3_backup.img of=/dev/disk/by-partlabel/mdm1m9kefs3 bs=1M
sync
# Reboot for changes to take effect
```

### Validating EFS Images

A valid EFS image can be identified by:
- Size: exactly 8,388,608 bytes (8 MB)
- IMGEFS magic at offset 0x28: `IMGEFS1` for efs1, `IMGEFS2` for efs2
- efs1 and efs2 should have different content (primary vs backup)
- All three EFS partitions should have different SHA-256 hashes

If all three partitions have identical hashes, the EFS data is corrupted (likely from
the writeback bug).
