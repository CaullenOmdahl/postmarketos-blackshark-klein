# Black Shark 3 (klein) -- Hardware Status

postmarketOS port for the Xiaomi Black Shark 3 gaming phone (codename **klein**).

Last updated: 2026-03-25

---

## Device Overview

| Property        | Value                                                    |
|-----------------|----------------------------------------------------------|
| Codename        | `blackshark-klein`                                       |
| Manufacturer    | Xiaomi (Black Shark)                                     |
| SoC             | Qualcomm SM8250 (Snapdragon 865)                         |
| CPU             | 8 cores (1x Cortex-A77 @ 2.84 GHz, 3x A77 @ 2.42 GHz, 4x A55 @ 1.80 GHz) |
| GPU             | Adreno 650                                               |
| RAM             | 7.4 GB (LPDDR5)                                         |
| Storage         | UFS 3.1                                                  |
| Display         | 6.67" AMOLED, 1080x2400 @ 60 Hz                         |
| Battery         | 4720 mAh (dual-cell)                                    |
| Modem           | Qualcomm SDX55M (Snapdragon X55), external die via PCIe |
| Bootloader      | Unlocked (via EDL/firehose), secure boot fused on        |
| Partition scheme| A/B slots, dynamic super partition                       |
| Boot image      | Android boot header v2                                   |

---

## Feature Status

| Feature          | Status        | Notes                                                                 |
|------------------|---------------|-----------------------------------------------------------------------|
| Display          | Working       | 1080x2400 @ 60 Hz via DSI1, Iris display processor bypassed          |
| Touchscreen      | Working       | Synaptics S3908, out-of-tree driver (built-in)                        |
| WiFi             | Working       | QCA6390 hw2.0, ath11k_pci, 802.11ax                                  |
| Bluetooth        | Working       | QCA6390 on UART6, hci0 UP RUNNING                                    |
| GPU              | Working       | Adreno 650, firmware loaded (a650_gmu.bin, a650_sqe.fw)              |
| USB networking   | Working       | usb0 NCM gadget at 172.16.42.1, SSH accessible                       |
| Volume keys      | Working       | Kernel input events confirmed; desktop integration requires PipeWire Pulse |
| Modem            | Partial       | SDX55M boots to AMSS, SIM detected, stuck offline (QMI DeviceNotReady) |
| Battery          | Partial       | PM8150B fuel gauge + charger DTS nodes committed, not yet deployed    |
| Sensors          | Not Working   | SLPI disabled -- sensor registry config needs path rewrite for pmOS   |
| Speaker audio    | Not Working   | MAX98937 amps detected on I2C; wrong register map in kernel driver    |
| Camera           | Not Working   | Not yet investigated                                                  |
| GPS              | Not Working   | Dependent on modem reaching online mode                               |
| NFC              | N/A           | Not present on KLE-H0 (non-Pro model)                                |
| Fingerprint      | Not Working   | Not yet investigated                                                  |
| Gaming buttons   | Not Working   | Hardware identified (GPIOs mapped), driver not yet configured         |

---

## Kernel

- **Version**: 6.17.0 `linux-postmarketos-qcom-sm8250` (shared community package)
- **Architecture**: AArch64, SMP, KASLR enabled
- **Cores**: 8 (all online)
- **Kernel command line**: `clk_ignore_unused pd_ignore_unused initcall_blacklist=simpledrm_platform_driver_init`

The `clk_ignore_unused` and `pd_ignore_unused` parameters prevent the kernel from gating clocks and power domains that have no Linux driver attached. This is a stability measure during early porting -- removing them later will improve boot speed at the risk of disabling hardware whose drivers are not yet upstreamed.

The `simpledrm` blacklist prevents the generic framebuffer driver from claiming the display before the MSM DRM driver can probe, which would block the real panel driver.

### Notable kernel configuration

- Panel driver built as `=y` (built-in), not `=m` (module). The DRM MSM driver requires the panel to probe before DSI initialization completes, and modules are not loaded during initramfs.
- MHI bus and PCI generic driver as modules (`MHI_BUS=m`, `MHI_BUS_PCI_GENERIC=m`) for the external SDX55M modem.
- QRTR built-in (`QRTR=y`) for QMI communication with the modem over PCIe.
- Power sequencing built-in (`POWER_SEQUENCING=y`, `POWER_SEQUENCING_QCOM_WCN=y`) for WiFi/BT chip bringup.

