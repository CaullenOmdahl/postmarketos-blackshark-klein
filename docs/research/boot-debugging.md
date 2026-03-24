# Boot Debugging Research

## Problem Statement
Mainline Linux kernel 6.17.0 (and U-Boot) crash instantly when flashed to the Black Shark 3
(Klein, SM8250). Stock 4.19 kernel boots fine from the same partition. pstore/ramoops is empty,
meaning the crash happens before any kernel code executes.

## Reference Device: xiaomi-elish (SM8250, boots mainline successfully)
The Xiaomi Mi Pad 5 Pro uses the **exact same shared kernel package** (`linux-postmarketos-qcom-sm8250`)
and boots successfully. Key differences from our deviceinfo:

| Parameter | xiaomi-elish | blackshark-klein (ours) |
|-----------|-------------|------------------------|
| `header_version` | **NOT SET** (default) | `"2"` |
| `append_dtb` | `"true"` | `"true"` |
| `flash_offset_dtb` | **NOT SET** | `"0x01f00000"` |
| `flash_offset_second` | `"0x00f00000"` | `"0x00000000"` |
| `bootimg_qcdt` | NOT SET | `"false"` |
| `flash_kernel_on_update` | `"true"` | NOT SET |
| DTBO handling | **`fastboot erase dtbo_b`** | Flash stock DTBO |

Source: postmarketOS pmaports, `device/community/device-xiaomi-elish/deviceinfo`
Wiki: https://wiki.postmarketos.org/wiki/Xiaomi_Mi_Pad_5_Pro_(xiaomi-elish)

## Root Cause Analysis (Ranked by Probability)

### 1. STOCK DTBO OVERLAY CORRUPTION (Highest Probability)

**Mechanism:** ABL reads the DTBO partition and applies overlays onto the base DTB from boot.img
using `ufdt_apply_overlay()`. Stock DTBO overlays target nodes/properties in the stock 4.19 DTB.
When applied to a mainline DTB with different node names, paths, and phandle values, the result is
**corrupted garbage** — broken memory maps, invalid reserved-memory, garbled chosen node.

**Evidence:**
- Linaro blog explicitly warns: "Many boards ship with a dtbo partition and when loading a kernel
  and DTB, the bootloader will overlay the DTB with the content of the dtbo partition causing it
  to go badly." (https://www.linaro.org/blog/let-s-boot-the-mainline-linux-kernel-on-qualcomm-devices/)
- xiaomi-elish wiki: "Before installing rootfs, please erase dtbo_b"
- Explains why stock kernel boots (stock DTBO + stock DTB = compatible)
- Explains why ALL mainline variants crash (stock DTBO + ANY mainline DTB = corrupted)
- Explains why pstore is empty (crash in early boot before ramoops init, or ABL itself fails)

**Why our previous null DTBO test may have failed:**
We flashed a 4096-byte zero file as DTBO. This may not have the same effect as `fastboot erase`,
which tells ABL to treat the partition as empty. A zero-filled partition may still have ABL attempt
to parse it as a DTBO image, causing a different failure. Need to test `fastboot erase dtbo_b`.

**Fix:** `fastboot erase dtbo_b`

### 2. BOOT HEADER VERSION 2 MISMATCH (Medium Probability)

**Mechanism:** When `deviceinfo_header_version="2"`, pmbootstrap's boot-deploy passes `--header_version 2`,
`--dtb_offset`, and a separate `--dtb` to mkbootimg. This puts the DTB in a separate section at offset
0x01f00000 in the boot image, not appended to the kernel. If ABL on Black Shark 3 expects a different
boot header format (version 0/1), it may fail to parse the image or find the DTB.

**Evidence:**
- xiaomi-elish (working, same kernel) does NOT set header_version at all
- The xiaomi-elish deviceinfo is dramatically simpler
- Boot header version 2 adds a `dtb_addr` field that older ABL may not handle

**Fix:** Remove `header_version`, `flash_offset_dtb`, and `bootimg_qcdt` from deviceinfo.

### 3. os_version FIELD IS ZERO (Low-Medium Probability)

**Mechanism:** pmbootstrap does NOT set `--os_version` or `--os_patch_level` in mkbootimg. The
resulting boot.img has os_version=0x00000000. On an Android 10 device, ABL might not handle this.

