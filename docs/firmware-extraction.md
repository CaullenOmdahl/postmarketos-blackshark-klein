# Firmware Extraction Guide

This document explains how to obtain the proprietary firmware blobs required by
the `firmware-blackshark-klein` package for the Black Shark 3 postmarketOS
port.

## Overview

The Black Shark 3 requires proprietary firmware for the GPU, audio/compute/
sensor DSPs, video encoder/decoder, modem, touchscreen, and IP accelerator.
These blobs are extracted from the stock Android ROM and packaged into the
`firmware-blackshark-klein` Alpine package, which installs them to
`/lib/firmware/` on the device.

The firmware package is split into subpackages by subsystem, allowing
individual components to be installed or omitted as needed.

## Required Firmware Files

### SM8250 SoC Firmware

These files are installed to `/lib/firmware/qcom/sm8250/blackshark/klein/`:

| File | Subsystem | Description |
|------|-----------|-------------|
| `a650_zap.mbn` | Adreno GPU | GPU shader processor microcode |
| `a650_gmu.bin` | Adreno GPU | GPU microcontroller firmware |
| `a650_sqe.fw` | Adreno GPU | GPU sequencer firmware |
| `adsp.mbn` | ADSP | Audio DSP firmware |
| `cdsp.mbn` | CDSP | Compute DSP firmware |
| `slpi.mbn` | SLPI | Sensor Low Power Island firmware |
| `venus.mbn` | Venus | Video encoder/decoder firmware |
| `ipa_fws.mbn` | IPA | IP Accelerator firmware (network offload) |

Note: The Adreno GPU also requires `firmware-qcom-adreno-a650` from the
upstream `linux-firmware` repository (pulled in automatically as a dependency).

### SDX55M Modem Firmware

These files are installed to `/lib/firmware/qcom/sdx55m/`:

| File | Description |
|------|-------------|
| `sbl1.mbn` | Secondary bootloader (loaded via MHI BHI) |
| `qdsp6sw.mbn` | Modem DSP software (main firmware image) |
| `tz.mbn` | TrustZone secure world firmware |
| `hyp.mbn` | Hypervisor firmware |
| `aop.mbn` | Always-On Processor firmware |
| `devcfg.mbn` | Device configuration data |
| `multi_image.mbn` | Multi-image container |
| `multi_image_qti.mbn` | QTI multi-image container |
| `xbl_cfg.elf` | Bootloader configuration |
| `apps.mbn` | Applications processor firmware |
| `acdb.mbn` | Audio calibration database |
| `mdmddr.mbn` | Modem DDR training data |
| `apdp.mbn` | AP debug policy |
| `sec.elf` | Security configuration |

The modem firmware is loaded in a specific sequence during boot: PBL loads
`sbl1.mbn` via MHI BHI, then SBL enters SAHARA mode and requests the
remaining images (`qdsp6sw.mbn`, `tz.mbn`, etc.) one at a time. The kernel
SAHARA driver handles this protocol automatically.

### Touchscreen Firmware

| File | Install Path | Description |
|------|-------------|-------------|
| `synaptics_reflash_firmware_klein.img` | `/lib/firmware/` | Synaptics TCM S3908 touchscreen firmware |

### Hexagonfs Sensor Configs

The `hexagonfs/` directory contains JSON configuration files for the SLPI
sensor subsystem. These are installed to
`/usr/share/qcom/sm8250/blackshark/klein/` and provide hardware-specific
calibration data for the accelerometer, gyroscope, magnetometer, ambient light
sensor, and proximity sensor.

## Method 1: Extract from OTA Payload

This is the recommended approach. Download a full OTA package and extract the
needed partition images.

### Download a full OTA

The CN firmware `KLEN2108271OS00MR0` is the recommended version for modem
firmware (see "Modem Firmware Versions" below). Full OTA packages can be
obtained from the Black Shark OTA CDN:

```
http://cdn-ota.blackshark.com/KLE-A0/<version>/full/<filename>.zip
```

### Extract partition images