### Kernel patches (Klein-specific)

| Patch | Purpose |
|-------|---------|
| `arm-smmu-sdx55-identity.patch` | SMMU identity mapping for SDX55M PCIe modem |
| `mhi-embedded-modem-sbl.patch` | MHI SBL boot support for embedded modem topology |
| `mhi-foxconn-sdx55-add-firmware.patch` | SDX55M PCI device entry (`.no_m3=true`, async power up) |
| `mhi-event-ring-polling.patch` | 5 ms event ring polling (workaround for broken MSI on embedded SDX55M) |
| `pcie-qcom-allow-unbind.patch` | Allow PCIe controller unbind for modem recovery |
| `pcie-qcom-link-down-recovery.patch` | PCIe link-down recovery with retry loop (300 s total) |
| `nt37801-klein-resolution.patch` | Disable DSC for NT37800 panel at native 1080x2400 |
| `mhi_sahara_sdx55m.c` | SAHARA protocol driver with EFS dump handling |

---

## Display

| Property       | Value                                              |
|----------------|----------------------------------------------------|
| Panel IC       | Novatek NT37800 (BOE panel module)                 |
| DT compatible  | `novatek,nt37801`                                  |
| Interface      | MIPI DSI1 (not DSI0), command mode                 |
| Resolution     | 1080x2400 @ 60 Hz                                  |
| Compression    | Disabled (uncompressed)                            |
| Color depth    | 24-bit RGB                                         |

### Pixelworks Iris bypass

The Black Shark 3 includes a Pixelworks Iris display co-processor between the SoC DSI output and the physical panel. In stock Android, the SoC sends frames at 1440x3120 with Display Stream Compression (DSC) parameters targeting the Iris chip, which then handles upscaling and panel communication.

The postmarketOS port bypasses the Iris chip entirely by driving GPIO 71 high, which routes DSI traffic directly from the SoC to the panel. This requires communicating at the panel's native resolution (1080x2400) rather than the Iris-targeted 1440x3120.

### Root cause of display fix

The stock DTBO's DSC parameters (slice height, slice width, bits-per-component) were configured for the Iris co-processor, not for the NT37800 panel itself. Applying those DSC parameters in bypass mode produced a corrupted or blank display. The fix disables DSC entirely via a kernel patch (`nt37801-klein-resolution.patch`), driving the panel at 1080x2400 uncompressed.

Re-enabling DSC with correct NT37800-native parameters is possible but requires access to the panel datasheet for the correct DSC configuration values.

---

## Touchscreen

| Property       | Value                                              |
|----------------|----------------------------------------------------|
| Controller IC  | Synaptics TCM S3908                                |
| Bus            | I2C bus 13, address 0x4B                           |
| IRQ            | GPIO 39, level-low trigger                         |
| Reset          | GPIO 38, active-low                                |
| Power (VDD)    | `vreg_l13a_3p0` (3.0 V)                           |
| Power (VCC)    | `vreg_l1c_1p8` (1.8 V)                            |
| Driver         | `synaptics_tcm_oncell.c` (out-of-tree, built-in)  |
| DT compatible  | `syna,s3908`                                       |

The stock DTBO incorrectly declared the touchscreen as an ST Microelectronics FTS controller (`st,fts`) at address 0x49. The actual hardware is a Synaptics TCM S3908 at address 0x4B, identified through I2C bus scanning on the live device. The IRQ must be configured as `IRQ_TYPE_LEVEL_LOW` -- edge-falling does not generate interrupts reliably on this hardware.

An out-of-tree Synaptics TCM oncell driver is included in the port and compiled as a built-in (`=y`). The driver source is maintained at `drivers/input/touchscreen/synaptics_tcm_oncell.c`.

---

## WiFi and Bluetooth

