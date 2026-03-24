# SAHARA Protocol

The SAHARA protocol is used by Qualcomm modems for firmware download and EFS (Embedded
File System) synchronization. On the SDX55M, SAHARA runs over MHI (Modem Host Interface)
channels on PCIe. The host is responsible for responding to modem requests — the modem
drives the protocol in all cases.

This document covers both the cold-boot firmware download and the runtime EFS dump cycle.

## Protocol Overview

SAHARA is a request-response protocol. The modem always initiates communication with a
HELLO message. The host responds and then waits for commands. There are two distinct modes:

- **Mode 0 (Image Transfer)**: Modem requests firmware images during boot. Used in SBL.
- **Mode 2 (Memory Debug)**: Modem offers memory dump data during runtime. Used for EFS sync.

The protocol is stateful: each session begins with HELLO and ends with either DONE_RESP
(successful completion) or RESET/RESET_RESP (session termination).

## Message Types

| ID | Name | Direction | Description |
|----|------|-----------|-------------|
| 0x01 | HELLO | Modem to Host | Session handshake (contains mode, version) |
| 0x02 | HELLO_RESPONSE | Host to Modem | Acknowledge HELLO, echo mode back |
| 0x03 | READ_DATA | Modem to Host | Request firmware chunk (image_id, offset, length) |
| 0x04 | END_IMAGE_TX | Modem to Host | Image transfer complete (status=0 is success) |
| 0x05 | DONE | Host to Modem | Acknowledge END_IMAGE_TX |
| 0x06 | DONE_RESP | Modem to Host | All images in this session complete |
| 0x07 | RESET | Host to Modem | Reset/terminate session |
| 0x08 | RESET_RESP | Modem to Host | Acknowledge reset |
| 0x09 | MEMORY_DEBUG | Modem to Host | EFS dump table (mode=2 only) |
| 0x0A | MEMORY_READ | Host to Modem | Request specific memory region (mode=2 only) |
| 0x12 | READ_DATA64 | Modem to Host | 64-bit variant of READ_DATA |

## Cold Boot Firmware Download (Mode 0)

During cold boot, the modem SBL (Secondary Boot Loader) requests firmware images through
a series of mini-sessions. Each image is its own HELLO/DONE cycle:

```
For each image:
  Modem: HELLO (mode=0, version=2)
  Host:  HELLO_RESPONSE (mode=0)
  Modem: READ_DATA (image_id, offset=0, length=N)
  Host:  [raw firmware bytes]
  Modem: READ_DATA (image_id, offset=N, length=M)  (if image > 1 chunk)
  Host:  [raw firmware bytes]
  ...
  Modem: END_IMAGE_TX (status=0)
  Host:  DONE
  Modem: DONE_RESP
  (next image begins with new HELLO)
```

### Boot Image Order

The SDX55M loads 15 images in 15 separate mini-sessions during cold boot. The order is
fixed by the modem SBL and is consistent across boots:

| Order | Image ID | Filename | Size | Notes |
|-------|----------|----------|------|-------|
| 1 | 37 | multi_image.mbn | ~1 KB | Multi-image metadata |
| 2 | 34 | mdmddr.mbn | ~200 KB | DDR training data |
| 3 | 40 | apdp.mbn | ~1 KB | Debug policy |
| 4 | 36 | multi_image_qti.mbn | ~1 KB | QTI multi-image metadata |
| 5 | 41 | devcfg.mbn | ~100 KB | Device configuration |
| 6 | 25 | tz.mbn | ~2 MB | TrustZone firmware |
| 7 | 33 | hyp.mbn | ~500 KB | Hypervisor firmware |
| 8 | 42 | sec.elf | ~1 KB | Security firmware |
| 9 | 23 | aop.mbn | ~200 KB | Always-On Processor firmware |
| 10 | 16 | efs1.bin | 8 MB | EFS partition 1 (mdm1m9kefs1) |
| 11 | 17 | efs2.bin | 8 MB | EFS partition 2 (mdm1m9kefs2) |
| 12 | 20 | efs3.bin | 8 MB | EFS partition 3 (mdm1m9kefs3) |
| 13 | 29 | acdb.mbn | ~1 MB | Audio calibration database |
| 14 | 8 | qdsp6sw.mbn | 77 MB | Main modem MPSS firmware |
| 15 | 6 | apps.mbn | 2.6 MB | Apps processor firmware |

Total cold boot SAHARA time is approximately 17 seconds.

### Image ID Reference Table

| ID | Filename | Description |
|----|----------|-------------|
| 6 | apps.mbn | Apps processor firmware |
| 8 | qdsp6sw.mbn | Main modem MPSS firmware (largest, 77 MB) |
| 9 | mdmddr (raw) | DDR training (via `-u` flag on stock) |
| 16 | efs1.bin | EFS partition 1 image (8 MB) |
| 17 | efs2.bin | EFS partition 2 image (8 MB) |
| 20 | efs3.bin | EFS partition 3 image (8 MB) |
| 23 | aop.mbn | Always-On Processor firmware |
| 25 | tz.mbn | TrustZone firmware |
| 29 | acdb.mbn | Audio calibration database |
| 33 | hyp.mbn | Hypervisor firmware |
| 34 | mdmddr.mbn | DDR training data (file-based) |
| 36 | multi_image_qti.mbn | QTI multi-image metadata |
| 37 | multi_image.mbn | Multi-image metadata |
| 38 | xbl_cfg.elf | XBL configuration |
| 40 | apdp.mbn | Application debug policy |
| 41 | devcfg.mbn | Device configuration |
| 42 | sec.elf | Security firmware |

