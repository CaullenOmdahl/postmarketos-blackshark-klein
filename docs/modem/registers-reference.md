# Registers Reference

This document provides a low-level register reference for the SDX55M modem's MHI
interface, BAR0 layout, state machine, and diagnostic register values. All offsets are
relative to BAR0 unless otherwise noted. The BAR0 base address varies between boots
and must be read from sysfs.

## PCIe Device Identification

| Field | Value | Notes |
|-------|-------|-------|
| Vendor ID | 0x17CB | Qualcomm |
| Device ID | 0x0306 | SDX55M modem |
| Subsystem Vendor | 0x17CB | Qualcomm |
| Subsystem Device | 0x010C | Foxconn SDX55M embedded variant |
| PCIe Domain | 2 | PCIe2 controller at 0x1c10000 |
| Bus Address | 0002:01:00.0 | Assigned during enumeration |
| BAR0 Size | 4 KB | Register MMIO space |
| Link Speed | Gen3 x2 | 16 GT/s aggregate (cold boot) |

### Reading BAR0 Address

```bash
# Read current BAR0 address from sysfs
cat /sys/bus/pci/devices/0002:01:00.0/resource
# First line: start_addr end_addr flags
# Example: 0x64100000 0x64100fff 0x40200

# Read via devmem (if not TrustZone-protected)
devmem2 <BAR0+offset> w
```

Caution: Many registers return 0x00000000 when read via `/dev/mem` due to TrustZone
protection. A zero read does not indicate the actual register value. BAR0 reads return
0xFFFFFFFF if the PCIe link is down.

## BAR0 Register Map

### MHI Core Registers

| Offset | Name | Access | Description |
|--------|------|--------|-------------|
| 0x00 | MHIREGLEN | RO | Register region length |
| 0x04 | MHIVER | RO | MHI version (0x00000100 = v1.0) |
| 0x10 | MHICFG | RO | Configuration (max channels, max event rings) |
| 0x38 | MHICTRL | RW | MHI control register |
| 0x48 | MHISTATUS | RO | MHI status register |
| 0x58 | CCABAP_LOWER | RW | Channel context array base (low 32 bits) |
| 0x5C | CCABAP_UPPER | RW | Channel context array base (high 32 bits) |
| 0x60 | ECABAP_LOWER | RW | Event context array base (low 32 bits) |
| 0x64 | ECABAP_UPPER | RW | Event context array base (high 32 bits) |
| 0x68 | CRCBAP_LOWER | RW | Command ring context base (low 32 bits) |
| 0x6C | CRCBAP_UPPER | RW | Command ring context base (high 32 bits) |

Notes on CCABAP/ECABAP/CRCBAP:
- These registers hold DMA addresses for the channel, event, and command ring arrays
- They may be zeroed during the SBL-to-AMSS transition (intermittent)
- Only writable during RESET/READY states, not during M0
- The SBL patch zeros them before BHI to ensure clean initialization

### BHI Registers (Boot Host Interface)

| Offset | Name | Access | Description |
|--------|------|--------|-------------|
| 0x100 | BHIOFF | RO | BHI register block offset (always 0x100) |
| 0x128 | BHI_EXECENV | RO | Current execution environment |
| 0x130 | BHI_STATUS | RO | BHI operation status |
| 0x134 | BHI_SERIALNU | RO | Serial number (0x87846f72 on this device) |
| 0x138 | BHI_SBLANTIROLLVER | RO | SBL anti-rollback version |
| 0x13C | BHI_NUMSEG | RO | Number of segments (3 for sbl1.mbn) |
| 0x140 | BHI_MSMHWID(0-5) | RO | MSM hardware ID (6 registers) |
| 0x158 | BHI_OEMPKHASH(0-9) | RO | OEM public key hash (10 registers) |
| 0x180 | BHI_IMGADDR_LOW | RW | Image DMA address (low 32 bits) |
| 0x184 | BHI_IMGADDR_HIGH | RW | Image DMA address (high 32 bits) |
| 0x188 | BHI_IMGSIZE | RW | Image size in bytes |
| 0x190 | BHI_IMGTXDB | WO | Image transfer doorbell (write to trigger) |