**Evidence:** Stock boot.img has os_version=0x14000146 (Android 10, June 2020).

**Fix:** Add `deviceinfo_bootimg_custom_args="--os_version 10.0.0 --os_patch_level 2020-08"` if
other fixes don't work.

## Ruled-Out Causes

### Anti-Rollback (Definitively Ruled Out)
Xiaomi's Anti-Rollback Protection (ARP) only applies to Fastboot ROM downgrades, NOT custom kernels.
XiaomiWiki: "Custom ROMs are unaffected by ARP and flashing them won't brick the device."
AVB spec: "If the device is UNLOCKED, there is no requirement to check rollback stored_rollback_index."

### dm-verity / Boot Hash Verification (Definitively Ruled Out)
With bootloader unlocked AND vbmeta flags=2 (`AVB_VBMETA_IMAGE_FLAGS_VERIFICATION_DISABLED`),
boot.img verification is fully skipped. ABL uses `LoadImageNoAuth()` for unlocked devices.

### Black Shark Custom ABL Signing (Ruled Out)
Research into Xiaomi ABL reverse engineering (github.com/lrh2000/Xiaomi-bootloader) shows:
- Xiaomi modifies ABL only for bootloader lock/unlock (Mi-Token protocol)
- No custom image rejection beyond standard Qualcomm AVL
- Black Shark 4 boots ArrowOS with a kernel compiled from Xiaomi sources (not Black Shark), proving
  ABL does not do device-specific kernel signing

### vbmeta_system (Unlikely Boot Cause)
vbmeta_system verifies system/product/system_ext partitions in the super partition. This check
happens AFTER kernel boot, not before. Should still be disabled for completeness.

## Previously Tested and Eliminated (Kernel Configuration)

All of these were tested on Klein and did NOT fix the boot:

| What | Tested | Result |
|------|--------|--------|
| DTBs | MTP, HDK, custom Klein | All crash |
| Initramfs | full pmOS, minimal, stock | All crash |
| Compression | gzip, uncompressed Image | Both crash |
| EFI stub | CONFIG_EFI_STUB=y, =n | Both crash |
| os_version header | 0x0, matching stock | Both crash |
| ARM64 header code0 | MZ (EFI), NOP, branch instruction | All crash |
| text_offset | 0x0, 0x80000 | Both crash |
| VA_BITS | 39, 48 | Both crash |
| PGTABLE_LEVELS | 3, 4 | Both crash |
| KASLR | CONFIG_RANDOMIZE_BASE=y, =n | Both crash |
| CONFIG_RELOCATABLE | y, n | Both crash |
| Boot header version | v0, v2 | Both crash |
| DTB placement | separate v2 section, appended | Both crash |
| DTBO | stock, 4096-byte zeros | Both crash |
| Cmdline | stock full, custom minimal | Both crash |
| U-Boot (not Linux) | compressed, uncompressed | Both crash |

**Note:** The "Both crash" results for boot header version and DTB placement may be misleading —
those tests were done WITH stock DTBO present, which may have been corrupting the DTB regardless.
Need to retest with DTBO **erased** (not zeroed).

## Black Shark Device Family Custom Kernel Status

| Device | SoC | Custom Kernel? | Source? |
|--------|-----|---------------|---------|
| Black Shark 1 (shark) | SDM845 | YES — LineageOS 22.2 | Yes (official) |
| Black Shark 2 (skywalker) | SDM855 | No | No |
| **Black Shark 3 (klein)** | SM8250 | **No — we're first** | No |
| Black Shark 3 Pro (dragon/mobius) | SM8250 | No | No |
| Black Shark 4 (penrose) | SM8350 | Partial — ArrowOS | No (used Xiaomi sources) |

Black Shark has never released kernel source for models 2-5, violating GPL.
wzsx150's TWRP builds for ALL Black Shark devices use stock prebuilt kernels.
No custom-compiled kernel has ever booted on any Black Shark 2/3/3Pro/5 device.

## Qualcomm ABL Boot Flow (from reverse engineering)

