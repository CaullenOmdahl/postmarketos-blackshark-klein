# postmarketOS Black Shark 3 (Klein)

[postmarketOS](https://postmarketos.org/) port for the **Black Shark 3** (codename: `klein`), a Qualcomm Snapdragon 865 (SM8250) gaming phone with an external SDX55M 5G modem.

This repository contains the device tree, kernel patches, device/firmware packages, diagnostic tools, and extensive hardware research documentation developed during the port.

## Status

| Feature | Status | Notes |
|---------|--------|-------|
| Display | Working | 1080x2400@60Hz, Novatek NT37800, DSI1, Iris bypassed |
| Touchscreen | Working | Synaptics S3908, I2C, out-of-tree driver |
| WiFi | Working | QCA6390 hw2.0, ath11k_pci, PCIe0 |
| Bluetooth | Working | QCA6390, UART6, hci0 |
| GPU | Working | Adreno 650 |
| USB networking | Working | NCM gadget, SSH over USB |
| Volume keys | Working | gpio-keys + PMIC RESIN |
| Modem | Partial | SDX55M boots to AMSS, SIM detected, stuck offline ([details](docs/modem/overview.md)) |
| Battery | In progress | DTS committed, not deployed |
| Sensors | In progress | SLPI config needs path rewrite |
| Audio | Not working | MAX98937 register map mismatch ([details](docs/research/speaker-audio.md)) |
| Camera | Not started | 4 sensors, needs ISP + libcamera |

## Quick Start

```bash
# 1. Copy packages into pmaports tree
cp -r pmaports/device/testing/device-blackshark-klein \
  ~/.local/var/pmbootstrap/cache_git/pmaports/device/testing/
cp -r pmaports/device/testing/firmware-blackshark-klein \
  ~/.local/var/pmbootstrap/cache_git/pmaports/device/testing/

# 2. Build (see docs/firmware-extraction.md for firmware setup)
pmbootstrap checksum device-blackshark-klein
pmbootstrap build --force linux-postmarketos-qcom-sm8250
pmbootstrap build --force device-blackshark-klein
printf '147147\n147147\n' | pmbootstrap install

# 3. Flash (device in fastboot mode, slot B)
pmbootstrap flasher flash_rootfs
pmbootstrap flasher flash_kernel
fastboot flash vbmeta_b vbmeta-disabled.img
fastboot set_active b
fastboot reboot
```

See the [build and flash guide](docs/build-and-flash.md) for prerequisites and detailed instructions.

## Documentation

### Getting Started
- [Hardware Status](docs/hardware-status.md) -- what works, what doesn't, and why
- [Build and Flash Guide](docs/build-and-flash.md) -- step-by-step build, flash, and debug
- [Firmware Extraction](docs/firmware-extraction.md) -- how to obtain proprietary firmware blobs

### Hardware Research
- [Boot Debugging](docs/research/boot-debugging.md) -- ABL board-id discovery and logfs analysis
- [Display Fix](docs/research/display-fix.md) -- Pixelworks Iris bypass and DSC resolution
- [GPIO Map](docs/research/gpio-map.md) -- complete TLMM and DTBO pin mapping
- [Speaker Audio](docs/research/speaker-audio.md) -- MAX98937 amplifier investigation
- [OTA API](docs/research/ota-api.md) -- Black Shark OTA endpoint reverse engineering

### SDX55M Modem Deep-Dive
- [Overview](docs/modem/overview.md) -- architecture, boot flow, current status
- [SAHARA Protocol](docs/modem/sahara-protocol.md) -- firmware download and EFS dump protocol
- [EFS Architecture](docs/modem/efs-architecture.md) -- EFS partitions, corruption, NV items
- [MCFG Provisioning](docs/modem/mcfg-provisioning.md) -- carrier config loading and activation
- [PCIe Link Recovery](docs/modem/pcie-link-recovery.md) -- link-down events and recovery attempts
- [Driver Internals](docs/modem/driver-internals.md) -- MHI stack, kernel patches, channel layout
- [Register Reference](docs/modem/registers-reference.md) -- BAR0 map, SAHARA image IDs, MHI channels
- [Stock Modem Lifecycle](docs/modem/stock-modem-lifecycle.md) -- how stock Android manages the modem
- [Investigation Log](docs/modem/attempt-log.md) -- 108 attempts to bring the modem online

## Repository Structure

```
postmarketos-blackshark-klein/
├── pmaports/device/testing/
│   ├── device-blackshark-klein/     # Device package (APKBUILD, configs, services, C sources)
│   └── firmware-blackshark-klein/   # Firmware package (APKBUILD, no blobs included)
├── dts/
│   └── sm8250-blackshark-klein.dts  # Mainline device tree source
├── kernel/                          # Kernel patches for linux-postmarketos-qcom-sm8250
├── drivers/input/touchscreen/
│   └── synaptics_tcm_oncell.c       # Out-of-tree Synaptics S3908 touchscreen driver
├── tools/                           # Diagnostic tools (DIAG NV, QMI PDC/EFS, capture scripts)
└── docs/                            # Hardware research and modem documentation
```

## Device Specifications

| Spec | Detail |
|------|--------|
| SoC | Qualcomm SM8250 (Snapdragon 865) |
| RAM | 8 GB LPDDR5 |
| Display | 6.67" AMOLED, 1080x2400, 90Hz (running at 60Hz) |
| Modem | Qualcomm SDX55M (Snapdragon X55), external on PCIe |
| WiFi / BT | QCA6390 (WiFi 6 + BT 5.1) |
| Touch | Synaptics S3908 (I2C) |
| Audio | Qualcomm WCD9380 codec + 2x Maxim MAX98937 amplifiers |
| Battery | 4720 mAh (dual-cell) |
| Cameras | 64MP (main) + 13MP (ultra-wide) + 5MP (macro) + 2MP (depth) |
| Biometrics | Under-display optical fingerprint (Goodix) |
| Gaming | Capacitive shoulder triggers, physical Shark Mode switch |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). The highest-impact areas are modem online mode, speaker audio, and camera enablement.

## Acknowledgments

- [postmarketOS](https://postmarketos.org/) community and infrastructure
- Qualcomm SM8250 kernel maintainers
- Frieder Hannenheim and Caleb Connolly (Synaptics TCM touchscreen driver)
- The [xiaomi-elish](https://wiki.postmarketos.org/wiki/Xiaomi_Mi_Pad_5_Pro_(xiaomi-elish)) port (SM8250 reference)
- The QRB5165-RB5 development board DTS (modem PCIe reference)

## License

MIT License -- see [LICENSE](LICENSE).

Kernel patches and drivers are GPL-2.0-only as required by the Linux kernel. Firmware blobs are proprietary and not included in this repository; see the [firmware extraction guide](docs/firmware-extraction.md).

---

*This is an independent community project. It is not affiliated with, endorsed by, or supported by Black Shark, Xiaomi, or Qualcomm.*
