# Stock Modem Implementation — Black Shark 3 (Klein) SDX55M

**Date**: 2026-03-07
**Sources**: ROM dump (KLEN2008060OS00MP3), stock DTB, vendor binaries, init scripts
**Purpose**: Complete reference for replicating stock modem boot on mainline Linux

---

## Table of Contents
1. [Architecture Overview](#1-architecture-overview)
2. [ESOC Framework & Boot Sequence](#2-esoc-framework--boot-sequence)
3. [SAHARA Protocol & Firmware Loading](#3-sahara-protocol--firmware-loading)
4. [MHI Channel Configuration](#4-mhi-channel-configuration)
5. [IPA & Data Path](#5-ipa--data-path)
6. [RMTFS & EFS Persistence](#6-rmtfs--efs-persistence)
7. [QMI/QRTR Service Discovery](#7-qmiqrtr-service-discovery)
8. [MDM GPIO Signaling](#8-mdm-gpio-signaling)
9. [Voice Audio Path](#9-voice-audio-path)
10. [SSR & Error Recovery](#10-ssr--error-recovery)
11. [Gaps in Our Port](#11-gaps-in-our-port)
12. [Worker Prompt](#12-worker-prompt)

---

## 1. Architecture Overview

```
SM8250 Application Processor              SDX55M Modem (external die)
┌──────────────────────────┐              ┌──────────────────────────┐
│ Kryo 585 CPU             │              │ Hexagon MPSS (modem DSP) │
│                          │              │ 5G NR / LTE / 3G / 2G   │
│ Stock: ESOC framework    │◄──PCIe2───►  │ IPA (hw data accel)      │
│   mdm_helper + ks        │    MHI       │ GPS/GNSS                 │
│                          │    QRTR      │ AUDIO_VOICE offload      │
│ Mainline: mhi_pci_generic│              │ ADSP/SLPI satellite      │
│   + mhi_sahara_sdx55m    │              │                          │
└──────────────────────────┘              └──────────────────────────┘

PCIe2: 0x1c10000 (controller), 0x1c16000 (PHY)
PCI ID: 17cb:0306, subsystem 17cb:010c
PCI domain: 2, SMMU SID: 0x1D00/0x1D01
PERST: GPIO 85, WAKE: GPIO 87, CLKREQ: GPIO 86
```

**Key difference: Stock uses ESOC kernel framework + userspace `mdm_helper`/`ks`.
Our port uses `mhi_pci_generic` auto-enumeration + kernel-level `mhi_sahara_sdx55m.c`.**

---

## 2. ESOC Framework & Boot Sequence

### Stock DTS ESOC Node

```dts
qcom,mdm0 {
    compatible = "qcom,ext-sdx55m";
    cell-index = <0>;
    qcom,mdm2ap-errfatal-gpio = <&tlmm 1 0>;   /* INPUT, both-edge IRQ */
    qcom,ap2mdm-errfatal-gpio = <&tlmm 57 0>;   /* OUTPUT LOW (no error) */
    qcom,mdm2ap-status-gpio   = <&tlmm 3 0>;    /* INPUT, both-edge IRQ */
    qcom,ap2mdm-status-gpio   = <&tlmm 56 0>;   /* OUTPUT HIGH (AP alive) */
    qcom,mdm-link-info = "0306_02.01.00";        /* PCI 17cb:0306 on domain 2 */
    qcom,ramdump-delay-ms = <3000>;
    qcom,ramdump-timeout-ms = <120000>;
    qcom,sysmon-id = <20>;
    qcom,ssctl-instance-id = <16>;
    qcom,support-shutdown;
    qcom,pil-force-shutdown;
    qcom,esoc-skip-restart-for-mdm-crash;
    qcom,sfr-query;
    status = "ok";
};
```

### Stock Boot Timeline

```
Phase 0: XBL/ABL (bootloader, before Linux)
├── PCIe2 controller powered up
├── PERST (GPIO 85) deasserted → PCIe link trains
├── Modem PBL starts on SDX55M die
├── ap2mdm-status (GPIO 56) driven HIGH by bootloader
├── BHI register-based download: sbl1.mbn → modem PBL
└── Modem transitions PBL → SBL (EE=0 → EE=1)

Phase 1: Kernel Boot (ESOC framework)
├── ESOC driver probes "qcom,ext-sdx55m"
├── Configures MDM GPIOs (see §8)
├── PCIe2 driver enumerates modem on domain 2
├── MHI controller probes under pcie2_rp/qcom,mhi@0
│   mhi,max-channels=111, mhi,timeout=2000ms, mhi,buffer-len=32KB
├── BHI loads sbl1.mbn (3 segments, register-based, no BHIE)
├── SBL opens SAHARA ch 2/3 and BL ch 25
└── Modem SBL sends SAHARA HELLO

Phase 2: Android Init
├── vendor.mdm_launcher → init.mdm.sh
│   Checks ro.baseband == "mdm" → starts vendor.mdm_helper
├── vendor.mdm_helper (/vendor/bin/mdm_helper) starts
│   Detects modem via /sys/bus/esoc/devices
│   Opens /dev/esoc-0
│   ESOC_WAIT_FOR_REQ ioctl → receives IMG_XFER request

Phase 3: SAHARA Image Transfer
├── mdm_helper spawns /vendor/bin/ks (kickstart)
│   ks opens /dev/mhi_pipe_2 (SAHARA channel)
│   Receives SAHARA HELLO from modem SBL
│   Transfers all requested firmware images (see §3)
│   Sends SAHARA_DONE after each image set
├── Modem transitions SBL → AMSS (EE=1 → EE=2)
├── ks exits, mdm_helper sends ESOC_BOOT_DONE
└── Waits for MDM2AP_STATUS (GPIO 3) → HIGH

Phase 4: Telephony Services (class main)
├── vendor.qrtr-ns → QRTR name service (IPCR ch 20/21)
├── vendor.pd_mapper → protection domain mapper
├── vendor.qcrild → RIL daemon (QMI ch 14/15)
├── vendor.netmgrd → network manager (rmnet via IPA)
├── vendor.dataqti + vendor.dataadpl (conditional on tethering)
├── vendor.port-bridge → AT command forwarding
└── IMS stack: imsdatadaemon, imsqmidaemon, imsrcsd
```

### init.mdm.sh Key Logic

```bash
# Simplified from stock vendor/bin/init.mdm.sh
baseband=`getprop ro.baseband`
case "$baseband" in
    "mdm" | "mdm2")
        start vendor.mdm_helper
        start vendor.per_mgr
        ;;
esac
```

### init.target.rc Service Definitions

```rc
service vendor.mdm_launcher /vendor/bin/sh /vendor/bin/init.mdm.sh
    class core
    oneshot

service vendor.mdm_helper /vendor/bin/mdm_helper
    class core
    group system wakelock
    disabled  # started by init.mdm.sh

service vendor.per_mgr /vendor/bin/pm-service
    class core
    group system

on early-init
    # Load MAX98937 audio module (confirms amp IC)
    insmod /vendor/lib/modules/audio_max98937.ko
```

---

## 3. SAHARA Protocol & Firmware Loading

### Protocol State Machine

```
Host State Machine:
WAIT_HELLO ──► recv HELLO ──► send HELLO_RESPONSE
                                    │
                    ┌───────────────┘
                    ▼
              WAIT_COMMAND ◄─────────────────────┐
                    │                             │
              recv READ_DATA                      │
                    │                             │
              send raw firmware bytes             │
                    │                             │
              recv END_IMAGE_TX ──► send DONE     │
                    │                             │
              more images? ──yes──► recv HELLO ───┘
                    │
                   no
                    │
              recv DONE_RESP
                    │
              "Successfully uploaded all images"
```

### SAHARA Message Types

| ID | Message | Direction | Description |
|----|---------|-----------|-------------|
| 0x01 | HELLO | Modem→Host | Initial handshake (version=2, mode) |
| 0x02 | HELLO_RESPONSE | Host→Modem | Acknowledge, echo mode |
| 0x03 | READ_DATA | Modem→Host | Request firmware chunk (image_id, offset, len) |
| 0x04 | END_IMAGE_TX | Modem→Host | Image complete (status=0 for success) |
| 0x05 | DONE | Host→Modem | Acknowledge END_IMAGE_TX |
| 0x07 | RESET | Host→Modem | Reset SAHARA state (**FATAL — one shot per boot**) |
| 0x08 | RESET_RESP | Modem→Host | Reset acknowledgment |
| 0x12 | READ_DATA64 | Modem→Host | 64-bit variant of READ_DATA |

### SDX55M SAHARA Image ID Table (Definitive)

From `libmdmimgload.so` `sahara_map_arr[]` for "SDX55M" platform:

| Image ID | Stock Path | pmOS Path | Description |
|----------|-----------|-----------|-------------|
| 6 | `/vendor/firmware_mnt/image/sdx55m/apps.mbn` | `qcom/sdx55m/apps.mbn` | Apps firmware |
| 8 | `/vendor/firmware_mnt/image/sdx55m/qdsp6sw.mbn` | `qcom/sdx55m/qdsp6sw.mbn` | Main modem MPSS (77MB) |
| 9 | raw `mdmddr` partition (via `-u` flag) | `qcom/sdx55m/mdmddr.mbn` | DDR training |
| 16 | `/dev/block/by-name/mdm1m9kefs1` | **NOT AVAILABLE** | EFS partition 1 |
| 17 | `/dev/block/by-name/mdm1m9kefs2` | **NOT AVAILABLE** | EFS partition 2 |
| 20 | `/dev/block/by-name/mdm1m9kefs3` | **NOT AVAILABLE** | EFS partition 3 |
| 21 | `/vendor/firmware_mnt/image/sdx55m/sbl1.mbn` | `qcom/sdx55m/sbl1.mbn` | Secondary bootloader |
| 23 | `/vendor/firmware_mnt/image/sdx55m/aop.mbn` | `qcom/sdx55m/aop.mbn` | Always-On Processor |
| 25 | `/vendor/firmware_mnt/image/sdx55m/tz.mbn` | `qcom/sdx55m/tz.mbn` | TrustZone |
| 29 | `/vendor/firmware_mnt/image/sdx55m/acdb.mbn` | `qcom/sdx55m/acdb.mbn` | Audio calibration DB |
| 33 | `/vendor/firmware_mnt/image/sdx55m/hyp.mbn` | `qcom/sdx55m/hyp.mbn` | Hypervisor |
| 34 | `/dev/block/by-name/mdmddr` | `qcom/sdx55m/mdmddr.mbn` | DDR raw partition |
| 36 | `/vendor/firmware_mnt/image/sdx55m/multi_image_qti.mbn` | `qcom/sdx55m/multi_image_qti.mbn` | Multi-image QTI |
| 37 | `/vendor/firmware_mnt/image/sdx55m/multi_image.mbn` | `qcom/sdx55m/multi_image.mbn` | Multi-image OEM |
| 38 | `/vendor/firmware_mnt/image/sdx55m/xbl_config.elf` | `qcom/sdx55m/xbl_cfg.elf` | XBL config |
| 40 | `/vendor/firmware_mnt/image/sdx55m/apdp.mbn` | `qcom/sdx55m/apdp.mbn` | Debug policy |
| 41 | `/vendor/firmware_mnt/image/sdx55m/devcfg.mbn` | `qcom/sdx55m/devcfg.mbn` | Device config |
| 42 | `/vendor/firmware_mnt/image/sdx55m/sec.elf` | `qcom/sdx55m/sec.elf` | Security |

**Firmware source**: Stock mounts `modem` partition (VFAT) at `/vendor/firmware_mnt/`.

### SAHARA Image ID Conflicts: Our Driver vs Stock

Our kernel driver (`mhi_sahara_sdx55m.c`) mixes two incompatible ID schemes — the QAIC
reference driver IDs and the stock `libmdmimgload.so` IDs. Several entries **directly conflict**:

| ID | Our Driver (`mhi_sahara_sdx55m.c`) | Stock (`libmdmimgload.so`) | Conflict? |
|----|-----------------------------------|---------------------------|-----------|
| 6 | `sbl1.mbn` | **`apps.mbn`** | **YES — wrong file served** |
| 7 | `apps.mbn` | *not present* | Harmless (modem won't request) |
| 8 | `qdsp6sw.mbn` | `qdsp6sw.mbn` | OK |
| 9 | *not present* | `mdmddr.mbn` (via `-u`) | **Missing in our driver** |
| 13 | `aop.mbn` | *not present* (stock=23) | Harmless if modem uses 23 |
| 14 | `tz.mbn` | *not present* (stock=25) | Harmless if modem uses 25 |
| 16 | *not present* | **EFS partition 1** | Missing (EFS gap) |
| 17 | **`hyp.mbn`** | **EFS partition 2** | **CRITICAL — hypervisor vs EFS data** |
| 18 | `devcfg.mbn` | *not present* (stock=41) | Harmless if modem uses 41 |
| 20 | *not present* | **EFS partition 3** | Missing (EFS gap) |
| 21 | `multi_image.mbn` | `sbl1.mbn` | **YES — wrong file served** |
| 22 | `multi_image_qti.mbn` | *not present* (stock=36) | Harmless if modem uses 36 |
| 23 | *not present* | `aop.mbn` | **Missing in our driver** |
| 25 | `tz.mbn` | `tz.mbn` | OK (both agree) |
| 29 | `acdb.mbn` | `acdb.mbn` | OK |
| 33 | `hyp.mbn` | `hyp.mbn` | OK (both agree) |
| 34 | `mdmddr.mbn` | `mdmddr` raw | OK (same content) |
| 36 | `multi_image_qti.mbn` | `multi_image_qti.mbn` | OK |
| 37 | `multi_image.mbn` | `multi_image.mbn` | OK |
| 38 | *not present* | `xbl_config.elf` | **Missing in our driver** |
| 40 | `apdp.mbn` | `apdp.mbn` | OK |
| 41 | *not present* | `devcfg.mbn` | **Missing in our driver** |
| 42 | *not present* | `sec.elf` | **Missing in our driver** |

**Critical conflicts**:
- **ID 6**: Modem SBL requests this expecting `apps.mbn`; our driver serves `sbl1.mbn` instead
- **ID 17**: Stock loads EFS partition 2 here; our driver serves `hyp.mbn` — would corrupt SAHARA
- **ID 21**: Stock loads `sbl1.mbn` here; our driver serves `multi_image.mbn`

**Action required**: The driver's image table must be corrected to match stock `libmdmimgload.so`
IDs exactly. The QAIC-origin IDs (6=sbl1, 7=apps, 13=aop, 14=tz, 17=hyp, 18=devcfg, 21=multi_image,
22=multi_image_qti) should be removed and replaced with stock mappings (6=apps, 21=sbl1, 23=aop,
25=tz, 33=hyp, 41=devcfg, 36=multi_image_qti, 37=multi_image).

### ks (Kickstart) Invocation

```
# mdm_helper spawns ks with these args:
/vendor/bin/ks -p /dev/mhi_pipe_2 \
    -f /vendor/firmware_mnt/image/sdx55m/ \
    -n  # -n = noreset (do NOT send SAHARA_RESET after completion)
```

**Critical**: Stock uses `-n` (noreset). Our kernel SAHARA driver sends `sahara_send_reset()` on firmware failure, which is **FATAL** — kills the SAHARA session permanently.

### Stock vs Our SAHARA Implementation

| Aspect | Stock (`ks` userspace) | Ours (`mhi_sahara_sdx55m.c` kernel) |
|--------|------------------------|--------------------------------------|
| Transport | chardev `/dev/mhi_pipe_2` | MHI bus driver, `mhi_queue_buf()` DMA |
| ESOC | Full ESOC framework + ioctls | None — MHI PCI generic auto-enum |
| Firmware path | `/vendor/firmware_mnt/image/sdx55m/` | `/lib/firmware/qcom/sdx55m/` |
| EFS loading | Block device reads (IDs 16/17/20) | **Not implemented** |
| RESET behavior | `-n` flag suppresses RESET | Sends RESET on failure (fatal!) |
| Image IDs | 18 images (IDs 6-42) | 17 entries but **3 critical ID conflicts** + 5 missing |
| Retry | `wait_for_com_port()` polls, retries | Firmware retry every 1s |
| GPIO handshake | Monitors MDM2AP_STATUS | Not used |

---

## 4. MHI Channel Configuration

### Complete Stock Channel Table (45 channels)

| Ch# | Label | Dir | Elements | Event Ring | EE | Notes |
|-----|-------|-----|----------|------------|-----|-------|
| 0/1 | LOOPBACK | UL/DL | 64 | ER2 | AMSS | Debug loopback |
| 2/3 | SAHARA | UL/DL | **128** | **ER1** | **SBL** | Firmware download |
| 4 | DIAG | UL | 64 | ER1 | AMSS | Diagnostic |
| 5 | DIAG | DL | 64 | **ER3** | AMSS | **Different ER than UL** |
| 8/9 | QDSS | UL/DL | 64/128 | ER1 | AMSS | Trace |
| 10/11 | EFS | UL/DL | 64 | ER1 | AMSS | EFS sync, DL is **wake-capable** |
| 14 | QMI0 | UL | 64 | ER1 | AMSS | Modem control |
| 15 | QMI0 | DL | 64 | **ER2** | AMSS | **Different ER than UL** |
| 16/17 | QMI1 | UL/DL | 64 | ER3 | AMSS | Secondary QMI |
| 18/19 | IP_CTRL | UL/DL | 64 | ER1 | AMSS | IPA control, DL auto-queue |
| 20/21 | IPCR | UL/DL | 64 | ER2 | AMSS | QRTR, auto-start, DL auto-queue |
| 22/23 | TF | UL/DL | 64 | ER2 | AMSS | Test Framework |
| 25 | BL | DL | **32** | **ER1** | **SBL** | Bootloader log, auto-queue/start |
| 26/27 | DCI | UL/DL | 64 | ER3 | AMSS | DIAG Consumer Interface |
| 32/33 | DUN | UL/DL | 64 | ER3 | AMSS | Dial-Up/AT commands |
| 50/51 | ADSP_0/1 | offload | - | ER4 | AMSS | Satellite: ADSP on modem |
| 52/53 | SLPI_0/1 | offload | - | ER5 | AMSS | Satellite: SLPI on modem |
| 70/71 | ADSP_2/3 | offload | - | ER4 | AMSS | Satellite: ADSP on modem |
| 72/73 | SLPI_2/3 | offload | - | ER5 | AMSS | Satellite: SLPI on modem |
| 80 | AUDIO_VOICE_0 | offload | - | ER0 | AMSS | Voice call audio |
| 100 | IP_HW0 | UL | **512** | **ER7** | AMSS | IPA TX, burst mode |
| 101 | IP_HW0 | DL | **512** | **ER8** | AMSS | IPA RX, RSC |
| 102 | IP_HW_ADPL | DL | offload | ER9 | AMSS | ADPL offload |
| 103 | IP_HW_QDSS | DL | 128 | ER10 | AMSS | HW QDSS |
| 104 | IP_HW0_RSC | DL | **512** | **ER8** | AMSS | RSC companion, 3078 local elements |
| 105-108 | IP_HW_MHIP_0/1 | UL/DL | offload | ER11-14 | AMSS | IPA MHI Prime |
| 109/110 | RMNET_CTL | UL/DL | 128 | ER15/16 | AMSS | RmNet control |

### Event Ring Configuration (17 rings)

| ER# | Elements | IntMod | MSI Vec | Priority | Burst | Used By |
|-----|----------|--------|---------|----------|-------|---------|
| 0 | 32 | 0 | **MSI 1** | 0 | off | CTRL + AUDIO_VOICE_0 |
| 1 | **256** | 0 | **MSI 2** | 1 | off | SAHARA, BL, DIAG UL, QDSS, EFS, QMI0 UL, IP_CTRL |
| 2 | **256** | 0 | **MSI 3** | 1 | off | LOOPBACK, QMI0 DL, IPCR, TF |
| 3 | **256** | 0 | **MSI 4** | 1 | off | DIAG DL, QMI1, DCI, DUN |
| 4 | 512 | 5ms | MSI 0 | 1 | on | ADSP satellite (offload) |
| 5 | 512 | 5ms | MSI 0 | 1 | on | SLPI satellite (offload) |
| 6 | 64 | 0 | MSI 0 | 2 | off | BW voting (data-type=BW) |
| 7 | 1024 | 5ms | **MSI 5** | 1 | on | IP_HW0 UL (hw-ev) |
| 8 | 2048 | 5ms | **MSI 6** | 1 | on | IP_HW0 DL + RSC (hw-ev) |
| 9 | 0 | 0 | MSI 0 | 1 | on | ADPL offload |
| 10 | 1024 | 5ms | **MSI 7** | 1 | off | IP_HW_QDSS (hw-ev) |
| 11-14 | 0 | 0 | MSI 0 | 1 | on | IPA MHI Prime offload |
| 15 | 1024 | 1ms | **MSI 8** | 0 | off | RMNET_CTL UL (hw-ev) |
| 16 | 1024 | 0 | **MSI 9** | 0 | off | RMNET_CTL DL (hw-ev) |

**10 distinct MSI vectors used** (0-9) out of 32 available.

### CRITICAL: Stock MSI Controller

The stock DTB uses a **platform-level MSI controller** (`qcom,pci-msi` at `0x17a10040`) with 32 GIC-wired hardware SPI interrupts (832-863). Each MSI vector maps directly to a GIC SPI. This is **completely different** from the DesignWare PCIe internal MSI controller used by mainline Linux.

**This is likely the root cause of the MSI delivery failure for event ring vectors 1-6.**

The DW MSI controller intercepts MSI TLP writes at a programmed doorbell address. The modem may be generating MSIs that the DW controller isn't properly routing. The stock system avoids this entirely by using platform-level MSI with direct GIC wiring.

### Our Config vs Stock (Key Differences)

| Aspect | Stock | Our Embedded Config |
|--------|-------|---------------------|
| Channels | 45 | 13 |
| Event rings | 17 (ER0-ER16) | 6 (ER0-ER5) |
| MSI vectors | 10 | 6 |
| SAHARA ER | ER1 (256 elem) | ER1 (256 elem) ✓ |
| BL ER | ER1 (32 elem) | ER1 (128 elem) ✓ |
| IP_HW0 | ER7/ER8 (512 elem) | ER4/ER5 (128 elem) |
| Missing channels | - | EFS, QMI1, QDSS, DCI, DUN, RMNET_CTL |
| IP_SW0 (ch 46/47) | **NOT in stock** | Present (software fallback) |
| MBIM (ch 12/13) | **NOT in stock** | Present (unused) |
| Timeout | 2000ms | 20000ms |

### ueventd Permissions (Stock)

```
/dev/mhi_*_pipe_4    0660  system  system   # DIAG
/dev/mhi_*_pipe_14   0640  radio   radio    # QMI0
/dev/mhi_*_pipe_16   0640  radio   radio    # QMI1
/dev/mhi_*_pipe_32   0640  radio   radio    # DUN
/dev/at_mdm0         0640  radio   radio    # AT commands
/dev/mdm             0660  system  radio    # ESOC control
```

### Service-to-Channel Mapping

| Service | Channels | Purpose |
|---------|----------|---------|
| `mdm_helper` + `ks` | SAHARA (2/3), BL (25), EFS (10/11) | Modem boot + EFS sync |
| `qcrild` (×3 instances) | QMI0 (14/15), QMI1 (16/17) via QRTR | RIL daemon |
| `qrtr-ns` | IPCR (20/21) | QRTR name service |
| `pd-mapper` | IPCR (20/21) via QRTR | Protection domain mapping |
| `netmgrd` | rmnet via IPA (IP_HW0 100/101) | Data networking |
| `ipacm` | IP_HW0 (100/101) via IPA hw path | IPA connection mgr |
| `qti` | QMI1 (16/17), IP_CTRL (18/19) | Tethering |
| `adpl` | IP_HW_ADPL (102) | Data path logging |
| `diag_mdlog` | DIAG (4/5) | Modem diagnostics |
| `port-bridge` | DUN (32/33) | AT command forwarding |

---

## 5. IPA & Data Path

### Stock IPA DTS

```dts
/* IPA hardware - qcom,ipa@1e00000 */
compatible = "qcom,ipa";           /* downstream, NOT mainline "qcom,sm8250-ipa" */
reg = <0x1e00000 0x84000>,         /* IPA base, 528KB */
      <0x1e04000 0x23000>;         /* GSI base, 140KB */
qcom,ipa-hw-ver = <0x11>;          /* IPA v4.5 */
qcom,ee = <0x00>;                  /* AP execution environment */
qcom,mhi-event-ring-id-limits = <0x09 0x0b>;  /* IPA uses MHI ER 9-11 */

/* IPA-MPM bridge (IPA to MHI) */
qcom,ipa-mpm {
    compatible = "qcom,ipa-mpm";
    qcom,mhi-chdb-base = <0x64300300>;  /* MHI channel doorbell base in PCIe BAR */
    qcom,iova-mapping = <0x10000000 0xfffffff>;
};

/* rmnet-ipa interface */
qcom,rmnet-ipa3 {
    qcom,rmnet-ipa-ssr;             /* SSR support */
    qcom,ipa-napi-enable;           /* NAPI for performance */
};
```

### IPA Firmware

Stock firmware in PIL/PAS split format:
- `ipa_fws.mdt` + `ipa_fws.b00`-`b04` + `ipa_fws.elf` — GSI firmware (PAS ID 0x0f)
- `ipa_uc.mdt` + `ipa_uc.b00`-`b02` + `ipa_uc.elf` — Microcontroller firmware (PAS ID 0x1b)

Located at: `vendor/firmware/ipa_fws.*` and `vendor/firmware/ipa_uc.*`

### Data Path Architecture

```
Stock: Modem → MHI ch100/101 (IP_HW0) → IPA hardware → rmnet_ipa0 → netmgrd → Android

Mainline: Modem → MHI ch100/101 (IP_HW0) → qcom_ipa → rmnet0 → ModemManager → NetworkManager
                    or ch46/47 (IP_SW0) → mhi_net → rmnet_mhi0 (software fallback)
```

IPA firmware memory regions in stock DTB:
- `pil_ipa_fw_region@86800000` — 64 KB (IPA firmware)
- `pil_ipa_gsi_region@86810000` — 40 KB (IPA GSI)

**Our DTS already has these reserved memory regions** from upstream SM8250 DTS.

---

## 6. RMTFS & EFS Persistence

### Stock Has NO rmtfs Node

The stock DTB has **no `qcom,rmtfs-mem` node**. This is because the SDX55M is an external modem — it manages its own flash/EFS storage directly. RMTFS is used for internal MSS modems (SM8350+) where the AP provides shared memory for modem EFS access.

### EFS Mechanism for External Modem

Stock uses **SAHARA EFS partition loading** (image IDs 16/17/20) at boot time plus **EFS sync** via MHI channel 10/11 at runtime. The EFS partitions on the AP side are:
- `/dev/block/by-name/mdm1m9kefs1`
- `/dev/block/by-name/mdm1m9kefs2`
- `/dev/block/by-name/mdm1m9kefs3`

These are UFS partitions on the Klein hardware. After AMSS boot, `mdm_helper` spawns `ks` again for EFS sync via `/dev/mhi_pipe_10`.

### Implications for Our Port

1. **Do NOT add `qcom,rmtfs-mem`** to our DTS — it's for internal modems
2. **EFS partitions exist** on the device's UFS but we need to:
   - Expose them to the SAHARA driver (image IDs 16/17/20)
   - Or let the modem boot without EFS (may work with defaults)
3. **rmt_storage** binary in stock handles modem EFS backup to AP flash

### EFS Boot Dependency — Open Questions

Whether the modem can reach AMSS without EFS data is **unknown** and could be a hidden
blocker after the MSI issue is fixed:

1. **Do `mdm1m9kefs1/2/3` partitions exist on our device?**
   Check via: `ls -la /dev/disk/by-partlabel/ | grep efs` or `cat /proc/partitions`
   on the running device. Stock GPT should have them.

2. **Can the modem first-boot without EFS?**
   On a factory-fresh device, EFS partitions are empty/formatted. The modem must be
   able to boot to AMSS at least once to populate them. So EFS may NOT be required
   for initial AMSS boot — only for retaining carrier/calibration data across reboots.

3. **What happens when SAHARA requests IDs 16/17/20 and we can't serve them?**
   Our driver returns `-EINVAL` (unknown image ID) for unrecognized IDs. If SAHARA
   treats this as fatal, the modem hangs. If it sends `END_OF_IMAGE` with error status,
   the modem may skip and continue. Behavior is unknown without testing.

4. **How to serve raw block device data from a kernel driver?**
   Stock `ks` reads `/dev/block/by-name/mdm1m9kefs1` as a raw file. Our kernel SAHARA
   driver uses `firmware_request_nowarn()` which reads from `/lib/firmware/`. Serving
   raw partition data would require either: (a) a custom firmware loader path, (b) copying
   EFS partition contents to `/lib/firmware/qcom/sdx55m/` at boot, or (c) adding direct
   block device read support to the SAHARA driver.

5. **Image ID 17 conflict** (see §3 SAHARA Image ID Conflicts):
   Our driver maps ID 17 → `hyp.mbn`. Stock maps ID 17 → EFS partition 2.
   If the modem requests ID 17, our driver serves hypervisor firmware instead of EFS
   data — this would corrupt the SAHARA session.

### rmt_storage Init

```rc
# vendor.qti.rmt_storage.rc
service vendor.rmt_storage /vendor/bin/rmt_storage
    class core
    user root
    shutdown critical
    ioprio rt 0
```

rmt_storage strings show it handles: modem EFS, ADSP, SLPI persistent storage via QRTR/QMI.

---

## 7. QMI/QRTR Service Discovery

### QRTR Transport

- MHI IPCR channel 20/21 provides QRTR transport to external modem
- Stock sets `qrtr,net-id=3` for the modem's QRTR node
- `qrtr-ns` runs as class `core` service (earliest)

### Key QMI Services for ModemManager

| Service | Name | Description |
|---------|------|-------------|
| 1 (WDS) | Wireless Data Service | Data connections, APN |
| 2 (DMS) | Device Management | IMEI, firmware info |
| 3 (NAS) | Network Access | Registration, signal |
| 5 (WMS) | Wireless Messaging | SMS |
| 9 (VOICE) | Voice Service | Call control |
| 11 (UIM) | User Identity Module | SIM management |
| 16 (LOC) | Location | GNSS |
| 36 (PDC) | Persistent Device Config | MBN/carrier config |
| 42 (WDA) | Wireless Data Admin | Data format |
| 43 (SSCTL) | Subsystem Control | Modem restart |

### pd-mapper Service Registry

The `pd-mapper` needs JSON service registry files:

| File | SoC | Domain | Subdomain | QMI Instance |
|------|-----|--------|-----------|-------------|
| `sdx55m/modemr.jsn` | **mdm** | modem | root_pd | 165 |
| `adspr.jsn` | msm | adsp | root_pd | 74 |
| `cdspr.jsn` | msm | cdsp | root_pd | 76 |

**Critical**: Modem domain uses `soc=mdm` (not `msm`) because it's on the external SDX55M die. The `qmi_instance_id=165` is needed for QRTR service lookup.

### What Linux Needs for Basic Telephony

1. `qrtr-ns` — QRTR name service (from `soc-qcom-modem` package)
2. `pd-mapper` — with `modemr.jsn` for `soc=mdm` (from `soc-qcom-pd-mapper`)
3. `ModemManager` — QMI over QRTR for data/SMS/voice
4. `msm-modem-uim-selection` — SIM card detection
5. **No qcrild needed** — ModemManager replaces Android's RIL

### MCFG Carrier Configuration

Stock firmware contains 100+ carrier profiles in FUSION/LA/DSDS format:
- `FUSION/LA/DSDS/mcfg_hw.mbn` — our config (SM8250+SDX55M, Dual SIM)
- Software configs cover all major carriers globally

---

## 8. MDM GPIO Signaling

### GPIO Assignments

| GPIO | Signal | Direction | Drive Strength | Purpose |
|------|--------|-----------|---------------|---------|
| 56 | AP2MDM_STATUS | AP→MDM | 16mA active / 8mA sleep | AP alive signal |
| 57 | AP2MDM_ERRFATAL | AP→MDM | 16mA active / 8mA sleep | AP error signal |
| 1 | MDM2AP_ERRFATAL | MDM→AP | 8mA | Modem crash signal |
| 3 | MDM2AP_STATUS | MDM→AP | 8mA | Modem alive/boot-done |

**No soft-reset or wakeup GPIOs** in stock ESOC node (unlike some other Qualcomm devices).

### MDM Pinctrl Definitions (Missing from Our DTS)

Our DTS line 1094 references `<&ap2mdm_active>, <&mdm2ap_active>` but **never defines** these
pinctrl nodes. The stock DTB (`stock-modem-dts-nodes.dts:40-96`) defines them in the TLMM
pinctrl controller:

```dts
/* Stock DTB — ap2mdm pinctrl (GPIO 56/57) */
ap2mdm_active: ap2mdm-active-state {
    pins = "gpio56", "gpio57";
    function = "gpio";
    drive-strength = <16>;   /* 16 mA active */
    bias-disable;
};

ap2mdm_sleep: ap2mdm-sleep-state {
    pins = "gpio56", "gpio57";
    function = "gpio";
    drive-strength = <8>;    /* 8 mA sleep */
    bias-disable;
};

/* Stock DTB — mdm2ap pinctrl (GPIO 1/3) */
mdm2ap_active: mdm2ap-active-state {
    pins = "gpio1", "gpio3";
    function = "gpio";
    drive-strength = <8>;
    bias-disable;
};

mdm2ap_sleep: mdm2ap-sleep-state {
    pins = "gpio1", "gpio3";
    function = "gpio";
    drive-strength = <8>;
    bias-disable;
};
```

The ESOC node in stock uses `pinctrl-names = "mdm_active", "mdm_suspend"` with
`pinctrl-0 = <&ap2mdm_active &mdm2ap_active>` and `pinctrl-1 = <&ap2mdm_sleep &mdm2ap_sleep>`.

**Impact**: Without these definitions, GPIO 1 (mdm2ap-errfatal) and GPIO 3 (mdm2ap-status)
don't get pinctrl configuration. GPIO 56 works because the bootloader drives it HIGH, but
GPIO 3 — which signals modem "boot done" — may not have correct function/bias settings.

**Fix**: Add the `ap2mdm_active` and `mdm2ap_active` pinctrl nodes to our DTS `&tlmm` section,
or remove the dangling `pinctrl-0` reference from the `&pcie2` node (since pcie2 itself doesn't
need MDM GPIO pinctrl — that belongs on the ESOC/modem management node).

### GPIO State Machine

```
State: POWERUP
  GPIO 56 (ap2mdm-status):   HIGH  (AP is alive)
  GPIO 57 (ap2mdm-errfatal): LOW   (no error)
  GPIO 1 (mdm2ap-errfatal):  monitor (IRQ both edges)
  GPIO 3 (mdm2ap-status):    monitor (IRQ both edges), initially LOW

State: MODEM_BOOTING
  GPIO 3 goes HIGH when modem reaches AMSS and is ready

State: NORMAL_OPERATION
  GPIO 56: HIGH, GPIO 57: LOW, GPIO 1: LOW, GPIO 3: HIGH

State: MODEM_CRASH
  GPIO 1 goes HIGH → AP detects errfatal
  → SSR initiated, ramdump collection, modem restart

State: AP_SHUTDOWN
  GPIO 56 goes LOW → modem detects AP gone
  GPIO 57 can go HIGH to signal AP error to modem
```

### Current Port Status (updated 2026-03-07)

- GPIO 56: HIGH (out, 16mA, no pull) — confirmed via `debugfs/gpio`
- GPIO 57: LOW (out, 16mA, no pull) — correct, no error
- GPIO 3: **HIGH** (in, 8mA, no pull) — modem HAS reached AMSS (verified via `debugfs/gpio`)
- GPIO 1: LOW (in, 8mA, no pull) — no modem crash, not actively monitored (no ESOC framework)

---

## 9. Voice Audio Path

### MHI AUDIO_VOICE_0 (Channel 80)

- Offload channel on ER0 (CTRL event ring)
- Used for voice call audio routing through modem's DSP
- Stock: integrated with q6voiced (from `soc-qcom-modem` package)
- On mainline: q6voiced handles this via QRTR/QMI voice service

### Audio ACDB Files (Klein-specific)

Stock voice call audio calibration in `vendor/etc/acdbdata/Klein/`:
- `Klein_Bluetooth_cal.acdb`
- `Klein_Codec_cal.acdb`
- `Klein_General_cal.acdb`
- `Klein_Global_cal.acdb`
- `Klein_Handset_cal.acdb`
- `Klein_Hdmi_cal.acdb`
- `Klein_Headset_cal.acdb`
- `Klein_Speaker_cal.acdb`
- `Klein_workspaceFileXml.qwsp`

### Port Bridge (AT Commands)

```rc
service vendor.port-bridge /vendor/bin/port-bridge
    class main
    user radio
    group radio system inet
    oneshot
```

Port-bridge forwards AT commands between USB and modem via DUN channel (32/33).

---

## 10. SSR & Error Recovery

### Subsystem Restart Flow

```
Modem crash → MDM2AP_ERRFATAL (GPIO 1) → HIGH
    → ESOC err_fatal_irq fires (both-edge interrupt)
    → mdm_helper receives RAMDUMP request via ESOC_WAIT_FOR_REQ
    → waits ramdump-delay-ms (3000ms)
    → mdm9k_ramdump_collect() via /dev/mhi_pipe_10
    → dumps to /data/vendor/tombstones/SDX55M/
    → timeout: ramdump-timeout-ms (120000ms = 2 min)
    → triggers modem restart
```

### Fail Actions

Property `persist.vendor.mdm_helper.fail_action`:
- `BOOT_FAIL_ACTION_NOP` — do nothing
- `BOOT_FAIL_ACTION_RETRY` — retry SAHARA (stock default)
- `BOOT_FAIL_ACTION_COLD_RESET` — full modem reset
- `BOOT_FAIL_ACTION_S3_RESET` — S3 reset
- `BOOT_FAIL_ACTION_SHUTDOWN` — power off modem
- `BOOT_FAIL_ACTION_PANIC` — kernel panic (debug)

### SFR (Subsystem Failure Reason)

Stock MHI has `mhi,sfr-support` enabled — queries modem for crash reason string.
ESOC has `qcom,sfr-query` — same mechanism via sysmon.

---

## 11. Gaps in Our Port

**Last updated**: 2026-03-07

### Resolved

1. ~~**MSI delivery failure**~~ — **WORKAROUND DEPLOYED**: `mhi-event-ring-polling.patch`
   adds `mhi_poll_event_rings()` in MHI core (main.c) + 5ms delayed_work timer in
   pci_generic.c. Controlled by `.poll_events = true` on the embedded SDX55M config.
   Root cause (MSI vectors 1-6 never fire) is NOT fixed — polling is a workaround.
   All AMSS MHI channels now enumerate and bind with drivers (verified via
   `/sys/bus/mhi/devices/`: DIAG, IPCR, QMI, MBIM, IP_HW0, IP_SW0).

2. ~~**SAHARA RESET is fatal**~~ — **FIXED**: Driver now retries firmware loading (1s
   intervals, 30 max) instead of sending `sahara_send_reset()` on firmware unavailability.

3. ~~**SAHARA image ID conflicts**~~ — **FIXED**: Driver image table corrected to match
   stock `libmdmimgload.so` IDs exactly. All QAIC-origin conflicting entries replaced.

4. ~~**Missing SAHARA image IDs**~~ — **FIXED**: IDs 9, 16, 17, 20, 23, 38, 41, 42 added
   to driver table. SAHARA completes successfully with all requested images loaded.

5. ~~**EFS partitions**~~ — **NOT A BLOCKER**: Modem reaches AMSS without EFS data.
   EFS image IDs (16/17/20) are served as 512-byte placeholder files (efs1/2/3.bin).
   Whether modem uses these or falls back to internal defaults is unverified, but
   SAHARA accepts them with status=0.

6. ~~**DTS pinctrl bug**~~ — **WAS NEVER BROKEN**: `ap2mdm_active` and `mdm2ap_active`
   labels are defined in upstream `sm8250.dtsi` (lines ~5144/~5271). The `&pcie2`
   `pinctrl-0` reference resolves correctly. Attempting to redefine them in Klein DTS
   causes a duplicate label compile error.

### Current Blocker (Blocks QRTR/Telephony)

7. **EE transition not detected** — MHI core never transitions from SBL to AMSS EE.
   The modem IS in AMSS (GPIO 3 HIGH, MHISTATUS=0x201 = M0+READY), but:
   - BHI_EXECENV register returns garbage (0xFFFFFFFB from prior session reads) instead
     of MHI_EE_AMSS (2). The `mhi_intvec_threaded_handler` can't recognize the new EE.
   - The modem resets MHI during SBL->AMSS transition (ECONNRESET -107 on SAHARA/BL
     channels at ~13s), which likely causes the EE event TRE to be lost.
   - `mhi_poll_event_rings()` includes `mhi_intvec_handler()` call, but the threaded
     handler reads BHI_EXECENV and gets garbage, so no transition is queued.
   - Result: QRTR empty, no QMI services, ModemManager can't see modem.
   **Fix approaches** (ranked):
   a. Force EE transition when MHISTATUS=M0+READY and current EE=SBL after timeout
   b. Monitor GPIO 3 (mdm2ap-status) rising edge as hardware boot-done signal
   c. Accept cached `mhi_cntrl->ee` in `mhi_pm_mission_mode_transition()` when
      BHI_EXECENV returns invalid value

### High Priority (Needed After EE Fix)

8. **Missing MHI channels** — EFS (10/11), QMI1 (16/17), IP_CTRL (18/19), DCI (26/27),
   DUN (32/33), RMNET_CTL (109/110) all absent from our config. May be needed for
   full telephony but basic QRTR/QMI should work without them.

### Medium Priority (Needed for Telephony)

9. **pd-mapper modemr.jsn** — Must be at correct path with `soc=mdm`, `qmi_instance_id=165`.
   `modemr.jsn` exists in `firmware/sdx55m/` but may not be installed to correct path.

10. **QRTR net-id=3** — External modem uses net-id 3 (confirmed in stock DTB).

11. **SIM/UIM detection** — `msm-modem-uim-selection` needed for SIM card handling.

### Low Priority (Nice to Have)

12. **Ramdump collection** — No crash dump capability without ESOC framework.

13. **Voice audio offload** — AUDIO_VOICE_0 channel 80 needs q6voiced integration.

14. **ACDB calibration** — Klein-specific voice call audio calibration files.

---

## 12. Worker Prompt

Use this prompt to feed the main worker for modem debugging:

```
## Context

I'm working on modem bring-up for the Black Shark 3 (Klein) with SDX55M external modem
on postmarketOS (mainline Linux 6.17.0). Full stock implementation research is at:
docs/research/stock-modem-implementation.md

## Current State (2026-03-07)

### What works
- PCIe2 enumeration: SDX55M detected as 17cb:0306 (embedded-sdx55m)
- BHI: loads sbl1.mbn, modem reaches SBL in ~1.7s
- SAHARA: all firmware images loaded (multi_image, mdmddr, apdp, multi_image_qti,
  devcfg, tz, hyp, sec.elf, aop, efs1/2/3, acdb, qdsp6sw, apps) — all status=0
- AMSS channels: mhi0_DIAG, mhi0_IPCR, mhi0_QMI, mhi0_MBIM, mhi0_IP_HW0, mhi0_IP_SW0
  all enumerated and bound with drivers
- MSI workaround: event ring polling at 5ms via mhi-event-ring-polling.patch
- GPIO 3 (mdm2ap-status): HIGH — hardware confirms modem is in AMSS
- MHISTATUS: 0x201 (M0 + READY, no SYSERR)

### Current blocker: EE transition not detected
MHI core never transitions from SBL to AMSS EE:
- BHI_EXECENV register returns garbage (0xFFFFFFFB) instead of MHI_EE_AMSS (2)
- mhi_intvec_threaded_handler can't recognize new EE from garbage register value
- Modem resets MHI at ~13s (ECONNRESET -107 on SAHARA/BL channels), likely
  causing the EE event TRE to be lost during the reset
- QRTR is empty (/proc/net/qrtr returns nothing)
- /sys/bus/mhi/devices/mhi0/ee returns empty string

### Fix approaches (ranked)
1. Force EE transition in polling path: if current EE=SBL, MHISTATUS=M0+READY,
   and 15s elapsed since SAHARA complete → force mhi_cntrl->ee = MHI_EE_AMSS
   and queue DEV_ST_TRANSITION_MISSION_MODE
2. Also patch mhi_pm_mission_mode_transition() in pm.c to accept cached
   mhi_cntrl->ee when BHI_EXECENV returns invalid value (>= MHI_EE_MAX)
3. Alternative: GPIO 3 IRQ handler as hardware boot-done signal (matches stock)

## After EE fix
1. Verify QRTR services appear (/proc/net/qrtr, qrtr-lookup)
2. pd-mapper: needs modemr.jsn with soc=mdm, qmi_instance_id=165
3. Test ModemManager QMI connectivity, SIM detection
4. Consider adding missing MHI channels (EFS 10/11, QMI1 16/17, DUN 32/33)

## Key Files
- docs/research/stock-modem-implementation.md (stock research, gap analysis in §11)
- docs/research/modem-troubleshooting.md (diagnostic procedures)
- mhi_sahara_sdx55m.c (kernel SAHARA driver)
- mhi-event-ring-polling.patch (MSI workaround + EE transition detection)
- dts/sm8250-blackshark-klein.dts (PCIe2 + MDM GPIO nodes)
- memory/modem-debugging.md (register details, SMMU config, image ID table)
```
