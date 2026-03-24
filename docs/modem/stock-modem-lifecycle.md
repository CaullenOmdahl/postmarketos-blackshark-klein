# Stock Klein SDX55M Modem Lifecycle (Pure Reference)

Complete documentation of how stock Android manages the SDX55M external modem on the
Black Shark 3 (Klein). All data from ROM dump KLEN2008060OS00MP3 and stock DTB/DTBO.

**Source files** (all paths relative to repo root unless noted):
- `docs/research/stock-modem-dts-nodes.dts` — Complete stock ESOC + PCIe2 + MHI DTS nodes
- `docs/research/stock-modem-implementation.md` — 863-line comprehensive reference (sections 1-12)
- `docs/research/modem-troubleshooting.md` — Diagnostic procedures, register maps, boot timeline
- Stock ROM dump: KLEN2008060OS00MP3 `vendor_b/` partition

---

## 1. Hardware Architecture

```
SM8250 (Kryo 585)              SDX55M (external die, soldered)
├─ PCIe2 controller            ├─ Hexagon MPSS (modem DSP)
│  0x1c10000 (parf)            ├─ 5G NR / LTE / 3G / 2G
│  0x1c16000 (phy)             ├─ IPA (hw data accelerator)
│                              ├─ GPS/GNSS
│  PCI ID: 17cb:0306           ├─ AUDIO_VOICE offload
│  Subsystem: 17cb:010c        └─ No independent flash storage
│  Domain: 2                      (Linux loads ALL firmware)
│  SMMU SID: 0x1D00/0x1D01
│  PERST: GPIO 85
│  WAKE:  GPIO 87
│  CLKREQ: GPIO 86
└─ MHI over PCIe Gen2 x1
```

Ref: `stock-modem-implementation.md` §1 (lines 25-47)

---

## 2. ESOC Framework (Kernel Driver)

Stock uses the `qcom,ext-sdx55m` ESOC (Embedded System on Chip) kernel framework.
This driver provides modem lifecycle management: boot coordination, crash detection,
ramdump collection, and restart.

### ESOC DTS Node

```dts
qcom,mdm0 {
    compatible = "qcom,ext-sdx55m";
    cell-index = <0>;

    /* GPIO assignments */
    qcom,mdm2ap-errfatal-gpio = <&tlmm 1 0>;   /* INPUT, both-edge IRQ */
    qcom,ap2mdm-errfatal-gpio = <&tlmm 57 0>;   /* OUTPUT LOW (no error) */
    qcom,mdm2ap-status-gpio   = <&tlmm 3 0>;    /* INPUT, both-edge IRQ */
    qcom,ap2mdm-status-gpio   = <&tlmm 56 0>;   /* OUTPUT HIGH (AP alive) */
    qcom,mdm-link-info = "0306_02.01.00";        /* PCI 17cb:0306 domain 2 */

    /* Crash/recovery config */
    qcom,ramdump-delay-ms = <3000>;              /* 3s delay before ramdump */
    qcom,ramdump-timeout-ms = <120000>;          /* 2 min ramdump timeout */
    qcom,sysmon-id = <20>;
    qcom,ssctl-instance-id = <16>;

    /* Behavior flags */
    qcom,support-shutdown;
    qcom,pil-force-shutdown;
    qcom,esoc-skip-restart-for-mdm-crash;
    qcom,sfr-query;                              /* Query crash reason string */

    /* Pinctrl (active/sleep modes) */
    pinctrl-names = "mdm_active", "mdm_suspend";
    pinctrl-0 = <&ap2mdm_active &mdm2ap_active>;
    pinctrl-1 = <&ap2mdm_sleep &mdm2ap_sleep>;

    /* Interrupts */
    interrupt-map = <0 &tlmm 1 IRQ_TYPE_EDGE_BOTH    /* mdm2ap-errfatal */
                     1 &tlmm 3 IRQ_TYPE_EDGE_BOTH>;  /* mdm2ap-status */
    interrupt-names = "err_fatal_irq", "status_irq", "mdm2ap_vddmin_irq";

    /* Exposed interfaces */
    /* /dev/esoc-0 chardev: ESOC_WAIT_FOR_REQ, ESOC_BOOT_DONE ioctls */
    /* /sys/bus/esoc/devices: modem enumeration for mdm_helper */
};
```

Ref: `stock-modem-dts-nodes.dts` lines 6-36

### ESOC Userspace Interface

| Interface | Path | Purpose |
|-----------|------|---------|
| Chardev | `/dev/esoc-0` | Boot coordination ioctls |
| Sysfs | `/sys/bus/esoc/devices` | Modem detection |
| Device | `/dev/mdm` | ESOC control (0660 system:radio) |

ESOC ioctls on `/dev/esoc-0`:
- `ESOC_WAIT_FOR_REQ` — blocks until modem requests image transfer
- `ESOC_BOOT_DONE` — signals modem boot complete
- `ESOC_WAIT_FOR_COLD_RESET` — blocks until modem cold reset needed

Ref: `stock-modem-implementation.md` §2 (lines 96-112)

---

## 3. MDM GPIO Signaling

### GPIO Assignments

| GPIO | Signal | Direction | Drive | Purpose |
|------|--------|-----------|-------|---------|
| 56 | AP2MDM_STATUS | AP→MDM (output) | 16mA active / 8mA sleep | AP alive signal |
| 57 | AP2MDM_ERRFATAL | AP→MDM (output) | 16mA active / 8mA sleep | AP error signal |
| 1 | MDM2AP_ERRFATAL | MDM→AP (input) | 8mA | Modem crash signal (IRQ both edges) |
| 3 | MDM2AP_STATUS | MDM→AP (input) | 8mA | Modem alive/boot-done (IRQ both edges) |