BHIEOFF = 0x000 on this device, meaning there are no BHIE (BHI Extended) registers.
Firmware download uses basic BHI register-based transfer only.

### BHI_EXECENV Values

| Value | Execution Environment | Description |
|-------|----------------------|-------------|
| 0x00 | PBL | Primary Boot Loader (ROM code) |
| 0x01 | SBL | Secondary Boot Loader |
| 0x02 | AMSS | Advanced Mobile Subscriber Software (modem OS) |
| 0x03 | RDDM | RAM Dump Debug Mode |

### Special Registers

| Offset | Name | Access | Description |
|--------|------|--------|-------------|
| 0xB0 | SOC_RESET_REQ | WO | System reset (reboots ENTIRE system, not modem-only) |

Writing any value to SOC_RESET_REQ triggers a full system reboot. This register
resets the application processor as well as the modem — it is not useful for
modem-only restart.

## MHISTATUS Register (BAR0 + 0x48)

### Bit Layout

```
Bit 0:       READY     (1 = MHI hardware ready)
Bit 1:       Reserved
Bit 2:       SYSERR    (1 = system error detected)
Bits [7:3]:  Reserved
Bits [15:8]: MHISTATE  (hardware state machine)
Bits [31:16]: Reserved
```

### Observed Values

| Raw Value | MHISTATE | SYSERR | READY | Interpretation |
|-----------|----------|--------|-------|----------------|
| 0x00000201 | 0x02 (M0) | No | Yes | Normal operation (M0 active) |
| 0x00000101 | 0x01 (READY) | No | Yes | Hardware ready, pre-M0 |
| 0x00000105 | 0x01 (READY) | Yes | Yes | Ready with system error |
| 0x00000000 | 0x00 | No | No | Hardware not initialized / link down |

### MHISTATE Values

| Value | State | Description |
|-------|-------|-------------|
| 0x00 | RESET | Hardware in reset |
| 0x01 | READY | Hardware ready, rings not started |
| 0x02 | M0 | Active state, full operation |
| 0x03 | M1 | Standby (low power, quick wake) |
| 0x04 | M2 | Sleep (deeper low power) |
| 0x05 | M3 | Suspend (deepest low power) |

## MHI PM (Power Management) State Machine

The kernel MHI driver maintains its own PM state that maps to but is not identical to
the hardware MHISTATE:

```
MHI_PM_DISABLE    = BIT(0)  = 0x01   Driver disabled
MHI_PM_POR        = BIT(1)  = 0x02   Power-on reset
MHI_PM_M0         = BIT(2)  = 0x04   Active (PM=4 is M0, NOT M2)
MHI_PM_M2         = BIT(3)  = 0x08   Sleep
MHI_PM_M3         = BIT(4)  = 0x10   Suspend
MHI_PM_M3_EXIT    = BIT(5)  = 0x20   Exiting M3
MHI_PM_FW_DL_ERR  = BIT(6)  = 0x40   Firmware download error
MHI_PM_SYS_ERR    = BIT(7)  = 0x80   System error detected
```

Doorbell access is valid when: `pm_state & (MHI_PM_M0 | MHI_PM_M2)` is nonzero.

Common pitfall: `MHI_PM_M0 = BIT(2) = 4` and `MHI_PM_M2 = BIT(3) = 8`. These are
bitmask positions, not the hardware state values. PM=4 means M0 (active), not M2.

## Doorbell Registers

Doorbell registers are used to notify the modem of new work items in channel and event
rings. Their offsets change during the SBL-to-AMSS transition:

| Register | SBL Offset | AMSS Offset | Purpose |
|----------|-----------|-------------|---------|
| CHDBOFF | 0x000 | 0x300 | Channel doorbell base |
| ERDBOFF | 0xB00 | 0x700 | Event ring doorbell base |

Individual channel doorbells are at `CHDBOFF + (channel_id * 8)`.
Individual event ring doorbells are at `ERDBOFF + (ring_id * 8)`.

The `mhi-reinit-mmio-on-mission-mode.patch` handles reading the new offsets during
the AMSS transition without performing a full MMIO reinitialization (which would
disrupt the modem).

