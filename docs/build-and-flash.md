# Build and Flash Guide

This document covers building and flashing postmarketOS for the Black Shark 3
(codename `klein`, device identifier `blackshark-klein`).

## Prerequisites

- **pmbootstrap**: The postmarketOS build tool.
  Install per [the official guide](https://wiki.postmarketos.org/wiki/Pmbootstrap).
- **fastboot** and **adb**: Android platform tools for flashing and debugging.
- **USB-A to USB-C cable**: Required for flashing and USB networking.
- **Unlocked bootloader**: The Black Shark 3 bootloader must be unlocked via
  EDL/firehose before any custom images can be flashed. This is a one-time
  procedure that requires the Qualcomm Emergency Download (EDL) protocol.
- **avbtool**: Part of Android's `avb` tools, used to generate a disabled
  vbmeta image. Available in the `android-tools` package on most distributions.

## pmaports Setup

The Black Shark 3 port consists of three packages that must be present in the
pmbootstrap pmaports tree:

1. **device-blackshark-klein** -- device configuration, DTS overlay, modem
   services, and systemd integration.
2. **firmware-blackshark-klein** -- proprietary firmware blobs (GPU, DSP,
   modem, touchscreen, sensors). See
   [firmware-extraction.md](firmware-extraction.md) for how to obtain these.
3. **linux-postmarketos-qcom-sm8250** -- shared community kernel package (not
   device-specific, already in the pmaports tree).

### Copy device and firmware packages

The device and firmware packages live under `pmaports/device/testing/` in this
repository. Copy them into the pmbootstrap pmaports cache:

```bash
PMAPORTS=~/.local/var/pmbootstrap/cache_git/pmaports

cp -r pmaports/device/testing/device-blackshark-klein \
      "$PMAPORTS/device/testing/"

cp -r pmaports/device/testing/firmware-blackshark-klein \
      "$PMAPORTS/device/testing/"
```

### Add Klein DTS to the shared kernel APKBUILD

The Klein device tree source (`sm8250-blackshark-klein.dts`) must be listed as
a source file in the shared kernel package so it gets compiled into the kernel
build:

```
$PMAPORTS/device/community/linux-postmarketos-qcom-sm8250/APKBUILD
```

Add the DTS filename to the `source=` array and update the corresponding
`sha512sums` entry (see "Updating checksums" below).

## Build

All build commands are run from the host machine.

### 1. Update checksums

After modifying any source file referenced by an APKBUILD (including the DTS
and kernel config), regenerate checksums:

```bash
pmbootstrap checksum device-blackshark-klein
pmbootstrap checksum firmware-blackshark-klein
pmbootstrap checksum linux-postmarketos-qcom-sm8250
```

### 2. Build the kernel

```bash
pmbootstrap build --force linux-postmarketos-qcom-sm8250
```

### 3. Build the device package

```bash
pmbootstrap build --force device-blackshark-klein
```

### 4. Build the firmware package

```bash
pmbootstrap build --force firmware-blackshark-klein
```

### 5. Generate the installation image

The `printf` pipe supplies the disk encryption password twice (once to set,
once to confirm). Replace `147147` with any preferred password:

```bash
printf '147147\n147147\n' | pmbootstrap install
```

### Clean build environment

If builds fail due to stale state, wipe the chroot:

```bash
pmbootstrap zap
```

Then repeat from step 1.

## Flash

All flash commands target **slot B**. Slot A retains stock firmware as a safety
net.

### 1. Flash rootfs to the super partition

```bash
pmbootstrap flasher flash_rootfs
```

### 2. Flash kernel to boot_b

```bash
pmbootstrap flasher flash_kernel
```

### 3. Flash disabled vbmeta

A vbmeta image with verification disabled (flags=2) is **required** for
booting a custom OS. Generate it with `avbtool`:

```bash
avbtool make_vbmeta_image --flags 2 --output vbmeta-disabled.img
```

Then flash to both vbmeta slots:

```bash
fastboot flash vbmeta_b vbmeta-disabled.img
fastboot flash vbmeta_system_b vbmeta-disabled.img
```

### 4. Set the active slot

```bash
fastboot set_active b
```

### 5. Reboot

```bash
fastboot reboot
```

### Optional: Flash DTBO

The device package generates an empty DTBO image (`/boot/dtbo.img`) that
effectively erases the stock DTBO overlay. If needed:

```bash
fastboot flash dtbo_b /path/to/dtbo.img
```

## Critical Gotchas

### blackshark,board-id is required for DTB matching

The Black Shark ABL (Android Bootloader) uses a custom `blackshark,board-id`
property -- not the standard `qcom,board-id` -- to select the correct DTB at
boot time. The board-id value `0x1010` (PVT hardware revision) is read from an
ADC voltage divider.

Without `blackshark,board-id = <0x1010 0x00>` in the DTS root, ABL fails with
"Couldn't find the suitable DTB" and crashes before producing any log output.

The DTS must contain **both** board-id properties:

```dts
qcom,board-id = <0x0b 0x00>;
blackshark,board-id = <0x1010 0x00>;
```

### vbmeta is extremely sensitive

Flashing a malformed vbmeta image breaks the entire boot chain. Always
generate vbmeta with `avbtool make_vbmeta_image --flags 2`. Recovery from a
bad vbmeta requires flashing the stock vbmeta from matching firmware via EDL.

The device also has `vbmeta_system_a/b` partitions in addition to
`vbmeta_a/b`. Both should be flashed with the disabled image.

### fastboot boot does NOT work

RAM booting via `fastboot boot <image>` returns "Load Error" on this device.
Always use `fastboot flash boot_b <image>` instead.

### Panel driver must be built-in (=y), not module (=m)

The DRM MSM driver requires the panel to probe before DSI initialization
completes. Since modules are not loaded during initramfs, any panel driver
referenced in the DTS must be compiled as a built-in (`=y`) in the kernel
config, not as a module (`=m`).

### USB device ID disambiguation

When the device is connected via USB, `lsusb` descriptions can be misleading:

| USB Product ID | Actual State |
|----------------|--------------|
| `18d1:d001`    | Initramfs / debug shell (NOT fastboot) |
| `18d1:d00d`    | Actual fastboot mode |

Always check the USB product ID, not the vendor description string.

### DTS and kernel config checksums both live in the kernel APKBUILD

Both the Klein DTS and the kernel defconfig are listed as source files in the
shared kernel APKBUILD. When modifying **either** file, recompute `sha512sum`
and update the corresponding line in the APKBUILD. A checksum mismatch causes
a build failure.

### pmbootstrap build --force does NOT regenerate boot.img

`pmbootstrap build --force` only rebuilds the kernel APK package. To get an
updated boot.img onto the device:

```bash
pmbootstrap flasher flash_kernel
```

This regenerates boot.img from the latest APK and flashes it in one step.
Alternatively, run `pmbootstrap install` followed by
`pmbootstrap flasher flash_kernel`.

### Display resolution is 1080x2400

The Black Shark 3 (non-Pro, KLE-H0) panel is natively 1080x2400. Stock DTBO
entries use 1440x3120 because those targeted the Pixelworks Iris display
processor (which upscales). In the mainline port, the Iris chip is bypassed
(GPIO 71 high) and the panel operates at its native resolution.

### BCB (Boot Control Block) in misc partition

The `misc` partition stores the Boot Control Block, which can force the device
into recovery mode on every boot. If the device boots to recovery instead of
the normal boot image, clear the BCB:

```bash
# From fastboot or ADB shell:
dd if=/dev/zero of=/dev/block/by-name/misc bs=2048 count=1
```

### Kernel tarball checksums can change

GitLab may regenerate kernel source tarballs with different compression over
time. If the build fails with a checksum mismatch on the kernel tarball,
compute the actual sha512sum of the cached tarball and update the APKBUILD.

### Kernel patches: always diff against actual source

When modifying kernel patches, generate them with `diff -u` against the actual
kernel source tree (inside the pmbootstrap chroot at
`chroot_native/home/pmos/build/src/`). Hand-editing hunk headers causes
"malformed patch" errors. Hunk line counts in `@@` headers must be exact.

## SSH Access

The postmarketOS image provides SSH access over USB networking.

### Host-side USB network setup

After the device boots, a USB NCM network interface appears on the host.
Identify the interface name with `ip link` (it varies by system), then assign
an address:

```bash
sudo ip addr add 172.16.42.2/24 dev <interface>
```

Replace `<interface>` with the actual interface name (e.g., `enp13s0f3u2u4`,
`usb0`, etc.).

### Enable internet forwarding (optional)

To give the device internet access through the host:

```bash
sudo sysctl -w net.ipv4.ip_forward=1
sudo iptables -t nat -A POSTROUTING -s 172.16.42.0/24 -o <wan-interface> -j MASQUERADE
```

Replace `<wan-interface>` with the host's internet-facing interface (e.g.,
`enp5s0`, `wlan0`).

