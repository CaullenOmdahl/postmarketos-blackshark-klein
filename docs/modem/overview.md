# SDX55M Modem Overview

The Black Shark 3 (klein) uses a Qualcomm SDX55M (Snapdragon X55) as an external modem
on a separate die, connected to the application processor via PCIe. This is fundamentally
different from most Qualcomm phones, where the modem is an integrated subsystem loaded
via PIL/PAS remoteproc. On klein, the Linux host is responsible for the entire modem boot
sequence: loading firmware over PCIe, serving EFS partition images, and managing the modem
lifecycle through GPIO signaling and MHI channels.

This document provides an architectural overview. Detailed subsystem documentation is
linked throughout.

## Hardware Architecture

```
SM8250 (Kryo 585 AP)                SDX55M (External Die, Soldered)
+----------------------------+      +----------------------------+
| PCIe2 Controller           |      | Hexagon MPSS (modem DSP)   |
|   PARF: 0x1c10000          |<---->| 5G NR / LTE / 3G / 2G     |
|   PHY:  0x1c16000          | PCIe | IPA (HW data accelerator)  |
|   PCI ID: 17cb:0306        | Gen3 | GPS/GNSS                   |
|   Subsystem: 17cb:010c     | x2   | Audio voice offload        |
|   Domain: 2                |      |                            |
|   SMMU SID: 0x1D00/0x1D01  |      | PMXPrairie PMIC (SPMI)     |
|                            |      | No independent flash       |
| MHI Bus (channels 0-110)   |      |   (host loads ALL firmware)|
+----------------------------+      +----------------------------+

MDM GPIO Signaling (TLMM):
  GPIO 56: AP2MDM_STATUS    (output, HIGH = AP alive)
  GPIO 57: AP2MDM_ERRFATAL  (output, LOW = no error)
  GPIO  1: MDM2AP_ERRFATAL  (input, HIGH = modem crash)
  GPIO  3: MDM2AP_STATUS    (input, HIGH = modem in AMSS)

PCIe Signals:
  GPIO 85: PERST#   (PCIe reset)
  GPIO 86: CLKREQ#  (clock request)
  GPIO 87: WAKE#    (wake signal)
```

The SDX55M has no independent flash storage. Every firmware image, EFS partition, and
configuration file must be served by the host over MHI channels during boot and at runtime.

## Boot Flow

The modem boots through four distinct phases:

```
Phase 1: PBL (Primary Boot Loader)
  PCIe link established, modem PBL runs from ROM.
  Host writes sbl1.mbn via BHI registers (register-based, no BHIE).
  Execution Environment: EE=0 (PBL)

Phase 2: SBL (Secondary Boot Loader)
  SBL opens SAHARA channels (MHI ch 2/3) and BL channel (ch 25).
  SBL sends SAHARA HELLO, host responds with firmware images.
  15 images loaded in 15 mini-sessions (each with HELLO/DONE cycle):
    37(multi_image) -> 34(mdmddr) -> 40(apdp) -> 36(multi_image_qti) ->
    41(devcfg) -> 25(tz) -> 33(hyp) -> 42(sec.elf) -> 23(aop) ->
    16(efs1) -> 17(efs2) -> 20(efs3) -> 29(acdb) -> 8(qdsp6sw) -> 6(apps)
  Total transfer time: ~17 seconds.
  Execution Environment: EE=1 (SBL)

Phase 3: AMSS Transition
  Modem transitions SBL -> AMSS. Doorbell offsets change:
    CHDBOFF: 0x000 -> 0x300
    ERDBOFF: 0xb00 -> 0x700
  MHI re-initializes with new offsets (minimal doorbell reinit).
  AMSS channels come online: QMI (14/15), IPCR/QRTR (20/21),
    DIAG (4/5), EFS (10/11), IP_HW0 (100/101).
  GPIO 3 (MDM2AP_STATUS) goes HIGH.
  Execution Environment: EE=2 (AMSS)

Phase 4: Runtime
  40+ QRTR services available on node 3.
  Periodic EFS SAHARA sync every ~2 minutes on MHI ch 10/11.
  ModemManager/qmicli communicate via QRTR or QMUX (/dev/wwan0qmi0).
```

See [sahara-protocol.md](sahara-protocol.md) for SAHARA protocol details and
[driver-internals.md](driver-internals.md) for MHI driver architecture.

## Current Status

The modem boots to AMSS successfully and remains stable indefinitely:

| Component | Status | Notes |
|-----------|--------|-------|
| PCIe enumeration | Working | 17cb:0306 on domain 2 |
| BHI firmware load | Working | sbl1.mbn via register-based BHI |
| SAHARA boot | Working | All 15 images loaded in ~17s |
| AMSS transition | Working | 40+ QRTR services on node 3 |
| EFS SAHARA sync | Working | Periodic dumps handled, writeback disabled |
| SIM detection | Working | PIN2 lock detected, 3 retries remaining |
| ModemManager | Partial | Detects modem but qrtr3 timeouts, QMUX broken |
| Online mode | **Blocked** | DeviceNotReady (QMI error 52), DMS bands='none' |

Capabilities reported by the modem:
- **DMS (Device Management)**: bands='none', model='0' — the gatekeeper blocking online mode
- **NAS (Network Access)**: Full band capabilities from boot (LTE 1-43+, 5G NR 40+ bands,
  GSM/WCDMA/CDMA/TD-SCDMA) — firmware defaults, not from MCFG