## SAHARA Protocol Command IDs

For completeness, the SAHARA protocol command identifiers used in MHI channel messages:

| ID | Name | Direction | Used In |
|----|------|-----------|---------|
| 0x01 | HELLO | Modem to Host | Mode 0 and Mode 2 |
| 0x02 | HELLO_RESPONSE | Host to Modem | Mode 0 and Mode 2 |
| 0x03 | READ_DATA | Modem to Host | Mode 0 (firmware) |
| 0x04 | END_IMAGE_TX | Modem to Host | Mode 0 (firmware) |
| 0x05 | DONE | Host to Modem | Mode 0 (firmware) |
| 0x06 | DONE_RESP | Modem to Host | Mode 0 (firmware) |
| 0x07 | RESET | Host to Modem | Mode 2 (EFS dump complete) |
| 0x08 | RESET_RESP | Modem to Host | Mode 2 (EFS dump complete) |
| 0x09 | MEMORY_DEBUG | Modem to Host | Mode 2 (EFS dump table) |
| 0x0A | MEMORY_READ | Host to Modem | Mode 2 (request dump region) |
| 0x12 | READ_DATA64 | Modem to Host | Mode 0 (64-bit addresses) |

## SAHARA Image ID Table

| ID | Firmware File | Approx. Size | Notes |
|----|--------------|------|-------|
| 6 | apps.mbn | 2.6 MB | Apps processor firmware |
| 8 | qdsp6sw.mbn | 77 MB | Main MPSS firmware (largest) |
| 9 | mdmddr (raw) | varies | DDR training data (block device on stock) |
| 16 | efs1.bin | 8 MB | EFS partition 1 (mdm1m9kefs1/sdf7) |
| 17 | efs2.bin | 8 MB | EFS partition 2 (mdm1m9kefs2/sdf8) |
| 20 | efs3.bin | 8 MB | EFS partition 3 (mdm1m9kefs3/sdf6) |
| 23 | aop.mbn | ~200 KB | Always-On Processor |
| 25 | tz.mbn | ~2 MB | TrustZone |
| 29 | acdb.mbn | ~1 MB | Audio calibration database |
| 33 | hyp.mbn | ~500 KB | Hypervisor |
| 34 | mdmddr.mbn | ~200 KB | DDR training (file-based) |
| 36 | multi_image_qti.mbn | ~1 KB | QTI multi-image metadata |
| 37 | multi_image.mbn | ~1 KB | Multi-image metadata |
| 38 | xbl_cfg.elf | varies | XBL configuration |
| 40 | apdp.mbn | ~1 KB | Application debug policy |
| 41 | devcfg.mbn | ~100 KB | Device configuration |
| 42 | sec.elf | ~1 KB | Security firmware |

## MHI BHI Error Codes

Error codes observed in BHI_STATUS during firmware upload:

| Code | Meaning | Root Cause |
|------|---------|------------|
| 0xef120700 | DMA address outside inbound window | SMMU disabled or identity-mapped |
| 0xef120200 | Same (alternative code) | SMMU identity without reserved region |
| 0x00000000 | Success / no error | Normal operation |

## MSI Vector Assignment

| Vector | Purpose | Status |
|--------|---------|--------|
| 0 | BHI (Boot Host Interface) | Working (fires once at PBL-to-SBL) |
| 1 | Event Ring 1 (DATA) | Never fires (polling workaround) |
| 2 | Event Ring 2 (SW_DATA) | Never fires (polling workaround) |
| 3 | Event Ring 3 (SW_DATA) | Never fires (polling workaround) |
| 4 | Event Ring 4 (HW) | Never fires (polling workaround) |
| 5 | Event Ring 5 (HW) | Never fires (polling workaround) |

The MSI delivery failure is specific to this embedded SDX55M hardware and is worked
around by the `mhi-event-ring-polling.patch` (5ms polling interval). Stock Android
uses a platform-level MSI controller (`qcom,pci-msi` at 0x17a10040) with 32 GIC-wired
SPIs (832-863), which may handle MSI differently from the mainline DesignWare PCIe
controller implementation.