| Property          | Value                                           |
|-------------------|-------------------------------------------------|
| Chip              | Qualcomm QCA6390 hw2.0                          |
| WiFi interface    | PCIe0, `ath11k_pci` driver, `wlan0`             |
| WiFi firmware     | ath11k (version 0x10121492)                      |
| BT interface      | UART6, `hci0`                                    |
| BT firmware       | `htbtfw20.tlv`, `htnv20.bin`                     |
| Firmware packages | `linux-firmware-ath11k`, `linux-firmware-qca`    |

### Root cause of the WiFi/BT fix

Two issues prevented the QCA6390 from initializing:

1. **Pinctrl misconfiguration.** The WLAN_EN and BT_EN GPIO pins were configured with `output-high` in the device tree pinctrl nodes. This forced the enable lines high before the power sequencing controller had completed its voltage ramp sequence, violating the chip's power-on timing requirements. The fix changed both pins to `output-low`, allowing the `pwrseq` (power sequencing) framework to assert them at the correct time.

2. **Voltage regulator mismatch.** The `vddpmu` and `vddrfa0p95` supplies were sourced from `vreg_s6a`, which did not provide the correct voltage for this board. The fix changed the supply to `vreg_s2f` (PM8009 SMPS2), matching the actual board design.

### Kernel configuration

- `PCI_PWRCTRL=m` -- PCI power control (hidden tristate, selected automatically)
- `POWER_SEQUENCING=y` -- power sequencing framework (built-in)
- `POWER_SEQUENCING_QCOM_WCN=y` -- Qualcomm WCN power sequencing (built-in)

The QRB5165-RB5 reference board device tree served as the primary DTS reference for WiFi and Bluetooth node configuration.

---

## Modem (SDX55M)

| Property          | Value                                                |
|-------------------|------------------------------------------------------|
| Chip              | Qualcomm SDX55M (Snapdragon X55)                     |
| Type              | External modem on separate die (not PAS remoteproc)  |
| Connection        | PCIe2 @ 0x1c10000                                    |
| PCI ID            | 17cb:0306                                            |
| Driver            | `mhi_pci_generic`                                    |
| Firmware          | MPSS.HI.2.0.c7-00168 (MR0 release)                  |
| Capabilities      | CDMA-EVDO, GSM-UMTS, LTE (bands 1-43+), 5G NR       |
| Boot flow         | PBL -> BHI (sbl1.mbn) -> SBL -> SAHARA (qdsp6sw.mbn etc.) -> AMSS |

### Current status: Partial

The modem boots fully through AMSS and is stable indefinitely. WWAN ports (`wwan0qmi0`, `wwan0mbim0`, `wwan0qcdm0`) are present and persistent. QRTR exposes 40+ services on node 3. ModemManager detects the modem and identifies the SIM card (PIN2 locked, 3 retries remaining). The modem reports support for CDMA-EVDO, GSM-UMTS, LTE, and 5G NR.

The current blocker is **DeviceNotReady (QMI error 52)** -- the modem is stuck in offline mode. The DMS (Device Management Service) reports band capabilities as "none", which prevents the modem from transitioning to online mode. NAS (Network Access Service) has full band capabilities from boot, but DMS acts as the gatekeeper.

The root cause is that hardware MCFG (Modem Configuration Framework) activation requires a full modem restart. The restart completes firmware loading via SAHARA, but the PCIe link drops irrecoverably between the firmware and EFS (Embedded File System) phases. Stock Android solves this through the ESOC (External SOC) driver, which can warm-reset the modem's dedicated PMIC (PMXPrairie) via SPMI -- a capability not currently available in the mainline kernel because the modem PMIC is not on the application processor's SPMI bus.

### EFS (Embedded File System)

The SDX55M requires three 8 MB EFS partitions (`mdm1m9kefs1`, `mdm1m9kefs2`, `mdm1m9kefs3`) stored on UFS. A custom SAHARA protocol driver (`mhi_sahara_sdx55m.c`) handles periodic EFS dump cycles, which require completing the full MEMORY_READ + RESET protocol sequence. Failing to send the SAHARA RESET after a dump causes the modem to crash via PS_HOLD warm reset within approximately 26 seconds.

### MDM GPIOs