- **Firmware**: MPSS.HI.2.0.c7-00168-SDX55_RMTEFS_PACK (MR0 release)

## Root Cause Analysis: DeviceNotReady (QMI 52)

The modem is stuck in offline mode. The root cause is a chain of interrelated issues:

### 1. RPMB Damage from PDC ACTIVATE

Early in the debugging process (attempt 39 of 108), a PDC HW ACTIVATE command permanently
damaged the factory MCFG provisioning state stored in the modem's RPMB (Replay Protected
Memory Block). This is an area of secure storage inside the SDX55M that the host cannot
directly access or repair.

Before the damage, the modem had working band capabilities from factory provisioning.
After the damage, DMS reports bands='none' regardless of firmware version or EFS contents.

### 2. HW MCFG Activation Required but Crashes PCIe

Restoring band capabilities requires HW MCFG activation (PDC ACTIVATE with config_type=0).
This triggers a full modem SoC restart with a ~50-second delay:

```
HW ACTIVATE (result=0) -> ~50s delay -> Modem restart begins
  -> PBL -> BHI -> SBL -> SAHARA firmware (9 images OK)
  -> EFS phase: PCIe link drops (-107 ESHUTDOWN)
  -> Recovery patch restores link (2 of 3 drops)
  -> Modem crash-loops: firmware -> EFS -> crash -> restart
  -> After 3 cycles: modem PHY dies permanently
```

The fundamental problem is that AOP initialization during warm restart resets the PCIe PHY.
On cold boot this is not an issue because PBL establishes a fresh link. During restart, the
inherited link breaks at the firmware-to-EFS transition point, consistently and reproducibly.

### 3. No Clean Modem Restart Mechanism

Stock Android uses the ESOC (Embedded System on Chip) kernel framework to manage the modem
lifecycle. ESOC performs modem restart via SPMI writes to the PMXPrairie PMIC, which cleanly
power-cycles the modem die. The mainline Linux port has no equivalent mechanism.

### Stock Android Comparison

Stock Android manages the modem completely differently:

- **ESOC framework** handles lifecycle: boot, crash detection, restart
- **SPMI warm reset** via PMXPrairie PMIC at USID 8 (PON registers 0x862/0x863/0x864)
- **Zero PDC commands at runtime** — MCFG is pre-provisioned from factory, persisted in EFS
- **`ks` daemon** handles SAHARA firmware and EFS sync on MHI channels
- **`qcrild`** sends RADIO_POWER OFF then ON — modem goes online in ~4 seconds
- **26 MHI channels** vs ~15 in the mainline port

### ESOC Warm Reset Mechanism

The stock ESOC driver restarts the modem via SPMI writes to the PMXPrairie PMIC:

| Step | Register | SPMI Address | Value | Purpose |
|------|----------|-------------|-------|---------|
| 1 | SW_RST_S2_CTL2 | USID8:0x863 | 0x00 | Disable reset enable |
| 2 | (delay) | — | 500 us | Wait for sleep clock |
| 3 | SW_RST_S2_CTL | USID8:0x862 | 0x01 | Set warm reset type |
| 4 | SW_RST_S2_CTL2 | USID8:0x863 | 0x80 | Enable reset |
| 5 | (delay) | — | 500 us | Wait again |
| 6 | SW_RST_GO | USID8:0x864 | 0xA5 | Trigger reset |

Reset type values: 0x01 = warm reset (preserves state), 0x04 = shutdown, 0x07 = hard reset.

This mechanism has been tested on the mainline port (attempt 106) and successfully
power-cycles the modem, but the same PCIe crash-loop occurs during the subsequent
SAHARA EFS phase.

## What Is Needed to Fix Online Mode

Several approaches remain under investigation:

1. **Direct EFS provisioning**: Write MCFG NV items and EFS files directly via QMI or DIAG,
   bypassing PDC ACTIVATE entirely. This avoids the modem restart that crashes PCIe. Blocked
   by firmware restrictions (NV 441/946 are write-protected, DIAG subsystem dispatch disabled).

2. **Fix PCIe link recovery during modem restart**: The 8 MB EFS transfer consistently
   crashes the post-recovery PCIe link. Improving the recovery mechanism or changing the
   transfer timing might allow the restart to complete.

3. **Boot stock Android first**: Boot stock Android (which brings the modem online via ESOC),
   then warm-reboot into the mainline kernel. The modem may retain online state if GPIO 56
   stays HIGH across the transition. Limited by GPIO 56 dropping during AP reset.

4. **Implement full ESOC-equivalent**: Add PMXPrairie PMIC node to the device tree, implement
   a proper modem lifecycle manager that coordinates SPMI warm reset with PCIe link management.

## Related Documentation

- [sahara-protocol.md](sahara-protocol.md) — SAHARA boot protocol and EFS dump handling
- [efs-architecture.md](efs-architecture.md) — EFS partitions, writeback, NV items
- [mcfg-provisioning.md](mcfg-provisioning.md) — MCFG carrier config loading and activation
- [pcie-link-recovery.md](pcie-link-recovery.md) — PCIe link-down recovery during modem restart
- [driver-internals.md](driver-internals.md) — MHI driver stack, patches, kernel config
- [registers-reference.md](registers-reference.md) — BAR0 register map, MHI state machine