Use [payload-dumper-go](https://github.com/nicholasgasior/payload-dumper-go)
to extract partition images from the OTA `payload.bin`:

```bash
payload-dumper-go -o output/ payload.bin
```

This produces raw partition images including `vendor.img`, `modem.img`, and
others.

### Extract firmware from partition images

Mount the vendor partition image and copy firmware files:

```bash
mkdir -p /tmp/vendor
sudo mount -o ro,loop output/vendor.img /tmp/vendor

# SM8250 SoC firmware
cp /tmp/vendor/firmware/a650_zap.mbn sm8250/
cp /tmp/vendor/firmware/a650_gmu.bin sm8250/
cp /tmp/vendor/firmware/a650_sqe.fw sm8250/
cp /tmp/vendor/firmware/adsp.mbn sm8250/
cp /tmp/vendor/firmware/cdsp.mbn sm8250/
cp /tmp/vendor/firmware/slpi.mbn sm8250/
cp /tmp/vendor/firmware/venus.mbn sm8250/
cp /tmp/vendor/firmware/ipa_fws.mbn sm8250/

# Touchscreen firmware
cp /tmp/vendor/firmware/synaptics_reflash_firmware_klein.img touchscreen/

# Hexagonfs sensor configs
cp -r /tmp/vendor/etc/sensors/config/ hexagonfs/sensors/config/
cp /tmp/vendor/etc/sensors/sns_reg_config hexagonfs/sensors/

sudo umount /tmp/vendor
```

For modem firmware, mount the modem partition image:

```bash
mkdir -p /tmp/modem
sudo mount -o ro,loop output/modem.img /tmp/modem

# SDX55M modem firmware (files are under image/sdx55m/)
cp /tmp/modem/image/sdx55m/sbl1.mbn sdx55m/
cp /tmp/modem/image/sdx55m/qdsp6sw.mbn sdx55m/
cp /tmp/modem/image/sdx55m/tz.mbn sdx55m/
cp /tmp/modem/image/sdx55m/hyp.mbn sdx55m/
cp /tmp/modem/image/sdx55m/aop.mbn sdx55m/
cp /tmp/modem/image/sdx55m/devcfg.mbn sdx55m/
cp /tmp/modem/image/sdx55m/multi_image.mbn sdx55m/
cp /tmp/modem/image/sdx55m/multi_image_qti.mbn sdx55m/
cp /tmp/modem/image/sdx55m/xbl_cfg.elf sdx55m/
cp /tmp/modem/image/sdx55m/apps.mbn sdx55m/
cp /tmp/modem/image/sdx55m/acdb.mbn sdx55m/
cp /tmp/modem/image/sdx55m/mdmddr.mbn sdx55m/
cp /tmp/modem/image/sdx55m/apdp.mbn sdx55m/
cp /tmp/modem/image/sdx55m/sec.elf sdx55m/

sudo umount /tmp/modem
```

### Note on delta OTAs

Delta OTA packages (incremental updates) cannot be used directly. Some delta
partitions use PUFFDIFF operations that extraction tools cannot process. Modem
partitions in deltas use BROTLI_BSDIFF which does work, but only if the
matching base image is available. Always prefer full OTA packages.

## Method 2: Extract from Running Stock Android

If the device is currently running stock Android with ADB access, firmware can
be pulled directly:

```bash
# SM8250 SoC firmware
adb pull /vendor/firmware/a650_zap.mbn sm8250/
adb pull /vendor/firmware/a650_gmu.bin sm8250/
adb pull /vendor/firmware/a650_sqe.fw sm8250/
adb pull /vendor/firmware/adsp.mbn sm8250/
adb pull /vendor/firmware/cdsp.mbn sm8250/
adb pull /vendor/firmware/slpi.mbn sm8250/
adb pull /vendor/firmware/venus.mbn sm8250/
adb pull /vendor/firmware/ipa_fws.mbn sm8250/

# Touchscreen
adb pull /vendor/firmware/synaptics_reflash_firmware_klein.img touchscreen/

# Sensor configs
adb pull /vendor/etc/sensors/config/ hexagonfs/sensors/config/
adb pull /vendor/etc/sensors/sns_reg_config hexagonfs/sensors/

# Modem firmware (modem_a partition must be mounted)
adb shell "su -c mount -o ro /dev/block/by-name/modem_a /tmp/modem_a"
adb pull /tmp/modem_a/image/sdx55m/ sdx55m/
```

Root access (via `su` or a rooted ROM) is required for the modem partition.

## Method 3: OTA API

The Black Shark OTA API can be queried programmatically to discover available
firmware versions and download URLs. This is primarily useful for obtaining
specific firmware revisions.

- **CN endpoint**: `https://ota-api.blackshark.com/upgrade_check/`
- **CDN base**: `http://cdn-ota.blackshark.com/KLE-A0/`
- **Global (KLE-H0)**: Returns error 208 on all endpoints (delisted as of
  2024).

For full API documentation including authentication, request format, and a
Python implementation, see `docs/research/blackshark-ota-api.md`. For the
complete CN firmware delta chain (12 incremental updates from MP4 through MR6),
see `docs/research/cn-ota-chain.md`.

## Modem Firmware Versions

Two firmware revisions are relevant. The choice of modem firmware directly
affects modem functionality:

### MP3 (MPSS.HI.1.0.c8) -- 2020

- Ships with the original `KLEN2008060OS00MP3` firmware.
- **Does NOT support PDC LOAD** -- every attempt returns error 23 (INTERNAL).
- Suitable only for basic modem boot testing, not for carrier configuration.

### MR0 (MPSS.HI.2.0.c7-00168) -- 2021

- Ships with `KLEN2108271OS00MR0` firmware.
- **Required for PDC LOAD** (carrier config provisioning via QMI PDC service).
- This is the recommended modem firmware version.

### Verifying the active modem firmware version

After the modem boots, query the firmware revision via QMI:

```bash
qmicli -d qrtr://3 --dms-get-revision
```

Expected output for MR0:

```
[/dev/qrtr3] Device revision retrieved:
        Revision: 'MPSS.HI.2.0.c7-00168-SDX55_RMTEFS_PACK-1  1  [...]'
```

If the output shows `c8` instead of `c7-00168`, MP3 firmware is active and
must be replaced with MR0 for full functionality.

## EFS Partitions

The EFS (Embedded File System) partitions contain device-specific calibration
data, IMEI, and radio configuration. They are **not included** in the firmware
package because they are unique to each device.

### Storage locations

| Partition | Block device | Size | Contents |
|-----------|-------------|------|----------|
| `mdm1m9kefs1` | `/dev/sdf7` | 8 MB | Primary EFS |
| `mdm1m9kefs2` | `/dev/sdf8` | 8 MB | Backup EFS |
| `mdm1m9kefs3` | `/dev/sdf6` | 8 MB | Tertiary EFS (FSG) |

Note: `modemst1` and `modemst2` partitions also exist on the device but belong
to the internal SoC modem (unused on SM8250 with external SDX55M). They
contain only zeroes and are irrelevant.

### How EFS is loaded

At boot, the `modem-efs-load.service` copies the raw EFS partition contents
into `/lib/firmware/qcom/sdx55m/` as `efs1.bin`, `efs2.bin`, and `efs3.bin`.
The kernel SAHARA driver then serves these files to the modem during its
firmware download sequence.

### EFS backup

EFS partitions should be backed up before any modem experimentation. Loss of
EFS data means loss of the device's IMEI and radio calibration:

```bash
dd if=/dev/sdf7 of=efs1-backup.bin bs=4096
dd if=/dev/sdf8 of=efs2-backup.bin bs=4096
dd if=/dev/sdf6 of=efs3-backup.bin bs=4096
```

### EFS writeback

EFS writeback (where the modem's runtime EFS changes are written back to the
UFS partitions) is **disabled by default** via the kernel command line parameter
`mhi_sahara_sdx55m.efs_writeback=N`. This prevents accidental corruption of
the EFS partitions during development. Enabling writeback requires changing
this parameter to `Y` in the deviceinfo kernel command line.

## Installation

After extracting all firmware files, package them into the firmware tarball and
rebuild the package.

### 1. Create the tarball

Organize the extracted files into the expected directory structure:

```
blackshark-klein-firmware/
    sm8250/
        a650_zap.mbn
        a650_gmu.bin
        a650_sqe.fw
        adsp.mbn
        cdsp.mbn
        slpi.mbn
        venus.mbn
        ipa_fws.mbn
    sdx55m/
        sbl1.mbn
        qdsp6sw.mbn
        tz.mbn
        hyp.mbn
        aop.mbn
        devcfg.mbn
        multi_image.mbn
        multi_image_qti.mbn
        xbl_cfg.elf
        apps.mbn
        acdb.mbn
        mdmddr.mbn
        apdp.mbn
        sec.elf
    touchscreen/
        synaptics_reflash_firmware_klein.img
    hexagonfs/
        sensors/
            config/
                *.json
            sns_reg_config
```

Create the tarball from within the directory containing these subdirectories
(the tarball must NOT contain a top-level wrapper directory):

```bash
tar czf blackshark-klein-firmware.tar.gz sm8250/ sdx55m/ touchscreen/ hexagonfs/
```

### 2. Place the tarball

Copy the tarball into the firmware package directory:

```bash
cp blackshark-klein-firmware.tar.gz \
   pmaports/device/testing/firmware-blackshark-klein/
```

### 3. Update checksums and rebuild

```bash
pmbootstrap checksum firmware-blackshark-klein
pmbootstrap build --force firmware-blackshark-klein
```

### 4. Rebuild the installation image

```bash
printf '147147\n147147\n' | pmbootstrap install
```

The firmware files will be included in the rootfs image and installed to
`/lib/firmware/` when the device boots.