### Pinctrl Definitions

```dts
/* TLMM pinctrl controller */
ap2mdm_active: ap2mdm-active-state {
    pins = "gpio56", "gpio57";
    function = "gpio";
    drive-strength = <16>;   /* 16 mA */
    bias-disable;
};
ap2mdm_sleep: ap2mdm-sleep-state {
    pins = "gpio56", "gpio57";
    function = "gpio";
    drive-strength = <8>;    /* 8 mA */
    bias-disable;
};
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

Ref: `stock-modem-dts-nodes.dts` lines 40-105

### GPIO State Machine

```
POWERUP:          GPIO 56=HIGH, 57=LOW, 1=monitor(IRQ), 3=monitor(IRQ initially LOW)
MODEM_BOOTING:    GPIO 3 goes HIGH when modem reaches AMSS
NORMAL_OPERATION: 56=HIGH, 57=LOW, 1=LOW, 3=HIGH
MODEM_CRASH:      GPIO 1 goes HIGH → ESOC fires err_fatal_irq → SSR initiated
AP_SHUTDOWN:      GPIO 56 goes LOW → modem detects AP gone
```

Ref: `stock-modem-implementation.md` §8 (lines 634-656)

---

## 4. Boot Sequence (4 Phases)

### Phase 0: XBL/ABL (Before Linux)

- PCIe2 controller powered up
- PERST (GPIO 85) deasserted → PCIe link trains
- Modem PBL starts on SDX55M die
- ap2mdm-status (GPIO 56) driven HIGH by bootloader
- BHI register-based download: sbl1.mbn → modem PBL
- Modem transitions PBL → SBL (EE=0 → EE=1)

### Phase 1: Kernel Boot (ESOC Framework)

- ESOC driver probes `qcom,ext-sdx55m`
- Configures MDM GPIOs with interrupt handlers
- PCIe2 driver enumerates modem on domain 2
- MHI controller probes under `pcie2_rp/qcom,mhi@0`
  - `mhi,max-channels = 111` (0x6f)
  - `mhi,timeout = 2000ms`
  - `mhi,buffer-len = 32KB`
- BHI loads sbl1.mbn (3 segments, register-based, no BHIE)
- SBL opens SAHARA channels 2/3 and BL channel 25
- Modem SBL sends SAHARA HELLO

### Phase 2: Android Init (Userspace)

Service start chain:
```
vendor.mdm_launcher (class core, oneshot)
  → /vendor/bin/init.mdm.sh
    → checks: ro.baseband == "mdm" || "mdm2"
    → starts vendor.mdm_helper

vendor.mdm_helper (/vendor/bin/mdm_helper, class core, group system wakelock)
  → detects modem via /sys/bus/esoc/devices
  → opens /dev/esoc-0
  → ESOC_WAIT_FOR_REQ ioctl → receives IMG_XFER request
```

File: `ROM/vendor_b/vendor/bin/init.mdm.sh` (3 lines of logic):
```bash
baseband=`getprop ro.baseband`
if [ "$baseband" = "mdm" ] || [ "$baseband" = "mdm2" ]; then
    start vendor.mdm_helper
fi
```

File: `ROM/vendor_b/vendor/etc/init/hw/init.target.rc` lines 237-244:
```rc
service vendor.mdm_helper /vendor/bin/mdm_helper
    class core
    group system wakelock
    disabled

service vendor.mdm_launcher /vendor/bin/sh /vendor/bin/init.mdm.sh
    class core
    oneshot
```

### Phase 3: SAHARA Image Transfer

```
mdm_helper spawns: /vendor/bin/ks -p /dev/mhi_pipe_2 \
    -f /vendor/firmware_mnt/image/sdx55m/ \
    -n  # -n = noreset (CRITICAL: do NOT send SAHARA_RESET)

ks opens /dev/mhi_pipe_2 (SAHARA MHI channel)
  → receives SAHARA HELLO from modem SBL
  → transfers all requested firmware images (see §5)
  → sends SAHARA_DONE after each image set
  → exits when all images acknowledged

mdm_helper:
  → receives ks exit status
  → sends ESOC_BOOT_DONE ioctl to kernel
  → ESOC driver waits for MDM2AP_STATUS (GPIO 3) → HIGH

Modem:
  → transitions SBL → AMSS (EE=1 → EE=2)
  → raises GPIO 3 (mdm2ap-status) HIGH
```

### Phase 4: Telephony Services (class main)

Service startup order:
```
vendor.rmt_storage   (class core, user root, shutdown critical, ioprio rt 0)
vendor.pd_mapper     (class core, user system, group system)
vendor.qcrild        (class main, user radio, disabled → started by init.class_main.sh)
vendor.qcrild2       (class main, started if DSDS)
vendor.netmgrd       (class main, loads rmnet_ctl + rmnet_core modules)
vendor.dataqti       (conditional on persist.vendor.data.mode)
vendor.dataadpl      (conditional on persist.vendor.data.mode)
```

File: `ROM/vendor_b/vendor/bin/init.class_main.sh` key logic:
1. Check `ro.baseband` — if "apq"/"sda"/"qcs", stop RIL (no modem)
2. Read modem version from `/vendor/firmware_mnt/verinfo/ver_info.txt`
3. Determine qcrild vs ril-daemon based on MPSS version (AT<3.1, TA<3.0, JO<3.2, TH → old RIL)
4. Start `vendor.qcrild` (modern) or `ril-daemon` (legacy)
5. If `persist.radio.multisim.config=dsds` → start `vendor.qcrild2`
6. If `persist.vendor.data.mode=tethered|concurrent` → start dataqti + dataadpl

Ref: `stock-modem-implementation.md` §2 (lines 75-122), ROM files

---

## 5. SAHARA Protocol

### Protocol State Machine

```
Host:  WAIT_HELLO → recv HELLO → send HELLO_RESPONSE
       → WAIT_COMMAND → recv READ_DATA → send raw firmware bytes
       → recv END_IMAGE_TX → send DONE → more images? → recv HELLO → loop
       → recv DONE_RESP → "Successfully uploaded all images"
