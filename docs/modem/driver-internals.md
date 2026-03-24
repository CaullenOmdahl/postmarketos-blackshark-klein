# Driver Internals

This document describes the MHI driver stack, kernel patches, device tree configuration,
and kernel build options used to support the SDX55M external modem on the Black Shark 3.

## Driver Stack

The modem is driven by a stack of kernel modules:

```
Application Layer
  ModemManager / qmicli / DIAG tools
       |
       v
  QRTR (Qualcomm Router) -----> qrtr-ns (service discovery daemon)
       |
       v
  qrtr_mhi (QRTR over MHI transport)
       |
  +----+----+----+----+----+----+
  |    |    |    |    |    |    |
  v    v    v    v    v    v    v
  QMI  IPCR DIAG EFS SAHARA IP   MHI Channels
  14/15 20/21 4/5 10/11 2/3 100/101
       |
       v
  mhi_bus (MHI core bus driver)
       |
       v
  mhi_pci_generic (PCIe transport for MHI)
       |
       v
  qcom_pcie (Qualcomm PCIe controller driver)
       |
       v
  PCIe2 Hardware (0x1c10000)
```

### mhi_pci_generic

The PCIe MHI controller driver probes the SDX55M via PCI ID matching. The device uses
a custom configuration entry added by the `mhi-foxconn-sdx55-add-firmware.patch`:

```c
static struct mhi_pci_dev_info mhi_embedded_sdx55_info = {
    .name = "embedded-sdx55m",
    .fw = "qcom/sdx55m/sbl1.mbn",
    .edl = "qcom/sdx55m/edl.mbn",      // Not used in normal operation
    .config = &embedded_sdx55_config,
    .bar_num = MHI_PCI_DEFAULT_BAR_NUM, // BAR0
    .dma_data_width = 32,
    .mru_default = 32768,               // 32 KB max receive unit
    .sideband_wake = false,
    .async_power_up = true,             // Don't block probe for modem
    .no_m3 = true,                      // Disable M3 suspend (see below)
    .poll_events = true,                // Poll event rings (MSI broken)
};
```

Key configuration choices:

- **`.async_power_up = true`**: The driver does not block during probe waiting for the
  modem to reach READY state. Instead, it starts BHI firmware upload and returns, with
  the rest of initialization happening asynchronously.

- **`.no_m3 = true`**: Disables MHI M3 (suspend) state transitions. Without this, the
  runtime PM subsystem cancels the event ring poll worker before checking the suspend
  result. On this device, M3 transitions at ~22.5 seconds cause the poll worker to stop,
  and the host misses all subsequent modem events. This was a root cause of early modem
  instability.

- **`.poll_events = true`**: Enables periodic event ring polling instead of relying on
  MSI (Message Signaled Interrupts). On this embedded SDX55M, MSI vector 0 (BHI) fires
  once during PBL-to-SBL transition but event ring MSI vectors 1-6 never fire. This is
  believed to be a DesignWare PCIe MSI controller issue specific to this hardware.

### mhi_sahara_sdx55m

The SAHARA protocol handler (see [sahara-protocol.md](sahara-protocol.md)) is a standalone
MHI channel driver that registers for the "SAHARA" channel name. It handles both cold-boot
firmware download (mode=0) and runtime EFS dump synchronization (mode=2).