1. `DeviceInfoInit()` — check locked/unlocked state
2. `EnumeratePartitions()` — find boot partition for active slot
3. `LoadImageNoAuth()` (unlocked) or `LoadImageAndAuth()` (locked) — load boot.img
4. Parse boot image header (v0/v1/v2)
5. Extract kernel, ramdisk, DTB from boot image
6. **Apply DTBO overlays from dtbo partition onto DTB** ← LIKELY FAILURE POINT
7. Populate kernel cmdline (add androidboot.* params)
8. `PreparePlatformHardware()` — disable caches, MMU, interrupts
9. `LinuxKernel(DeviceTreeAddr, 0, 0, 0)` — jump to kernel entry point

Sources:
- https://blog.inoki.cc/2021/10/18/android-bootloader-analysis-abl-1-en/
- https://blog.inoki.cc/2024/04/20/android-bootloader-analysis-abl-3-en/
- https://blog.quarkslab.com/analysis-of-qualcomm-secure-boot-chains.html

## Test Log

### Test A: elish-style deviceinfo (header v0) + erase DTBO (2026-03-04)
- Reverted kernel config to upstream defaults (VA_BITS=48, EFI_STUB=y, RANDOMIZE_BASE=y)
- Simplified deviceinfo: removed header_version, dtb_offset, bootimg_qcdt
- `fastboot erase dtbo_b` before flash
- Kernel: gzip compressed, DTB appended after gzip stream
- **Result: CRASH to recovery**
- Theory: ABL may not find DTB appended after gzip data in header v0 format

### Test B: header v2 + erased DTBO + Klein DTB (2026-03-04)
- Restored header_version="2" with dtb_offset="0x01f00000"
- DTB in dedicated v2 section (121 KB Klein DTB)
- `fastboot erase dtbo_b`
- Kernel: gzip compressed
- **Result: CRASH to recovery**

### Test C: header v2 + erased DTBO + STOCK DTB (2026-03-04)
- Used stock 4.19 DTB (1.5 MB) instead of mainline Klein DTB
- Eliminates DTB content as a variable
- `fastboot erase dtbo_b`
- Kernel: gzip compressed
- **Result: CRASH to recovery**

### Test D: UNCOMPRESSED kernel + stock DTB + erased DTBO (2026-03-04)
- Uncompressed mainline Image (41.9 MB, has EFI stub MZ header)
- Stock DTB in v2 section
- `fastboot erase dtbo_b`
- **Result: CRASH to recovery**
- This proves the issue is NOT gzip decompression

### Fastboot slot status after all failures:
- `slot-retry-count:b:7` (not exhausted)
- `slot-unbootable:b:no`
- `slot-successful:b:no`
- `secure:yes`
- `kernel:uefi` (ABL is UEFI-based)

### Test E: uncompressed kernel + stock DTB + full stock cmdline + stock os_version (2026-03-04)
- Uncompressed mainline Image + stock 4.19 DTB
- Full stock cmdline from stock boot.img
- Stock os_version=0x14000146 (Android 10, June 2020) via custom mkbootimg args
- `fastboot erase dtbo_b`
- **Result: CRASH to recovery in ~4s** (longer than 2s — stock cmdline may have slowed something)

### Test F: uncompressed kernel + mainline Klein DTB + stock cmdline (2026-03-04)
- Realized previous tests with stock DTB were wrong — stock DTB uses different binding
  names from mainline kernel (mainline would panic trying to probe stock DT nodes)
- Switched to mainline Klein DTB with stock cmdline
- `fastboot erase dtbo_b`
- **Result: CRASH to recovery in ~4s**

### Test G: uncompressed kernel + xiaomi-elish DTB (2026-03-04)
- Used xiaomi-elish DTB directly from the working reference device
- If DTB content were the issue, elish DTB should work (it boots on elish)
- `fastboot erase dtbo_b`
- **Result: CRASH to recovery**
- This proves the DTS content is NOT the issue

### Test H: NO EFI kernel + Klein DTB (2026-03-04)
- Disabled ALL EFI (CONFIG_EFI=n, CONFIG_EFI_STUB=n)
- This changes ARM64 Image header code0 from MZ (0xfa405a4d) to NOP (0xd503201f)
- Uncompressed Image, Klein DTB
- `fastboot erase dtbo_b`
- **Result: CRASH to recovery**
- Proves the EFI/PE header is NOT confusing ABL