```

### SAHARA Message Types

| ID | Message | Direction | Description |
|----|---------|-----------|-------------|
| 0x01 | HELLO | Modem→Host | Handshake (version=2, mode=0 for firmware) |
| 0x02 | HELLO_RESPONSE | Host→Modem | Acknowledge, echo mode |
| 0x03 | READ_DATA | Modem→Host | Request chunk (image_id, offset, length) |
| 0x04 | END_IMAGE_TX | Modem→Host | Image complete (status=0 = success) |
| 0x05 | DONE | Host→Modem | Acknowledge END_IMAGE_TX |
| 0x06 | DONE_RESP | Modem→Host | All images complete |
| 0x07 | RESET | Host→Modem | Reset session (**FATAL — one shot per boot, kills session**) |
| 0x08 | RESET_RESP | Modem→Host | Reset acknowledgment |
| 0x09 | MEMORY_DEBUG | Modem→Host | EFS dump table (mode=2) |
| 0x12 | READ_DATA64 | Modem→Host | 64-bit variant of READ_DATA |

### SDX55M Image ID Table (from libmdmimgload.so sahara_map_arr[])

| ID | Stock Path | Description |
|----|-----------|-------------|
| 6 | `apps.mbn` | Apps processor firmware (2.6 MB) |
| 8 | `qdsp6sw.mbn` | Main modem MPSS firmware (77 MB) |
| 9 | raw `mdmddr` partition (via `-u` flag) | DDR training data |
| 16 | `/dev/block/by-name/mdm1m9kefs1` | EFS partition 1 (8 MB block device) |
| 17 | `/dev/block/by-name/mdm1m9kefs2` | EFS partition 2 (8 MB block device) |
| 20 | `/dev/block/by-name/mdm1m9kefs3` | EFS partition 3 (8 MB block device) |
| 21 | `sbl1.mbn` | Secondary bootloader |
| 23 | `aop.mbn` | Always-On Processor |
| 25 | `tz.mbn` | TrustZone (913 KB) |
| 29 | `acdb.mbn` | Audio calibration database |
| 33 | `hyp.mbn` | Hypervisor |
| 34 | `mdmddr.mbn` | DDR raw partition |
| 36 | `multi_image_qti.mbn` | Multi-image QTI |
| 37 | `multi_image.mbn` | Multi-image OEM (13 KB) |
| 38 | `xbl_config.elf` | XBL config |
| 40 | `apdp.mbn` | Debug policy |
| 41 | `devcfg.mbn` | Device config |
| 42 | `sec.elf` | Security |

All firmware served from `/vendor/firmware_mnt/image/sdx55m/` (modem partition mounted VFAT).
EFS images served directly from block devices, not files.

### Observed SAHARA Load Order (from dmesg)

```
37(multi_image) → 34(mdmddr) → 40(apdp) → 36(multi_image_qti) →
41(devcfg) → 25(tz) → 33(hyp) → 42(sec.elf) → 23(aop) →
16(efs1) → 17(efs2) → 20(efs3) → 29(acdb) → 8(qdsp6sw) → 6(apps)
```

### EFS via SAHARA (mode=2 Memory Debug)

After AMSS boot, the modem periodically (every ~2.5 min) initiates EFS SAHARA sessions
on the EFS MHI channel (ch 10/11) using mode=2 (Memory Debug). These sessions dump
modem EFS state back to the AP for persistence. The dump table contains entries pointing
to modem memory regions that should be written back to the EFS partitions.

**CRITICAL**: Do NOT send SAHARA_RESET (cmd 0x07) after EFS dump completion. It corrupts
the modem's EFS state machine, causing the next sync attempt to crash the modem. Leave the
channel idle; the modem initiates the next cycle with a new HELLO.

Ref: `stock-modem-implementation.md` §3 (lines 160-291)

---

## 6. MHI Channel Configuration (45 Channels, 17 Event Rings)

### Complete Channel Table

| Ch# | Label | Dir | Elements | ER | EE | Notes |
|-----|-------|-----|----------|-----|-----|-------|
| 0/1 | LOOPBACK | UL/DL | 64 | ER2 | AMSS | Debug |
| 2/3 | SAHARA | UL/DL | 128 | ER1 | SBL | Firmware download |
| 4 | DIAG | UL | 64 | ER1 | AMSS | Diagnostic |
| 5 | DIAG | DL | 64 | ER3 | AMSS | Different ER than UL |
| 8/9 | QDSS | UL/DL | 64/128 | ER1 | AMSS | Trace |
| 10/11 | EFS | UL/DL | 64 | ER1 | AMSS | EFS sync, DL wake-capable |
| 14 | QMI0 | UL | 64 | ER1 | AMSS | Modem control |
| 15 | QMI0 | DL | 64 | ER2 | AMSS | Different ER than UL |
| 16/17 | QMI1 | UL/DL | 64 | ER3 | AMSS | Secondary QMI |
| 18/19 | IP_CTRL | UL/DL | 64 | ER1 | AMSS | IPA control, DL auto-queue |
| 20/21 | IPCR | UL/DL | 64 | ER2 | AMSS | QRTR, auto-start, DL auto-queue |
| 22/23 | TF | UL/DL | 64 | ER2 | AMSS | Test Framework |
| 25 | BL | DL | 32 | ER1 | SBL | Bootloader log, auto-queue/start |
| 26/27 | DCI | UL/DL | 64 | ER3 | AMSS | DIAG Consumer Interface |
| 32/33 | DUN | UL/DL | 64 | ER3 | AMSS | Dial-Up/AT commands |
| 50/51 | ADSP_0/1 | offload | - | ER4 | AMSS | Satellite: ADSP |
| 52/53 | SLPI_0/1 | offload | - | ER5 | AMSS | Satellite: SLPI |
| 70/71 | ADSP_2/3 | offload | - | ER4 | AMSS | Satellite: ADSP |
| 72/73 | SLPI_2/3 | offload | - | ER5 | AMSS | Satellite: SLPI |
| 80 | AUDIO_VOICE_0 | offload | - | ER0 | AMSS | Voice call audio |
| 100 | IP_HW0 | UL | 512 | ER7 | AMSS | IPA TX, burst mode |
| 101 | IP_HW0 | DL | 512 | ER8 | AMSS | IPA RX |
| 102 | IP_HW_ADPL | DL | offload | ER9 | AMSS | ADPL offload |
| 103 | IP_HW_QDSS | DL | 128 | ER10 | AMSS | HW QDSS |
| 104 | IP_HW0_RSC | DL | 512 | ER8 | AMSS | RSC companion, 3078 local elements |
| 105-108 | IP_HW_MHIP_0/1 | UL/DL | offload | ER11-14 | AMSS | IPA MHI Prime |
| 109/110 | RMNET_CTL | UL/DL | 128 | ER15/16 | AMSS | RmNet control |

### Event Ring Configuration

| ER# | Elements | IntMod | MSI Vec | Priority | Used By |
|-----|----------|--------|---------|----------|---------|
| 0 | 32 | 0 | MSI 1 | 0 | CTRL + AUDIO_VOICE_0 |
| 1 | 256 | 0 | MSI 2 | 1 | SAHARA, BL, DIAG UL, QDSS, EFS, QMI0 UL, IP_CTRL |
| 2 | 256 | 0 | MSI 3 | 1 | LOOPBACK, QMI0 DL, IPCR, TF |
| 3 | 256 | 0 | MSI 4 | 1 | DIAG DL, QMI1, DCI, DUN |
| 4 | 512 | 5ms | MSI 0 | 1 | ADSP satellite (offload, burst) |
| 5 | 512 | 5ms | MSI 0 | 1 | SLPI satellite (offload, burst) |
| 6 | 64 | 0 | MSI 0 | 2 | BW voting (data-type=BW) |
| 7 | 1024 | 5ms | MSI 5 | 1 | IP_HW0 UL (hw-ev, burst) |
| 8 | 2048 | 5ms | MSI 6 | 1 | IP_HW0 DL + RSC (hw-ev, burst) |
| 9 | 0 | 0 | MSI 0 | 1 | ADPL offload (burst) |
| 10 | 1024 | 5ms | MSI 7 | 1 | IP_HW_QDSS (hw-ev) |
| 11-14 | 0 | 0 | MSI 0 | 1 | IPA MHI Prime offload (burst) |
| 15 | 1024 | 1ms | MSI 8 | 0 | RMNET_CTL UL (hw-ev) |
| 16 | 1024 | 0 | MSI 9 | 0 | RMNET_CTL DL (hw-ev) |

10 distinct MSI vectors (0-9) out of 32 available.

### MSI Controller

Stock uses a **platform-level MSI controller** (`qcom,pci-msi` at `0x17a10040`) with 32
GIC-wired hardware SPI interrupts (832-863). Each MSI vector maps directly to a GIC SPI.
This is NOT the DesignWare PCIe internal MSI controller used by mainline Linux.

### MHI Root Properties

```dts
qcom,mhi@0 {
    esoc-names = "mdm";
    esoc-0 = <&qcom_mdm0>;           /* link to ESOC node */
    mhi,max-channels = <111>;         /* 0x6f */
    mhi,timeout = <2000>;             /* 2000ms */
    mhi,buffer-len = <32768>;         /* 32KB (0x8000) */
    mhi,sfr-support;                  /* query crash reason */
    mhi,name = "esoc0";
    /* IOMMU: fastmap, coherent pagetable */
    qcom,iommu-dma-addr-pool = <0x20000000 0x1fffffff>;
};
```

### ueventd Permissions

```
/dev/mhi_*_pipe_4    0660  system  system   # DIAG
/dev/mhi_*_pipe_14   0640  radio   radio    # QMI0
/dev/mhi_*_pipe_16   0640  radio   radio    # QMI1
/dev/mhi_*_pipe_32   0640  radio   radio    # DUN
/dev/at_mdm0         0640  radio   radio    # AT commands
/dev/mdm             0660  system  radio    # ESOC control
```

Ref: `stock-modem-implementation.md` §4 (lines 294-397), `stock-modem-dts-nodes.dts` lines 169-215

---

## 7. Service-to-Channel Mapping

| Service Binary | MHI Channels | Purpose |
|---------------|-------------|---------|
| `mdm_helper` + `ks` | SAHARA (2/3), BL (25), EFS (10/11) | Modem boot + EFS sync |
| `qcrild` (x3 instances) | QMI0 (14/15), QMI1 (16/17) via QRTR | RIL daemon |
| `qrtr-ns` | IPCR (20/21) | QRTR name service |
| `pd-mapper` | IPCR (20/21) via QRTR | Protection domain mapping |
| `netmgrd` | rmnet via IPA (IP_HW0 100/101) | Data networking |
| `ipacm` | IP_HW0 (100/101) via IPA hw path | IPA connection manager |
| `qti` | QMI1 (16/17), IP_CTRL (18/19) | Tethering |
| `adpl` | IP_HW_ADPL (102) | Data path logging |
| `diag_mdlog` | DIAG (4/5) | Modem diagnostics |
| `port-bridge` | DUN (32/33) | AT command forwarding |
| `rmt_storage` | EFS (10/11) + block devices | Modem EFS backup/restore |

Ref: `stock-modem-implementation.md` §4 (lines 383-397)

---

## 8. EFS Persistence

### No RMTFS for External Modem

Stock DTB has **no `qcom,rmtfs-mem` node**. RMTFS is for internal MSS modems where the AP
provides shared memory. SDX55M manages its own EFS via MHI channels.

### EFS Partitions (UFS)

| Partition | Device | Size | Content |
|-----------|--------|------|---------|
| mdm1m9kefs1 | sdf7 | 8 MB | External modem EFS 1 (valid IMGEFS data) |
| mdm1m9kefs2 | sdf8 | 8 MB | External modem EFS 2 (valid IMGEFS data) |
| mdm1m9kefs3 | sdf6 | 8 MB | External modem EFS 3 (valid IMGEFS data) |
| modemst1 | sdf2 | 2 MB | Internal modem EFS (all zeros — normal, internal modem disabled) |
| modemst2 | sdf3 | 2 MB | Internal modem EFS (all zeros — normal) |
| fsg | sdf4 | - | Golden copy (zeroed) |

### EFS Lifecycle

1. **Boot**: SAHARA serves EFS partitions (IDs 16/17/20) as raw block device reads
2. **Runtime**: MHI channels 10/11 handle EFS sync (periodic ~2.5 min SAHARA mode=2 sessions)
3. **Shutdown**: `rmt_storage` marked `shutdown critical` — graceful EFS flush before power off

### rmt_storage Service

```rc
service vendor.rmt_storage /vendor/bin/rmt_storage
    class core
    user root
    shutdown critical
    ioprio rt 0
