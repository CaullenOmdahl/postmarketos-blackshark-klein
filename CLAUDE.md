# postmarketOS Black Shark 3 (Klein) -- AI Development Conventions

## Device
- **Codename:** klein (blackshark-klein), SoC: Qualcomm SM8250 (Snapdragon 865)
- **Modem:** SDX55M (Snapdragon X55) on PCIe2, external die, driver `mhi_pci_generic`
- **Boot:** A/B slots, Android boot header v2, secure boot enabled (cannot disable)

## Project Structure
```
.
├── CLAUDE.md
├── docs/
│   ├── modem/              # Modem enablement docs (SAHARA, EFS, MCFG, PCIe)
│   ├── reference/          # Audio architecture, stock modem lifecycle
│   └── research/           # Boot debugging, GPIO map, OTA API, speaker audio
├── drivers/input/touchscreen/
│   └── synaptics_tcm_oncell.c    # Out-of-tree Synaptics TCM driver (built-in =y)
├── dts/
│   └── sm8250-blackshark-klein.dts   # Mainline device tree
├── kernel/                 # Patches for shared linux-postmarketos-qcom-sm8250
├── pmaports/device/testing/
│   ├── device-blackshark-klein/      # Device package (APKBUILD, deviceinfo, services)
│   └── firmware-blackshark-klein/    # Firmware package (APKBUILD)
└── tools/                  # Diagnostic/debug Python and shell scripts
```

The kernel package is a **shared community package** (not in this repo). These patches and
source files are added to its APKBUILD at `device/community/linux-postmarketos-qcom-sm8250/`
in the pmaports tree.

## Build Commands
```bash
# Rebuild kernel (after modifying DTS, patches, or kernel config)
pmbootstrap build --force linux-postmarketos-qcom-sm8250

# Rebuild device package
pmbootstrap build --force device-blackshark-klein

# Rebuild firmware package
pmbootstrap build --force firmware-blackshark-klein

# Update checksums after changing source files
pmbootstrap checksum device-blackshark-klein

# Rebuild full image (password prompt: 147147)
printf '147147\n147147\n' | pmbootstrap install

# Clean build environment
pmbootstrap zap
```

## Flash Commands
```bash
# Flash rootfs to super partition
pmbootstrap flasher flash_rootfs

# Flash kernel to boot partition
pmbootstrap flasher flash_kernel

# Flash disabled vbmeta (REQUIRED for custom OS)
fastboot flash vbmeta_b <vbmeta-disabled.img>

# Set active slot
fastboot set_active b
```

## Critical Gotchas

### blackshark,board-id is REQUIRED
The ABL bootloader uses `blackshark,board-id` (not `qcom,board-id`) to select the DTB.
Without `blackshark,board-id = <0x1010 0x00>` in the DTS, ABL crashes with no log output.
The DTS must have BOTH `qcom,board-id = <0x0b 0x00>` AND `blackshark,board-id = <0x1010 0x00>`.

### fastboot boot DOES NOT WORK
RAM booting returns "Load Error". Always use `fastboot flash boot_b` instead.

### vbmeta is extremely sensitive
A malformed vbmeta breaks the entire boot chain. Create a proper disabled image:
`avbtool make_vbmeta_image --flags 2 --output vbmeta-disabled.img`

### Panel driver must be =y, not =m
DRM MSM needs the panel to probe before DSI completes. Modules are not loaded in initramfs,
so panel drivers referenced in the DTS must be built-in (`=y`).

### USB device ID disambiguation
- `18d1:d001` = device is in initramfs/debug shell, NOT fastboot
- `18d1:d00d` = device is in actual fastboot mode

### pmbootstrap build --force does NOT regenerate boot.img
It only rebuilds the kernel APK. To flash an updated kernel:
`pmbootstrap flasher flash_kernel` (regenerates boot.img from latest APK and flashes).

### Both DTS and kernel config checksums in APKBUILD
When modifying the DTS or kernel config, recompute `sha512sum` and update the shared
kernel APKBUILD. Both are listed in `source=`.

### EFS SAHARA requires RESET after dump
The modem runs periodic EFS sync via SAHARA (mode=2). After reading all memory regions,
the host MUST send SAHARA_RESET (cmd 7). Without it, the modem crashes via PS_HOLD
warm reset ~26s after the dump completes.

### NEVER gpioget GPIO 56 (AP2MDM_STATUS)
`gpioget` reconfigures the pin from output to input, dropping it LOW. The modem interprets
this as "AP gone" and enters permanent shutdown. Recovery requires a full device reboot.
Only use `gpioset` to control GPIO 56.

### MP3 firmware has no PDC LOAD -- must use MR0
MP3 firmware (MPSS.HI.1.0.c8) returns error 23 on every PDC LOAD attempt. Always use
MR0 firmware (MPSS.HI.2.0.c7-00168). Verify with:
`qmicli -d qrtr://3 --dms-get-revision` -- should show `c7-00168`.

### Generating kernel patches
Always `diff -u` against the actual kernel source tree. Hand-editing hunk headers causes
"malformed patch" errors. Hunk line counts must be exact.

## SSH to Device
```bash
# Set up USB network (host side -- interface name varies, check `ip link`)
sudo ip addr add 172.16.42.2/24 dev <usb-interface>

# SSH (postmarketOS default credentials: user/147147)
ssh user@172.16.42.1

# Root access (doas nopass rule enabled)
ssh user@172.16.42.1 "doas <command>"

# Internet forwarding
sudo sysctl -w net.ipv4.ip_forward=1
sudo iptables -t nat -A POSTROUTING -s 172.16.42.0/24 -o <wan-interface> -j MASQUERADE
```

## Current Hardware Status
- **Working:** Display (1080x2400 DSI1), touchscreen (Synaptics S3908), WiFi (QCA6390),
  Bluetooth (QCA6390), GPU (Adreno 650), USB networking, volume keys
- **Partially working:** Modem (SDX55M boots, SIM detected, stuck in offline mode -- QMI 52)
- **Not working:** Speaker audio (MAX98937 register mismatch), sensors (SLPI disabled),
  camera, gaming buttons