| GPIO | Name              | Direction | Function                          |
|------|-------------------|-----------|-----------------------------------|
| 56   | ap2mdm-status     | Output    | Signals AP alive to modem         |
| 57   | ap2mdm-errfatal   | Output    | Signals fatal error to modem      |
| 1    | mdm2ap-errfatal   | Input     | Modem fatal error notification    |
| 3    | mdm2ap-status     | Input     | Modem alive indicator (HIGH=alive)|

---

## Audio

| Property          | Value                                           |
|-------------------|-------------------------------------------------|
| Codec             | Qualcomm WCD9380 (SoundWire)                    |
| Speaker amplifiers| Maxim MAX98937 (x2)                             |
| Left amp          | I2C2, address 0x39                              |
| Right amp         | I2C3, address 0x3a                              |
| Amp reset         | GPIO 98                                         |
| Audio bus         | TERT_MI2S_RX (tertiary MI2S)                    |

### Current status: Not Working

Both MAX98937 amplifier ICs respond to I2C communication and are detected on the bus. The MI2S clock signals (BCLK, WS) and data line SD0 (GPIO 134) toggle correctly. However, no audible output is produced.

There are two identified issues:

1. **Register map mismatch.** The stock device tree declares the amplifiers with the `maxim,max98927` compatible string (a legacy binding), but the actual hardware is MAX98937, which has a different register map. The in-tree `max98927` kernel driver writes to incorrect register addresses for MAX98937 hardware. A correct driver would need the MAX98937-specific register definitions.

2. **MI2S data line routing.** The ADSP only outputs audio data on SD0 (GPIO 134) for `TERT_MI2S_RX`. The second data line SD1 (GPIO 137) receives no data, which may be required for stereo speaker output depending on the amplifier wiring.

The internal tone generator test (which bypasses the audio path and generates tones directly within the amplifier) is also silent, suggesting an additional issue beyond data routing -- potentially related to boost converter configuration, squelch settings, or a physical connection problem.

---

## Volume Keys

| Button      | Hardware                     | Driver          | Input event |
|-------------|------------------------------|-----------------|-------------|
| Volume Up   | PM8150 GPIO6                 | gpio-keys       | event0      |
| Volume Down | PMIC RESIN_N                 | pm8941_pwrkey   | event3      |

Both volume keys generate correct kernel input events (confirmed via `evtest`). Desktop environment integration requires installing `pipewire-pulse` and `pipewire-pulse-systemd` for the GNOME Settings Daemon media keys handler (`gsd-media-keys`) to function.

---

## Gaming Hardware

The Black Shark 3 includes several gaming-specific hardware features. None are currently enabled in the postmarketOS port, but the hardware has been identified and GPIO-mapped.

| Feature            | Hardware                                | GPIOs           | Status      |
|--------------------|-----------------------------------------|-----------------|-------------|
| Left shoulder button  | Capacitive touch sensor              | GPIO 22 (KEY_F1)| Not Working |
| Right shoulder button | Capacitive touch sensor              | GPIO 99 (KEY_F2)| Not Working |
| Shark mode switch     | Physical toggle                      | GPIO 77         | Not Working |
| Force sensors         | NIF ni_force (x4)                    | I2C 0x46/0x47, IRQ GPIO 112/118 | Not Working |