```

Handles: modem EFS, ADSP, SLPI persistent storage via QRTR/QMI.

### EFS Sync Script

File: `ROM/vendor_b/vendor/bin/init.qcom.efs.sync.sh`:
```bash
cat /sys/devices/platform/rs300000a7.65536/force_sync
cat /sys/devices/platform/rs300100a7.65536/force_sync
```

Ref: `stock-modem-implementation.md` §6 (lines 452-519)

---

## 9. IPA & Data Path

### Stock IPA DTS

```dts
compatible = "qcom,ipa";           /* downstream, NOT mainline "qcom,sm8250-ipa" */
reg = <0x1e00000 0x84000>,         /* IPA base, 528KB */
      <0x1e04000 0x23000>;         /* GSI base, 140KB */
qcom,ipa-hw-ver = <0x11>;          /* IPA v4.5 */
qcom,ee = <0>;                     /* AP execution environment */
qcom,mhi-event-ring-id-limits = <9 11>;  /* IPA uses MHI ER 9-11 */
```

### IPA-MHI Bridge

```dts
qcom,ipa-mpm {
    compatible = "qcom,ipa-mpm";
    qcom,mhi-chdb-base = <0x64300300>;  /* MHI channel doorbell base in PCIe BAR */
    qcom,iova-mapping = <0x10000000 0xfffffff>;
};
```

### Data Path Architecture

```
Stock:    Modem → MHI ch100/101 (IP_HW0) → IPA hardware → rmnet_ipa0 → netmgrd → Android
Mainline: Modem → MHI ch100/101 (IP_HW0) → qcom_ipa → rmnet0 → ModemManager → NM
          Or: ch46/47 (IP_SW0) → mhi_net → rmnet_mhi0 (software fallback)