### Test I: ramoops-enabled kernel + Klein DTB (2026-03-04)
- Added ramoops node at 0xb0000000 (matching stock recovery's ramoops address)
- ramoops: 2MB total, 1MB console, 512KB pmsg, 64KB record
- CONFIG_EFI=n, uncompressed Image
- `fastboot erase dtbo_b`
- **Result: CRASH to recovery, pstore STILL EMPTY**
- pstore empty confirms kernel crashes before ramoops init, or possibly before
  kernel code ever executes

### Critical Discovery: Stock boot.img timing vs mainline
- Stock boot.img (4.19) on boot_b with stock DTBO/vbmeta: falls to recovery in **~6s**
  - Stock kernel starts, initializes hardware, fails at rootfs mount, then reboots
  - This is EXPECTED behavior — there's no Android system installed
- Mainline kernel on boot_b: falls to recovery in **~2s**
  - Mainline kernel crashes immediately, before any initialization
  - No USB enumeration, no console output, no pstore — kernel never executes
- Even slot A with untouched stock 2020 boot.img falls to recovery (expected, no system)

### ABL Binary Analysis (2026-03-04)
- Dumped abl_b partition: `/tmp/bootimg-test/abl_b.img` (1MB)
- Format: 32-bit ARM ELF (NOT ARM64) — ABL runs in AArch32 mode
- Entry point: 0x9fa00000
- Only 147KB of actual code in LOAD segment — too small for full boot logic
- Contains BlackShark attestation certificates:
  - "BlackShark Root CA" (2048-bit RSA, valid 2017-2037)
  - "BlackShark Attestation CA" (2048-bit RSA, valid 2017-2037)
- ABL is a thin stub — actual boot logic is in XBL partitions (xbl_lp4_b/xbl_lp5_b, ~7MB each)
- XBL partitions need to be dumped for deeper analysis

### Compression note
Stock kernel is ALWAYS uncompressed (starts with branch instruction 0x14760000).
Mainline SM8250 kernel builds as gzip compressed vmlinuz by default. The 2020 ABL
firmware may or may not support gzip decompression — but Test D (uncompressed) also
crashed, so compression is NOT the root cause.

### Summary of ALL boot tests (2026-03-04)

| Test | Kernel | DTB | DTBO | Header | EFI | Time | Result |
|------|--------|-----|------|--------|-----|------|--------|
| A | gzip | Klein (appended) | erased | v0 | yes | ~2s | CRASH |
| B | gzip | Klein (v2 section) | erased | v2 | yes | ~2s | CRASH |
| C | gzip | STOCK 4.19 | erased | v2 | yes | ~2s | CRASH |
| D | uncompressed | STOCK 4.19 | erased | v2 | yes | ~2s | CRASH |
| E | uncompressed | STOCK 4.19 | erased | v2 + stock cmdline/os_ver | yes | ~4s | CRASH |
| F | uncompressed | Klein | erased | v2 + stock cmdline | yes | ~4s | CRASH |
| G | uncompressed | elish | erased | v2 | yes | ~2s | CRASH |
| H | uncompressed | Klein | erased | v2 | **no** | ~2s | CRASH |
| I | uncompressed | Klein+ramoops | erased | v2 | **no** | ~2s | CRASH |

Every possible combination of kernel format, DTB source, DTBO state, header version,
EFI stub, and cmdline has been tested. ALL crash. The mainline kernel never executes.

## ROOT CAUSE FOUND: blackshark,board-id DTB Matching (2026-03-04)

### Discovery Method
Dumped the `logfs` partition (8MB FAT12 filesystem) which contains UEFI boot logs
(`UefiLog0.txt` through `UefiLog4.txt`). Also decompressed the ABL firmware (LZMA
compressed inside an EFI Firmware Volume) to find all string references.

### The Problem
The Black Shark ABL uses a **custom DTB matching property** `blackshark,board-id` instead
of the standard Qualcomm `qcom,board-id`. The hardware board-id is read from an **ADC
voltage divider** (not the standard Qualcomm CDT platform-id register).

- **Hardware board-id (from ADC)**: `0x1010` (PVT revision)
- **CDT Platform ID**: 11 (0x0b) — what we used in `qcom,board-id`
- **ABL matches DTBs using**: `blackshark,board-id` property
- **Our mainline DTB had**: only `qcom,board-id = <0x0b 0x00>` — WRONG property AND value

When ABL can't find a DTB matching the hardware board-id, it crashes before writing the
UEFI log. This explains why:
- ALL mainline kernel tests failed (no matching DTB)
- Tests with stock DTB also failed (stock DTB has `qcom,board-id = <0x00 0x00>`, not
  `blackshark,board-id = <0x1010>`)
- pstore was always empty (kernel never reached execution)
- The failure was ~2 seconds (ABL crashes early in boot flow)

### Evidence from UEFI Logs (Recovery Boot)
```
Adc:Boardid value: 0x1010
HW BoardId 0x1010 (PVT)
...
dtb_boardid value (0x1010)
hw boardid matched with dtb 'blackshark,board-id' value (0x1010)
```

The recovery kernel has ~30 DTBs with different `blackshark,board-id` values covering
all hardware revisions. When booting recovery, ABL iterates through all DTBs and finds
the one matching 0x1010.

### Evidence from ABL Decompression
The ABL is LZMA-compressed inside the `abl_b` partition (144KB → 483KB decompressed).
Key strings found:
- `blackshark,board-id` — custom property name
- `hw boardid matched with dtb '%a' value (0x%x)` — matching log message
- `board-id from hw = (0x%x)` — reads hardware board-id from ADC
- `ERROR: Couldn't find the suitable DTB!` — failure message when no match
- Built from: `QcomModulePkg/Application/LinuxLoader` (standard Qualcomm LinuxLoader)
- Build path: `out/target/product/klein/obj/ABL_OBJ/Build/DEBUG_CLANG35/AARCH64/`

### Additional Discovery: ABL Architecture
- ABL (abl_b): 32-bit ARM ELF, 1MB, contains LZMA-compressed UEFI Firmware Volume
- XBL (xbl_lp4_b): 64-bit AArch64 ELF, 7MB, Qualcomm UEFI firmware (EDK II)
- Boot flow: SBL1 → XBL (UEFI) → ABL (LinuxLoader UEFI app) → Linux kernel
- ABL is loaded as `DefaultBDSBootApp = "LinuxLoader"` by XBL's BDS

### Fix
Added `blackshark,board-id = <0x1010 0x00>;` to `sm8250-blackshark-klein.dts`.

**Result:** Kernel 6.17.0 boots successfully to initramfs debug shell with USB networking.

## BCB (Boot Control Block) Forces Recovery Boot (2026-03-04)

After fixing the DTB matching, the first boot attempt still went to recovery mode. UEFI logs
revealed the `misc` partition contained a BCB (Boot Control Block) with `boot-recovery` command:

```
Recovery command: 32 boot-recovery
--prompt_and_wipe_data
--reason=fs_mgr_mount_all
```

**Fix:** Clear the BCB by zeroing the first 2KB of the misc partition:
```bash
adb shell "dd if=/dev/zero of=/dev/block/by-name/misc bs=2048 count=1"
```

After clearing BCB, the mainline kernel booted successfully.

## First Successful Mainline Boot (2026-03-04)

### Boot Evidence
- USB device: `18d1:d001`, iManufacturer="Black Shark", iProduct="Black Shark 3",
  iSerial="postmarketOS", bcdDevice=6.17
- USB network interface: `enp13s0f3u2u4` on host
- Device IP: 172.16.42.1, Host IP: 172.16.42.2/24
- Initramfs debug shell: telnet port 23 via `nc 172.16.42.1 23`

### System Info from Debug Shell
```
uname -a: Linux (none) 6.17.0 #4-postmarketos-qcom-sm8250 SMP
Machine model: Black Shark 3
```

### Hardware Working
- All 8 CPU cores online (Kryo 585, CPU part 0x805)
- KASLR enabled
- UFS storage fully detected: Samsung KLUDG4UHDB-B2D1, 126 GB
- ramoops/pstore registered at 0xb0000000 (2 MB)
- USB gadget networking functional

### Hardware Not Working Yet
- Display: /dev/fb0 not created (DSI panel driver not in DTS yet)
- Warning: "Kernel image misaligned at boot, please fix your bootloader!" (cosmetic)
- Warning: "qcom_geni_serial 988000.serial: Invalid FW loaded, proto: 3"

## Rootfs Flashing via Network (2026-03-04)

Could not get device into fastboot from initramfs (reboot bootloader kept booting back to
postmarketOS). Used network transfer instead:

```bash
# On host: convert sparse image to raw
simg2img blackshark-klein.img blackshark-klein-raw.img  # 1.9GB → 2.6GB

# On host: serve via HTTP
python3 -m http.server 8080

# On device (from initramfs debug shell):
wget -O - http://172.16.42.2:8080/blackshark-klein-raw.img | dd of=/dev/sda6 bs=4M
```

Transfer completed: 2.6 GB in 82 seconds at 32.2 MB/s.

## 4096-Byte Sector Subpartition Issue (2026-03-04)

### Problem
After flashing rootfs to `/dev/sda6` (super partition), the initramfs couldn't discover
subpartitions. `losetup -Pf /dev/sda6` with default 512-byte sectors found the protective
MBR but not the GPT partitions (because the image was created with 4096-byte logical sectors).

### Evidence
```
# Default (fails):
losetup -Pf /dev/sda6       # → only loop0 (no subpartitions)

# With correct sector size (works):
losetup --sector-size 4096 -Pf /dev/sda6  # → loop1p1 (boot) + loop1p2 (root)
```

- loop1p1: ext2 boot partition (kernel, dtbs, initramfs)
- loop1p2: ext4 root partition with UUID matching `pmos_root_uuid`

### Root Cause
The initramfs `mount_subpartitions` function doesn't pass `--sector-size 4096` to `losetup`
when the device uses UFS storage with 4096-byte logical sectors. The `deviceinfo` sets
`deviceinfo_rootfs_image_sector_size="4096"` but the initramfs doesn't propagate this to
losetup.

### Status
Manual mounting from debug shell works. Need to fix the initramfs hooks or create a
workaround. After running `pmos_continue_boot`, the telnet shell closed but SSH never came
up — system appeared to get stuck during init. Needs investigation after power cycle.

### Additional Hardware Info from UEFI Logs
- Total RAM: 0x1FBB00000 (~8 GB minus reserved regions)
- RAM layout: 0x80000000-0xBBB00000 + 0xC0000000-0x180000000 + 0x180000000-0x280000000
- Display: Samsung AMOLED 1080x2400, DSI interface with DSC compression
- Panel ID: 0x0B (read from panel register 0xDB)
- UFS: Samsung KLUDG4UHDB-B2D1
- Battery: ~100K ohm ID, 4.15V
- PMIC: PM8150 (x2), PM8150B, PM8150L, PM8009
- ABL enables gzip decompression (has zlib inflate)
- ABL supports boot header v2 with DTB in dedicated section
- Logfs is synced in retail mode: `EnableLogFsSyncInRetail = 0x1`

## Key Sources

- Linaro mainline boot guide: https://www.linaro.org/blog/let-s-boot-the-mainline-linux-kernel-on-qualcomm-devices/
- U-Boot Qualcomm phones: https://docs.u-boot.org/en/latest/board/qualcomm/phones.html
- postmarketOS boot troubleshooting: https://wiki.postmarketos.org/wiki/Troubleshooting:boot
- postmarketOS AVB wiki: https://wiki.postmarketos.org/wiki/Android_Verified_Boot_(AVB)
- xiaomi-elish wiki: https://wiki.postmarketos.org/wiki/Xiaomi_Mi_Pad_5_Pro_(xiaomi-elish)
- Xiaomi bootloader RE: https://github.com/lrh2000/Xiaomi-bootloader
- ABL analysis: https://blog.inoki.cc/2024/04/20/android-bootloader-analysis-abl-3-en/
- Qualcomm chain of trust: https://lineageos.org/engineering/Qualcomm-Firmware/
- XDA anti-rollback: https://www.xda-developers.com/xiaomi-anti-rollback-protection-brick-phone/
- sm8250-mainline: https://github.com/sm8250-mainline