The shoulder buttons and shark mode switch can be enabled as `gpio-keys` entries in the device tree. The force sensors (pressure-sensitive areas on the phone's sides) use a custom NIF driver and I2C interface.

### Hardware not present on this model

The following features are exclusive to the Black Shark 3 Pro (codename **mobius**, KLE-H0 Pro) and are not present on the standard Black Shark 3:

- Stepper motor (pop-up shoulder triggers)
- PEI (piezoelectric) haptics
- Hall sensors
- NFC
- PCIe1 (second PCIe lane)
- Logo and side-B LEDs

---

## Sensor Architecture

| Sensor                | IC                          | Bus              |
|-----------------------|-----------------------------|------------------|
| IMU (accel + gyro)    | STMicroelectronics LSM6DSO  | SPI bus 3, IRQ GPIO 123 |
| Magnetometer          | AKM AK0991x                 | I2C              |
| Ambient light / Prox  | AMS TMD3702 + Sensortek STK36xx | I2C          |

### Current status: Not Working (SLPI disabled)

All sensors on the Black Shark 3 are routed through the SLPI (Sensor Low-Power Island) DSP, not through direct I2C or SPI access from the application processor. The SLPI remoteproc is currently **disabled** in the device tree (`status = "disabled"`).

The reason for disabling SLPI is that the sensor registry configuration (`sns_reg_config`) contains hardcoded Android vendor paths (`/mnt/vendor/persist/sensors/registry/`) that do not exist on postmarketOS. When SLPI is enabled with these incorrect paths, the DSP enters a crash loop (24+ crashes in under 2 minutes).

### Steps to enable sensors

1. Rewrite `sns_reg_config` to use postmarketOS-compatible paths (e.g., `/usr/share/qcom/sm8250/blackshark/klein/`).
2. Rebuild the firmware tarball to include the `hexagonfs/` sensor registry configuration files.
3. Configure `hexagonrpcd` for systemd (the stock configuration targets OpenRC). A systemd drop-in override (`hexagonrpcd-sdsp-override.conf`) is needed to pass the correct registry path via `-R`.
4. Set `remoteproc@a400000 status = "okay"` in the device tree.

### Expected userspace stack

Once enabled, the sensor data path is:

```
hexagonrpcd -> SLPI DSP -> libssc -> iio-sensor-proxy -> D-Bus -> Phosh
```

---

## Performance Tuning

The device package includes several performance optimizations applied automatically at boot.

### UFS storage tuning

Applied via udev rule (`99-ufs-tuning.rules`):

| Parameter       | Value   | Rationale                                                      |
|-----------------|---------|----------------------------------------------------------------|
| I/O scheduler   | `none`  | UFS has hardware command queuing; kernel scheduling adds overhead |
| Read-ahead      | 1024 KB | Increased from default to improve sequential read throughput   |

### VM sysctl tuning

Applied via sysctl configuration (`99-blackshark-klein.conf`):

| Parameter                  | Value | Rationale                                      |
|----------------------------|-------|-------------------------------------------------|
| `vm.dirty_expire_centisecs`| 500   | Flush dirty pages after 5 seconds               |
| `vm.dirty_writeback_centisecs` | 100 | Check for dirty pages every 1 second          |
| `vm.vfs_cache_pressure`   | 50    | Favor keeping dentries and inodes in cache       |

### Masked services

The following systemd services are masked in the device package APKBUILD to prevent them from interfering with the port. Masking persists across reflash.

| Service                  | Reason                                                    |
|--------------------------|-----------------------------------------------------------|
| `usb-moded`             | Switches USB from NCM gadget to mass storage, breaking SSH |
| `systemd-time-wait-sync`| Blocks boot completion indefinitely waiting for NTP        |
| `alsa-restore`          | Audio not functional yet; unmask when speaker support lands |
| `tuned` + `tuned-ppd`   | Power tuning daemon, not needed during development         |
| `udisks2`               | Disk management, not needed on phone                       |
| `systemd-oomd`          | OOM killer daemon; 7.4 GB RAM makes this unnecessary       |

---

## Boot Configuration

The device uses A/B slot partitioning. The current configuration:

| Partition    | Slot A                          | Slot B                            |
|--------------|---------------------------------|-----------------------------------|
| boot         | Stock 2020 boot.img (safety)    | postmarketOS boot.img             |
| vbmeta       | flags=2 (verification disabled) | flags=2 (verification disabled)   |
| dtbo         | Stock                           | Erased (DTS appended to kernel)   |
| rootfs       | Stock (super partition)         | postmarketOS (super partition)    |

The active slot is B. Slot A retains stock firmware as a recovery fallback.

### DTB matching

The Black Shark ABL (Android Bootloader) uses a custom `blackshark,board-id` property for DTB selection, separate from the standard Qualcomm `qcom,board-id`. Both must be present in the device tree:

- `qcom,board-id = <0x0b 0x00>` (standard Qualcomm CDT platform ID)
- `blackshark,board-id = <0x1010 0x00>` (Black Shark PVT hardware revision, read from ADC voltage divider)

Without both properties, ABL fails to find a matching DTB and crashes before any log output. This was the root cause of all initial boot failures during the porting effort.