```

IPA firmware (PAS split format):
- `ipa_fws.mdt` + `ipa_fws.b00-b04` — GSI firmware (PAS ID 0x0f)
- `ipa_uc.mdt` + `ipa_uc.b00-b02` — Microcontroller firmware (PAS ID 0x1b)

Reserved memory: `pil_ipa_fw_region@86800000` (64 KB), `pil_ipa_gsi_region@86810000` (40 KB)

Ref: `stock-modem-implementation.md` §5 (lines 400-448)

---

## 10. QMI/QRTR Service Discovery

### QRTR Transport

- MHI IPCR channels 20/21 provide QRTR transport to external modem
- Stock sets `qrtr,net-id=3` for the modem's QRTR node
- `qrtr-ns` runs as class `core` service (earliest)

### Key QMI Services

| ID | Name | Description |
|----|------|-------------|
| 1 | WDS | Wireless Data Service (APN, data connections) |
| 2 | DMS | Device Management (IMEI, firmware info) |
| 3 | NAS | Network Access (registration, signal) |
| 5 | WMS | Wireless Messaging (SMS) |
| 9 | VOICE | Voice call control |
| 11 | UIM | User Identity Module (SIM) |
| 16 | LOC | Location (GNSS) |
| 36 | PDC | Persistent Device Config (MCFG carrier profiles) |
| 42 | WDA | Wireless Data Admin (data format) |
| 43 | SSCTL | Subsystem Control (modem restart) |

### pd-mapper Service Registry

| File | SoC | Domain | Subdomain | QMI Instance |
|------|-----|--------|-----------|-------------|
| `sdx55m/modemr.jsn` | **mdm** (not msm) | modem | root_pd | 165 |
| `adspr.jsn` | msm | adsp | root_pd | 74 |
| `cdspr.jsn` | msm | cdsp | root_pd | 76 |

Modem domain uses `soc=mdm` because it's on the external SDX55M die.

**No static JSN files in stock ROM** — pd-mapper generates service registry at runtime from
firmware metadata. Stock `pd-mapper` binary is at `vendor/bin/pd-mapper` (25KB ARM64 ELF).

### MCFG Carrier Configuration

Stock modem_a partition (VFAT) contains 241 MCFG carrier configs:
- Hardware: `mcfg_hw/generic/common/SDX55/FUSION/LA/DSDS/mcfg_hw.mbn` (150 KB)
  - Variants: DSDS, DSDS_CDMALess, SS, SS_CDMALess, SS_EEA, SS_GLOBAL, STANDALONE
- Software: `mcfg_sw/generic/` — 13 regions (AF, APAC, AUNZ, China, EU, Korea, LATAM, MEA, NA, Russia, SA, SEA, common)
  - Common ROW: `mcfg_sw/generic/common/ROW/Commercial/mcfg_sw.mbn`
  - NA carriers: ATT (5G, FirstNet, VoLTE), Bell, CBRS, Rogers, Sprint, TMO, Telus, USCC, Verizon
  - China: CMCC, CT, CU, CMHK with Commercial and Lab variants

MCFG loading via PDC QMI service (ID 36): chunked upload → SET_SELECTED → ACTIVATE_CONFIG.
Hardware configs require modem restart to activate; software configs hot-swap.

Ref: `stock-modem-implementation.md` §7 (lines 521-569)

---

## 11. SSR & Error Recovery

### Crash Detection Flow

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
- `BOOT_FAIL_ACTION_RETRY` — retry SAHARA (**stock default: `retry`**)
- `BOOT_FAIL_ACTION_COLD_RESET` — full modem reset
- `BOOT_FAIL_ACTION_S3_RESET` — S3 reset
- `BOOT_FAIL_ACTION_SHUTDOWN` — power off modem
- `BOOT_FAIL_ACTION_PANIC` — kernel panic (debug only)

### SFR (Subsystem Failure Reason)

MHI has `mhi,sfr-support` — queries modem for crash reason string.
ESOC has `qcom,sfr-query` — same mechanism via sysmon.

Ref: `stock-modem-implementation.md` §10 (lines 703-732)

---

## 12. Modem Partition Mount (fstab.qcom)

Stock mounts the modem partition at boot:

```
/dev/block/bootdevice/by-name/modem  /vendor/firmware_mnt  vfat  ro,shortname=lower,uid=1000,gid=1000,dmask=227,fmask=337,context=u:object_r:firmware_file:s0  wait,slotselect
```

This is an A/B slot-selected mount — `modem_a` or `modem_b` depending on active slot.
The partition is VFAT and contains `image/sdx55m/` (firmware) and `image/modem_pr/mcfg/configs/`
(MCFG carrier profiles).

File: `ROM/vendor_b/vendor/etc/fstab.qcom` line 51

---

## 13. RFS (Remote Filesystem) Structure

Stock has a Remote Filesystem hierarchy for modem subsystem persistent storage:

```
/vendor/rfs/mdm/
├── adsp/
│   ├── hlos        → /mnt/vendor/persist/hlos_rfs/shared
│   ├── ramdumps    → /data/vendor/tombstones/rfs/modem
│   ├── readonly/firmware → /vendor/firmware_mnt/
│   ├── readwrite   → /mnt/vendor/persist/rfs/mdm/adsp
│   └── shared      → /mnt/vendor/persist/rfs/shared
├── cdsp/ (same structure)
├── mpss/
│   ├── hlos        → /mnt/vendor/persist/hlos_rfs/shared
│   ├── ramdumps    → /data/vendor/tombstones/rfs/modem
│   ├── readonly/firmware → /vendor/firmware_mnt/
│   ├── readwrite   → /mnt/vendor/persist/rfs/mdm/mpss
│   └── shared      → /mnt/vendor/persist/rfs/shared
├── slpi/ (same structure)
└── tn/
```

All entries are symlinks. The `readwrite` path is where modem-side persistent data goes (calibration,
EFS cache, etc). `readonly/firmware` points to the mounted modem partition.

---

## 14. IPA Firmware (Complete File List)

Stock IPA firmware in PAS split format at `vendor/firmware/`:

### GSI Firmware (PAS ID 0x0f)

| File | Size |
|------|------|
| `ipa_fws.mdt` | 7,020 B |
| `ipa_fws.b00` | 212 B |
| `ipa_fws.b01` | 6,808 B |
| `ipa_fws.b02` | 19,080 B |
| `ipa_fws.b03` | 128 B |
| `ipa_fws.b04` | 560 B |
| `ipa_fws.elf` | 37,424 B |

### Microcontroller Firmware (PAS ID 0x1b)

| File | Size |
|------|------|
| `ipa_uc.mdt` | 6,860 B |
| `ipa_uc.b00` | 148 B |
| `ipa_uc.b01` | 6,712 B |
| `ipa_uc.b02` | 35,572 B |
| `ipa_uc.elf` | 47,860 B |

---

## 15. Netmgr Data Configuration

Stock `vendor/etc/data/netmgr_config.xml` key settings:

- `num_modems = 2` (for DSDS)
- Two profiles: `msm` (internal, disabled) and `mdm` (external, active)
- MDM profile: `MODEM_MDM` with index 0
- rmnet data enabled, DPM (Data Port Mapper) QMI enabled
- Data connection string: `rmnet_mhi0` (for MHI-based data)

Also present: `vendor/etc/data/dsi_config.xml` (Data Services Interface routing config).

---

## 16. PCIe2 Configuration

### Stock DTS

```dts
qcom,pcie@1c10000 {
    compatible = "qcom,pci-msm";
    reg = <0x1c10000 0x3000>,       /* parf */
          <0x1c16000 0x2000>,       /* phy */
          <0x64000000 0xf1d>,       /* dm_core */
          <0x64000f20 0xa8>,        /* elbi */
          <0x64001000 0x1000>,      /* iatu */
          <0x64100000 0x100000>;    /* conf */
    linux,pci-domain = <2>;
    perst-gpio = <&tlmm 85 0>;     /* PERST */
    wake-gpio = <&tlmm 87 0>;      /* WAKE */
    msi-parent = <&pci_msi_controller>;  /* platform-level MSI */
    qcom,smmu-sid-base = <0x1d00>;
    iommu-map = <0x0 &apps_smmu 0x1d00 0x1>,
                <0x100 &apps_smmu 0x1d01 0x1>;
    qcom,no-l0s-supported;
    qcom,ep-latency = <10>;
    dma-coherent;
};
```

PHY sequence: 120+ register writes for QMP modem PHY tuning (complete sequence in
`stock-modem-dts-nodes.dts` line 160).

Ref: `stock-modem-dts-nodes.dts` lines 110-162

---

## 17. Voice Audio Path

### MHI AUDIO_VOICE_0 (Channel 80)

- Offload channel on ER0 (CTRL event ring)
- Voice call audio routing through modem's DSP
- Stock: integrated with q6voiced (from `soc-qcom-modem` package)

### ACDB Calibration Files (Klein-specific)

Located at `vendor/etc/acdbdata/Klein/`:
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

Forwards AT commands between USB and modem DUN channel (32/33).

Ref: `stock-modem-implementation.md` §9 (lines 667-700)

---

## 18. Vendor Build Properties (Modem-Related)

From `ROM/vendor_b/vendor/build.prop`:

```properties
# Radio
ro.vendor.radio.5g=3
ro.telephony.default_network=22,22          # NR/LTE/TDSCDMA/GSM/WCDMA
ro.telephony.default_cdma_sub=0
telephony.lteOnCdmaDevice=1
ril.subscription.types=NV,RUIM
rild.libpath=/vendor/lib64/libril-qc-hal-qmi.so

