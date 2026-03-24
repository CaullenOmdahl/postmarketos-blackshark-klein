# Kernel Patches

These patches are applied to the shared `linux-postmarketos-qcom-sm8250` kernel package
to enable modem and PCIe functionality on the Black Shark 3 (klein).

**Target kernel:** postmarketOS SM8250 shared kernel (linux-6.17.0)
**Package:** `linux-postmarketos-qcom-sm8250`
**Location in pmaports:** `device/community/linux-postmarketos-qcom-sm8250/`

## Patch Summary

| Patch | Purpose |
|-------|---------|
| `arm-smmu-sdx55-identity.patch` | SMMU identity mapping for SDX55M modem memory region (0xaf000000-0xafffffff), required for modem DMA to work through the IOMMU |
| `mhi-embedded-modem-sbl.patch` | MHI Secondary Boot Loader (SBL) support for embedded modems -- enables the PBL-to-SBL-to-SAHARA firmware boot sequence |
| `mhi-foxconn-sdx55-add-firmware.patch` | MHI PCI device configuration entry for the embedded SDX55M (PCI ID 17cb:0306) -- defines MHI channels, event rings, firmware paths, sets `.no_m3 = true` and enables async power up |
| `mhi-event-ring-polling.patch` | 50ms event ring polling fallback for broken MSI interrupts on the embedded SDX55M -- without this, MHI channel callbacks never fire |
| `mhi-reinit-mmio-on-mission-mode.patch` | Reinitializes MHI doorbell registers at the SBL-to-AMSS (mission mode) transition, required because the modem firmware resets MMIO state during this handoff |
| `pcie-qcom-allow-unbind.patch` | Allows PCIe device driver unbind/rebind via sysfs, used for modem restart testing and recovery |

## How to Apply

1. Copy all `.patch` files to the kernel package directory:
   ```
   device/community/linux-postmarketos-qcom-sm8250/
   ```

2. Add each patch filename to the `source=` array in the kernel APKBUILD.

3. Update checksums:
   ```bash
   pmbootstrap checksum linux-postmarketos-qcom-sm8250
   ```

4. Rebuild the kernel:
   ```bash
   pmbootstrap build --force linux-postmarketos-qcom-sm8250
   ```

## Additional Source Files

The kernel package also builds two out-of-tree C source files that are added to the
APKBUILD `source=` array (not as patches, but as standalone files compiled into the kernel):

- **`mhi_sahara_sdx55m.c`** -- SAHARA protocol driver for SDX55M modem firmware loading
  and EFS dump handling. Located in the device package directory for reference, but must
  be listed in the *kernel* package APKBUILD since it is compiled as a built-in kernel module.

- **`synaptics_tcm_oncell.c`** -- Out-of-tree Synaptics TCM touchscreen driver for the
  S3908 touch IC. Located at `drivers/input/touchscreen/` in this repository.

Both files must have their `sha512sum` checksums in the kernel APKBUILD alongside the patches.