Image IDs are defined in the modem's `libmdmimgload.so` (sahara_map_arr[]).

## Runtime EFS Dump Handling (Mode 2)

After AMSS boot completes, the modem periodically offers EFS dump data through MHI
channels 10 and 11 (the EFS SAHARA channels). This is a separate protocol flow from the
cold-boot firmware download, using mode=2 (Memory Debug) instead of mode=0.

### Dump Cycle Protocol

```
Modem: HELLO (mode=2)
Host:  HELLO_RESPONSE (mode=2)
Modem: MEMORY_DEBUG (dump table: array of {address, length, description, filename})
Host:  MEMORY_READ (table address, table length)   -- request dump table data
Modem: [raw dump table data]
Host:  MEMORY_READ (region1 address, region1 length) -- request first region
Modem: [raw region1 data]
Host:  MEMORY_READ (region2 address, region2 length) -- request second region
Modem: [raw region2 data]
...
Host:  RESET (cmd 0x07)                              -- signal dump complete
Modem: RESET_RESP
(modem resumes normal operation, next dump cycle in ~2 minutes)
```

### Critical Timing Requirements

The modem enforces strict timeout behavior during EFS dump cycles:

- **Without MEMORY_READ response**: Modem times out approximately 38 seconds after
  sending MEMORY_DEBUG and crashes.
- **Without RESET after completed dump**: Modem times out approximately 26 seconds
  after the last MEMORY_READ and crashes via PS_HOLD warm reset.
- **With proper MEMORY_READ + RESET**: Modem resumes normally. Next dump cycle
  begins approximately 2 minutes later.

These timeouts are non-negotiable. Failure to complete the protocol causes a modem crash
that triggers a PS_HOLD warm reset, which in turn causes PCIe link loss.

### IMGEFS Magic Identifier

Both UFS partition images and SAHARA dump data contain an IMGEFS magic string at byte
offset 0x28. The magic identifies which EFS partition the data belongs to:

- `IMGEFS1` at offset 0x28 = EFS partition 1 (mdm1m9kefs1)
- `IMGEFS2` at offset 0x28 = EFS partition 2 (mdm1m9kefs2)

The SAHARA driver uses this magic to determine which partition to write back to when
EFS writeback is enabled (currently disabled due to corruption risk).

### Declining Dumps

It is possible to decline EFS dumps by responding with mode=0 to a mode=2 HELLO. The
modem accepts this and does not offer a dump. This was the approach used before the EFS
dump handler was implemented (the "pre-checkpoint" approach). However, this prevents the
modem from syncing its EFS state, which may cause issues over extended operation.

## The mhi_sahara_sdx55m.c Kernel Driver

The SAHARA protocol handler is implemented as a standalone MHI channel driver:
`mhi_sahara_sdx55m.c`. This is a kernel module (built-in in the current configuration)
that handles both cold-boot firmware download and runtime EFS dump synchronization.

### Architecture

```
mhi_pci_generic (PCIe probe, BHI load of sbl1.mbn)
  |
  +-- mhi_sahara_sdx55m (MHI channel "SAHARA", ch 2/3)
       |
       +-- Firmware download workqueue
       |     Request firmware via firmware_request_nowarn()
       |     Path: /lib/firmware/qcom/sdx55m/
       |     Retry: 1s interval, max 30 retries (firmware on rootfs, not initramfs)
       |
       +-- EFS dump workqueue (MHI ch 10/11)
             Parse MEMORY_DEBUG table
             MEMORY_READ each region
             Send SAHARA_RESET after all regions read
             Writeback to UFS: DISABLED (efs_writeback=false)
```

### Key Design Decisions

1. **Adapted from qaic/sahara.c**: The driver was adapted from the Qualcomm AI Cloud
   accelerator's SAHARA implementation, modified for MHI channel transport instead of
   direct PCIe BAR access.

2. **Firmware retry mechanism**: During early boot, the rootfs (containing firmware files)
   is not yet mounted when the modem first requests images. The driver saves pending
   requests and retries every 1 second, up to 30 times.

3. **EFS writeback disabled**: The writeback feature was disabled after it was discovered
   to corrupt EFS partitions. The SAHARA dump data is approximately 2 MB, but EFS
   partitions are 8 MB. Writing the 2 MB dump at offset 0 of an 8 MB partition image
   destroyed factory RF calibration data. See [efs-architecture.md](efs-architecture.md).

4. **SAHARA RESET is fatal for firmware sessions**: During cold-boot firmware download
   (mode=0), sending RESET kills the SAHARA session permanently. The modem SBL allows
   only one SAHARA session per boot. RESET must only be sent after EFS dumps (mode=2),
   never after firmware transfer.

### Module Parameters

- `efs_writeback` (bool, default: false) — Enable EFS writeback to UFS partitions after
  SAHARA dumps. Disabled by default to prevent EFS corruption.

## Stock Android Comparison

Stock Android handles SAHARA through the `ks` userspace daemon:

```
/vendor/bin/ks -p /dev/mhi_pipe_2 -f /vendor/firmware_mnt/image/sdx55m/ -n
```

Key differences from the mainline kernel driver approach:

- Stock `ks` runs in userspace, accessing MHI channels via `/dev/mhi_pipe_*` character devices
- The `-n` flag means "no reset" — stock does NOT send SAHARA_RESET after firmware sessions
- Stock EFS sync also runs through `ks` on a separate MHI pipe (ch 10)
- Stock serves EFS from raw block devices (`/dev/block/bootdevice/by-name/`), not files
- The mainline driver handles everything in kernel space via MHI channel callbacks