# DSDS (Dual SIM)
persist.radio.multisim.config=dsds

# MCFG carrier config
persist.vendor.radio.mbn_cdma=/readonly/firmware/image/modem_pr/mcfg/configs/mcfg_sw/oem_sw_j11.txt

# Modem behavior
persist.vendor.mdm_helper.fail_action=retry
persist.vendor.radio.rat_on=combine
persist.vendor.radio.enableadvancedscan=true
persist.vendor.radio.sib16_support=1
persist.vendor.radio.apm_sim_not_pwdn=1
persist.vendor.radio.force_on_dc=true
persist.vendor.radio.data_con_rprt=1
persist.vendor.radio.force_ltd_sys_ind=1
persist.vendor.radio.data_ltd_sys_ind=1
persist.vendor.radio.dynamic_sar=1
persist.vendor.bluetooth.modem_nv_support=true
```

---

## 19. Register Reference

### MHISTATUS (BAR0 + 0x48)

```
Bit 0:      READY     (1 = MHI ready)
Bit 2:      SYSERR    (1 = system error)
Bits[15:8]: MHISTATE  (hardware state machine)
```

| Value | State | SYSERR | READY | Meaning |
|-------|-------|--------|-------|---------|
| 0x201 | M0 | no | yes | Running, no error |
| 0x101 | READY | no | yes | Ready, not yet M0 |
| 0x105 | READY | YES | yes | Ready + system error |
| 0x001 | RESET | no | yes | Reset state |

### BHI_EXECENV (BAR0 + 0x248)

| Value | EE | Meaning |
|-------|----|---------|
| 0 | PBL | Primary bootloader |
| 1 | SBL | Secondary bootloader |
| 2 | AMSS | Mission mode (modem running) |
| 3 | RDDM | Ramdump |

### MHI PM States (software, from internal.h)

```
MHI_PM_DISABLE = BIT(0) = 1
MHI_PM_POR     = BIT(1) = 2
MHI_PM_M0      = BIT(2) = 4    ← PM=4 means M0, NOT M2
MHI_PM_M2      = BIT(3) = 8
MHI_PM_M3      = BIT(4) = 16
```

### MHI EE Values (include/linux/mhi.h)

```
MHI_EE_PBL   = 0   Primary Bootloader
MHI_EE_SBL   = 1   Secondary Bootloader
MHI_EE_AMSS  = 2   Mission mode
MHI_EE_RDDM  = 3   Ramdump
MHI_EE_WFW   = 4   WLAN firmware
MHI_EE_PTHRU = 5   Passthrough
MHI_EE_EDL   = 6   Emergency download
MHI_EE_FP    = 7   Flash programmer (FIREHOSE)
MHI_EE_MAX   = 8   Invalid / out of range
```

### Key MMIO Offsets (BAR0-relative)

| Offset | Register | Purpose |
|--------|----------|---------|
| 0x38 | MHICTRL | MHI control (state transitions) |
| 0x48 | MHISTATUS | MHI status (state + error + ready) |
| 0x58/0x5c | CCABAP | Channel context array base (lo/hi) |
| 0x60/0x64 | ECABAP | Event context array base (lo/hi) |
| 0x68/0x6c | CRCBAP | Command ring context base (lo/hi) |
| 0x100 | BHIOFF | BHI register offset (=0x100 on this device) |
| 0x248 | BHI_EXECENV | Execution environment register |

Note: BAR0 address varies between boots — always read from
`/sys/bus/pci/devices/0002:01:00.0/resource`.

Ref: `modem-troubleshooting.md` (lines 256-301)

---

## 20. File Index (Stock ROM)

All paths relative to the stock ROM `vendor_b/` partition (KLEN2008060OS00MP3):

### Init Scripts & Services

| File | Purpose |
|------|---------|
| `vendor/etc/init/hw/init.target.rc` | Board init: mdm_helper, pd_mapper, per_mgr, module loading |
| `vendor/etc/init/hw/init.qcom.rc` | Import chain, pd-mapper definition |
| `vendor/bin/init.mdm.sh` | Checks ro.baseband, starts mdm_helper |
| `vendor/bin/init.class_main.sh` | RIL selection (qcrild vs ril-daemon), DSDS, data services |
| `vendor/bin/init.qcom.efs.sync.sh` | EFS force sync via sysfs |
| `vendor/etc/init/qcrild.rc` | qcrild x3 instances (main, -c 2, -c 3) |
| `vendor/etc/init/vendor.qti.rmt_storage.rc` | rmt_storage (class core, shutdown critical) |
| `vendor/etc/init/netmgrd.rc` | Network manager, rmnet module loading |
| `vendor/etc/init/dataqti.rc` | Data QTI service |
| `vendor/etc/init/dataadpl.rc` | Data ADPL service |

### Binaries

| File | Purpose |
|------|---------|
| `vendor/bin/mdm_helper` | Modem boot coordination (ESOC ioctls) |
| `vendor/bin/mdm_helper_proxy` | Modem helper proxy |
| `vendor/bin/hw/qcrild` | RIL daemon |
| `vendor/bin/pd-mapper` | Protection domain mapper |
| `vendor/bin/rmt_storage` | Remote storage (EFS persistence) |
| `vendor/bin/modemservice` | Modem service HIDL interface |
| `vendor/bin/port-bridge` | AT command forwarding (USB↔DUN) |

### Libraries

| File | Purpose |
|------|---------|
| `vendor/lib64/libmdmimgload.so` | Firmware loading (SAHARA image ID table for SDX55M) |
| `vendor/lib64/libmdmdetect.so` | Modem detection (ESOC probing, SDX55M support) |
| `vendor/lib64/libril-qc-hal-qmi.so` | QMI-based RIL HAL |

### Data Configuration

| File | Purpose |
|------|---------|
| `vendor/etc/data/netmgr_config.xml` | Network manager config (num_modems, DPM, rmnet) |
| `vendor/etc/data/dsi_config.xml` | DSI data routing config |
| `vendor/etc/fstab.qcom` | Modem partition mount (line 51: modem → /vendor/firmware_mnt vfat ro) |

### Firmware

| Location | Content |
|----------|---------|
| `/vendor/firmware_mnt/image/sdx55m/` | All SDX55M firmware (modem partition, VFAT) |
| `/vendor/firmware_mnt/image/modem_pr/mcfg/configs/` | 241 MCFG carrier configs |
| `/vendor/firmware_mnt/verinfo/ver_info.txt` | Firmware version info |
| `/dev/block/by-name/mdm1m9kefs1/2/3` | EFS partitions (served via SAHARA) |
| `vendor/firmware/ipa_fws.*` | IPA GSI firmware (PAS split, 7 files, ~71 KB total) |
| `vendor/firmware/ipa_uc.*` | IPA microcontroller firmware (PAS split, 5 files, ~97 KB total) |

### RFS (Remote Filesystem)

| Path | Symlink Target |
|------|---------------|
| `vendor/rfs/mdm/mpss/readwrite` | `/mnt/vendor/persist/rfs/mdm/mpss` |
| `vendor/rfs/mdm/mpss/readonly/firmware` | `/vendor/firmware_mnt/` |
| `vendor/rfs/mdm/mpss/ramdumps` | `/data/vendor/tombstones/rfs/modem` |
| `vendor/rfs/mdm/mpss/hlos` | `/mnt/vendor/persist/hlos_rfs/shared` |
| `vendor/rfs/mdm/{adsp,cdsp,slpi}/` | Same structure as mpss |

### In-Repo Research Docs

| File | Content |
|------|---------|
| `docs/research/stock-modem-dts-nodes.dts` | Complete ESOC + PCIe2 + MHI DTS nodes from stock DTB |
| `docs/research/stock-modem-implementation.md` | 863-line comprehensive stock implementation reference |
| `docs/research/modem-troubleshooting.md` | Diagnostic procedures, register maps, boot timeline |