### Connect via SSH

The default postmarketOS user account is `user` with password `147147`:

```bash
ssh user@172.16.42.1
```

Or non-interactively:

```bash
sshpass -p '147147' ssh -o StrictHostKeyChecking=no user@172.16.42.1
```

### Run commands as root

The device package installs a passwordless `doas` rule. No password is needed
for privilege escalation:

```bash
ssh user@172.16.42.1 "doas dmesg | tail -50"
```

Note: Alpine's `doas` does not support the `-S` flag (stdin password). The
nopass rule handles this. If the rootfs is reflashed, the rule must be
re-added manually:

```bash
doas sh -c 'echo "permit nopass user" >> /etc/doas.d/10-postmarketos.conf'
```

## Debugging

### Reading kernel logs

`dmesg` is readable as the unprivileged user (no `doas` needed):

```bash
ssh user@172.16.42.1 "dmesg | grep -i error"
```

### Initramfs debug shell

If the device gets stuck in the initramfs, it exposes a telnet server on port
23 at `172.16.42.1`. Standard `nc`-based connections are unreliable due to
telnet negotiation bytes corrupting commands. Use a Python socket instead:

```python
python3 -c "
import socket, time
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
s.connect(('172.16.42.1', 23))
time.sleep(0.5)
try: s.recv(4096)  # drain telnet negotiation
except: pass
time.sleep(0.3)
s.sendall(b'touch /tmp/continue_boot\n')
time.sleep(0.5)
s.close()
"
```

To reboot into fastboot from the debug shell, replace the `sendall` line with:

```python
s.sendall(b'reboot bootloader\n')
```

### Identifying device state from USB

| USB Product ID | Device State |
|----------------|-------------|
| `18d1:d00d`    | Fastboot mode |
| `18d1:d001`    | Initramfs debug shell (telnet on port 23) |
| No USB device  | Device is off, in EDL, or has crashed |

### EDL emergency recovery

If the device is completely bricked (no fastboot, no USB), enter EDL mode from
fastboot:

```bash
fastboot oem edl
```

EDL recovery requires Qualcomm QFIL and the appropriate firehose programmer
for the SM8250 platform.

### /dev/mem reads return zero for protected registers

Many TLMM GPIO registers and MMIO regions return `0x00000000` via `/dev/mem`
due to TrustZone protection. This does not mean the actual value is zero. Use
the kernel's debugfs GPIO interface instead:

```bash
doas cat /sys/kernel/debug/gpio
```