The driver is adapted from `drivers/accel/qaic/sahara.c` (the Qualcomm AI Cloud
accelerator's SAHARA implementation), modified for MHI channel transport.

**This driver is part of the kernel package**, not the device package. Changes to
`mhi_sahara_sdx55m.c` require rebuilding `linux-postmarketos-qcom-sm8250`.

## MHI Channel Configuration

### Channel Table

| Channel | Name | EE | Event Ring | Elements | Direction | Purpose |
|---------|------|----|------------|----------|-----------|---------|
| 2/3 | SAHARA | SBL | ER1 | 128 | UL/DL | Firmware download |
| 4/5 | DIAG | AMSS | UL:ER1, DL:ER3 | 64 | UL/DL | Diagnostic commands |
| 10/11 | EFS | AMSS | ER1 | 64 | UL/DL | EFS SAHARA sync |
| 12/13 | MBIM | AMSS | ER0 | 4 | UL/DL | MBIM control |
| 14/15 | QMI | AMSS | UL:ER1, DL:ER2 | 64 | UL/DL | QMI messages |
| 20/21 | IPCR | AMSS | ER2 | 64 | UL/DL | QRTR transport |
| 25 | BL | SBL | ER1 | 32 | DL | Boot loader |
| 34/35 | FIREHOSE | FP | ER0 | — | UL/DL | EDL firehose |
| 46/47 | IP_SW0 | AMSS | UL:ER2, DL:ER3 | 64 | UL/DL | Software IP path |
| 100/101 | IP_HW0 | AMSS | UL:ER4, DL:ER5 | — | UL/DL | Hardware-accelerated IP (IPA) |

### Event Ring Configuration

| Ring | Type | Elements | Purpose |
|------|------|----------|---------|
| ER0 | CTRL | 64 | Control channel events |
| ER1 | DATA | 256 | SAHARA/DIAG/EFS/QMI events |
| ER2 | SW_DATA | 256 | IPCR/IP_SW events |
| ER3 | SW_DATA | 64 | DIAG DL/IP_SW DL events |
| ER4 | HW | 1024 | IP_HW0 UL events |
| ER5 | HW | 2048 | IP_HW0 DL events |

### Event Ring Fix (Historical)

An early configuration bug had SAHARA channels pointing to event_ring=0 (CTRL) instead of
event_ring=1 (DATA). The modem SBL writes completions to ring 1 — the host never saw them
on ring 0, resulting in no SAHARA HELLO being received. The fix: event_ring 0 to 1,
num_elements 32 to 128, ee_mask set to SBL-only.

### Stock vs Mainline Channel Count

Stock Android configures 45 MHI channels (max-channels=111) with 17 event rings and
10 MSI vectors. The mainline port has approximately 15 channels. Missing channels include:
QMI1 (16/17), IP_CTRL (18/19), TF (22/23), DCI (26/27), DUN (32/33), satellite channels
(50-53, 70-73), AUDIO_VOICE (80), IP_HW_ADPL (102), IP_HW_QDSS (103), and several
RMNET/MHIP channels.

## Kernel Patches

The following patches are applied to the shared `linux-postmarketos-qcom-sm8250` kernel:

### arm-smmu-sdx55-identity.patch

Adds an IOMMU reserved direct mapping for the region 0xaf000000-0xafffffff. Without
this, the modem triggers SMMU faults at 0xaf400000 during DMA operations. The modem's
firmware uses physical addresses in this range for shared memory, and they must pass
through the SMMU untranslated.

Background: Three SMMU configurations were tested:
- SMMU disabled: BHI error 0xef120700 (DMA address outside inbound PCIe window)
- SMMU identity (all addresses): BHI error 0xef120200 (same problem)
- SMMU translated with reserved region: BHI succeeds (IOVAs within inbound window)

### mhi-embedded-modem-sbl.patch

Modifies the MHI core to handle the SBL execution environment, which is unique to
embedded modems that boot from PBL through SBL before reaching AMSS:

- Adds SBL to `MHI_POWER_UP_CAPABLE` EE mask
- Zeros CCABAP/ECABAP/CRCBAP before BHI (channel/event/command ring base addresses)
- Detects SBL after READY state and handles the SBL-to-AMSS transition
- SBL handler forces PM state to M0

### mhi-foxconn-sdx55-add-firmware.patch

Adds the `mhi_embedded_sdx55_info` device entry to `mhi_pci_generic` with the SDX55M's
PCI subsystem ID (17cb:010c). This is the entry point for the entire modem driver stack.
Key settings: `.no_m3 = true`, `.async_power_up = true`, `.poll_events = true`.

### mhi-event-ring-polling.patch

Changes the event ring polling interval. MSI delivery is unreliable on this embedded
SDX55M — vector 0 (BHI) fires once during PBL-to-SBL but event ring vectors 1-6 never
fire. This patch enables 5ms polling as a workaround. The 5ms interval speeds up SAHARA
transfer approximately 4x compared to the default timing.

### mhi-reinit-mmio-on-mission-mode.patch

Handles the doorbell offset change during the SBL-to-AMSS transition. The modem's MMIO
layout changes:

| Register | SBL Value | AMSS Value |
|----------|-----------|------------|
| CHDBOFF | 0x000 | 0x300 |
| ERDBOFF | 0xb00 | 0x700 |

The patch performs a minimal doorbell-only reinit — reading new offsets without writing
device registers. A full `mhi_init_mmio()` during AMSS transition disrupts the modem
and accelerates crashes.

### pcie-qcom-link-down-recovery.patch

Adds link-down recovery with a retry loop to the Qualcomm PCIe controller driver.
See [pcie-link-recovery.md](pcie-link-recovery.md) for details.

### pcie-qcom-allow-unbind.patch

Allows the Qualcomm PCIe controller driver to be unbound from sysfs. This is needed
for PCIe link recovery experiments where the controller must be torn down and re-probed.

## Device Tree Configuration

### PCIe2 Node

The Klein DTS enables PCIe2 with modem-specific configuration:

```dts
&pcie2 {
    status = "okay";
    pinctrl-0 = <&pcie2_default_state>, <&ap2mdm_active>, <&mdm2ap_active>;
    perst-gpios = <&tlmm 85 GPIO_ACTIVE_LOW>;
    wake-gpios = <&tlmm 87 GPIO_ACTIVE_LOW>;
    // ... regulators, iommu-map, etc.
};
```

### MDM GPIO Pinctrl Override

The upstream `sm8250.dtsi` defines `ap2mdm_active` and `mdm2ap_active` pinctrl nodes
(GPIO 56/57 and GPIO 1/3). The Klein DTS overrides these at the top level:

```dts
&ap2mdm_active {
    /delete-property/ output-high;
    /delete-property/ output-low;

    ap2mdm-status-pins {
        pins = "gpio56";
        function = "gpio";
        drive-strength = <16>;
        bias-disable;
        output-high;          /* AP alive signal */
    };

    ap2mdm-errfatal-pins {
        pins = "gpio57";
        function = "gpio";
        drive-strength = <16>;
        bias-disable;
        output-low;           /* No error */
    };
};
```

This drives GPIO 56 HIGH and GPIO 57 LOW from PCIe2 probe time (before the modem boots),
without using gpio-hogs. GPIO 56 remains unclaimed in the chardev, allowing userspace
control via `gpioset`.

### SMMU Configuration

The modem requires SMMU in translated mode with a reserved identity region:

```dts
&pcie2 {
    iommu-map = <0x0 &apps_smmu 0x1D00 0x1>,
                <0x100 &apps_smmu 0x1D01 0x1>;
};
```

The `arm-smmu-sdx55-identity.patch` adds the 0xaf000000-0xafffffff reserved region
that prevents SMMU faults during modem DMA operations.

## Kernel Configuration

### Required Modules (=m)

```
CONFIG_MHI_BUS=m
CONFIG_MHI_BUS_PCI_GENERIC=m
CONFIG_QRTR_MHI=m
CONFIG_MHI_NET=m
CONFIG_QCOM_IPA=m
```

### Required Built-in (=y)

```
CONFIG_QRTR=y
CONFIG_PCIEAER=y
CONFIG_HOTPLUG_PCI_PCIE=y
```

### Power Sequencing (for WiFi, shared infrastructure)

```
CONFIG_PCI_PWRCTRL=m
CONFIG_POWER_SEQUENCING=y
CONFIG_POWER_SEQUENCING_QCOM_WCN=y
```

## Userspace Services

### qrtr-ns

The QRTR nameserver daemon is required for QMI service discovery. Without it, QMI clients
cannot find services on the modem's QRTR node (node 3). Run as a systemd service.

### pd-mapper and tqftpserv

The `pd-mapper` service reports "no pd maps available" for the SDX55M. This is expected
and correct — pd-mapper is designed for internal remoteproc-based subsystems, not external
PCIe modems. The SDX55M does not register as a remoteproc device.

Similarly, `tqftpserv` (the QRTR TFTP server) scans `/sys/class/remoteproc/` and finds
no entry for the SDX55M. Testing confirms the modem makes zero QRTR TFTP requests
during normal operation. Both services are irrelevant for external PCIe modems.

### ModemManager

ModemManager detects the SDX55M but has reliability issues:

- `qrtr3` (QRTR-based modem port) times out after 10 consecutive attempts, causing
  ModemManager to mark the modem as invalid
- QMUX path (`/dev/wwan0qmi0`) hangs on CID (Client ID) allocation
- Manual QRTR access via `qmicli -d qrtr://3` works reliably
- Restarting ModemManager after the modem is up sends SIGKILL to `qmi-proxy`, creating
  stale QRTR clients that prevent reconnection. Recovery requires a device reboot.

## QRTR Debugging Notes

- `/proc/net/qrtr` only shows LOCAL sockets — an empty listing does not mean QRTR is dead
- Stale QRTR clients (from killed processes) send DEL_CLIENT notifications that can
  disrupt modem services. Always reboot rather than killing QRTR-using processes.
- The modem exposes 40+ QRTR services on node 3 when running normally
