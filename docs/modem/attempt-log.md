# SDX55M Modem Online: Investigation Narrative

108 attempts to bring a Qualcomm SDX55M external modem from "offline" to "online" on
mainline Linux. Documented for anyone working with embedded SDX55M modems on SM8250
platforms (or similar PCIe-attached Qualcomm modems) running postmarketOS or other
mainline distributions.

**Device**: Black Shark 3 (codename: klein), Qualcomm SM8250 (Snapdragon 865)
**Modem**: SDX55M (Snapdragon X55), external die on PCIe2, PCI ID `17cb:0306`
**Kernel**: 6.17.0 postmarketos-qcom-sm8250
**Driver**: `mhi_pci_generic` + custom `mhi_sahara_sdx55m.c` (kernel-level SAHARA)
**Symptom**: QMI DMS returns DeviceNotReady (error 52), `bands: 'none'`, modem stuck in
offline mode despite 40+ QRTR services and full NAS band preferences.

---

## Background: Stock vs Mainline

Stock Android manages this modem through the ESOC (Embedded System on Chip) kernel
framework -- a Qualcomm-proprietary driver that handles power management, GPIO signaling,
crash recovery, and firmware download coordination via a userspace helper (`mdm_helper` +
`ks`). ESOC has direct SPMI access to the modem's PMXPrairie PMIC for warm resets.

None of this exists in mainline Linux. Our approach uses the upstream `mhi_pci_generic`
driver for PCIe enumeration and a custom kernel module (`mhi_sahara_sdx55m.c`) for
SAHARA firmware download. This works for getting the modem to boot, but lacks the
lifecycle management that stock provides.

The SDX55M has no independent flash storage. Linux must provide ALL firmware (15 images)
and EFS partition data (3 x 8 MB) via the SAHARA protocol over MHI channels at every boot.

---

## Phase 1: Initial Boot and QRTR Discovery

**Attempts 1-29 | Duration: ~2 weeks**

### What was tried

The first challenge was simply getting the modem to boot to AMSS (mission mode). This
required:

1. **PCIe2 enablement**: Adding `status = "okay"` to the PCIe2 controller and PHY nodes
   in the device tree, with correct voltage regulators (`vreg_l5a_0p88` for PHY,
   `vreg_l9a_1p2` for PLL).

2. **SMMU configuration**: The modem's PCIe endpoint requires IOMMU in translated mode.
   Identity mode and disabled mode both fail with DMA address errors
   (`0xef120700`/`0xef120200`). A custom patch (`arm-smmu-sdx55-identity.patch`) provides
   `IOMMU_RESV_DIRECT` mappings for the modem's fixed address range
   (`0xaf000000-0xafffffff`).

3. **BHI firmware loading**: The SDX55M PBL (Primary Bootloader) expects `sbl1.mbn` via
   BHI (Boot Host Interface) register-based download. This transitions the modem from
   PBL (EE=0) to SBL (EE=1).

4. **SAHARA firmware transfer**: SBL opens SAHARA channels (MHI ch 2/3) and requests 15
   firmware images in sequence. The kernel SAHARA driver receives HELLO, responds with
   HELLO_RESPONSE, and serves each requested image by ID. The complete load order:
   `multi_image(37) -> mdmddr(34) -> apdp(40) -> multi_image_qti(36) -> devcfg(41) ->
   tz(25) -> hyp(33) -> sec.elf(42) -> aop(23) -> efs1(16) -> efs2(17) -> efs3(20) ->
   acdb(29) -> qdsp6sw(8) -> apps(6)`.

5. **Image ID table correction**: The initial driver used QAIC-reference image IDs that
   conflicted with the stock `libmdmimgload.so` mapping. ID 6 served `sbl1.mbn` instead
   of `apps.mbn`; ID 17 served `hyp.mbn` instead of EFS partition 2. These were
   corrected to match stock exactly.

6. **MSI workaround**: MSI delivery is broken on this embedded SDX55M -- vectors 1-6
   never fire. A 5ms event ring polling timer (`mhi-event-ring-polling.patch`) works
   around this. The root cause (likely related to stock using a platform-level MSI
   controller with direct GIC wiring, vs mainline's DesignWare PCIe internal MSI) remains
   unfixed.

7. **EE transition detection**: After SAHARA completes, the modem transitions SBL -> AMSS,
   resetting MHI in the process (ECONNRESET -107 on SAHARA/BL channels). The
   `BHI_EXECENV` register returns garbage (`0xFFFFFFFB`) instead of `MHI_EE_AMSS (2)`.
   Fix: force EE transition when `MHISTATUS = M0 + READY` and EE is still SBL after
   timeout, plus MMIO re-initialization (RESET -> READY -> MMIO write -> M0 cycle to
   re-write CCABAP/ECABAP/CRCBAP context registers).

### Stability chain (attempts 19-29)

The modem kept crashing at various timeouts, and the fix required addressing three
independent issues in sequence:

- **22.5s crash**: Runtime PM cancelled the poll worker before checking suspend result.
  Fix: `.no_m3 = true` in the MHI device config to disable M3 suspend.
- **64s crash**: Without MHI EFS channels (10/11), the modem's EFS sync timer fires with
  no host to talk to. Fix: add EFS channels and serve EFS partition data via SAHARA.
- **181s crash**: With EFS channels open, the modem initiates periodic SAHARA mode=2
  (Memory Debug) sessions for EFS dump. Without completing the MEMORY_READ protocol and
  sending SAHARA_RESET, the modem times out and crashes. Fix: implement full
  MEMORY_READ + RESET protocol in the SAHARA driver.

### Key insight

The modem is stable indefinitely once all three conditions are met: no runtime PM suspend
(`.no_m3 = true`), EFS channels present, and SAHARA EFS dump protocol fully implemented
(MEMORY_READ for each dump region + RESET after completion). The modem runs periodic EFS
sync cycles every ~2.5 minutes; each must complete within ~26 seconds or the modem
warm-resets via PS_HOLD.

### What changed

Modem boots to AMSS in ~14 seconds, QRTR populates with 40+ QMI services, WWAN ports
appear (`wwan0qmi0`, `wwan0mbim0`, `wwan0qcdm0`). ModemManager detects the modem as
"QUALCOMM INCORPORATED". But DMS reports `mode: offline`, `bands: 'none'`,
`DeviceNotReady (QMI 52)` on any attempt to go online.

---

## Phase 2: PDC LOAD/SELECT Discovery

**Attempts 1-10, 60, 96 | Duration: ~3 days**

### What was tried

With the modem stable but offline, focus shifted to MCFG carrier configuration via the
QMI PDC (Persistent Device Config) service. The modem_a partition (FAT16) contains 241
MCFG carrier configs -- hardware configs that describe the platform
(`SDX55/FUSION/LA/DSDS`) and software configs that describe carrier network rules
(`ROW/Commercial` for unlocked global devices).

PDC operations attempted:
- **LOAD**: Upload MBN config file to modem in chunks via QMI PDC
- **SET_SELECTED**: Mark a config as the one to use
- **ACTIVATE**: Apply the config (HW = modem restart, SW = hot-swap)

Early attempts used `qmicli --pdc-load-config`, which consistently segfaulted on musl
libc (double-free in malloc, not fixable). A custom C tool (`pdc-load-mcfg.c`) was
written to handle chunked upload, SET_SELECTED, and ACTIVATE via raw QRTR sockets.

A subtle bug in the tool was discovered: `atoi("software")` returns 0, causing SW configs
to be loaded as HW type. This was fixed with explicit type arguments.

### Key insight

PDC LOAD + SET_SELECTED alone has zero effect. The modem ignores unactivated configs
entirely. SET_SELECTED without ACTIVATE is a no-op. The distinction between HW and SW
configs is critical:
- **SW ACTIVATE**: Hot-swap, no restart, takes effect immediately. Populates NAS band
  preferences but NOT DMS band capabilities.
- **HW ACTIVATE**: Triggers a full modem SoC restart (PBL -> SBL -> DDR -> SAHARA ->
  AMSS). This is the only way to populate DMS band capabilities, which gate the modem's
  ability to go online.

### What changed

SW MCFG (ROW_Commercial) could be loaded and activated successfully on every boot. NAS
showed full band preferences (LTE 1-43+, 5G NR, GSM/WCDMA). But DMS remained at
`bands: 'none'` -- SW config alone is insufficient. HW ACTIVATE is mandatory.

---

## Phase 3: HW ACTIVATE and the PCIe Crash

**Attempts 2, 8, 39, 61-75, 80-82, 97, 104-105, 108 | Duration: ~1 week**

### What was tried

HW ACTIVATE was triggered via the PDC tool. The modem accepted it (result=0, error=0)
and then... nothing happened for about 50 seconds. Early tests gave up after 10-15 seconds
and concluded HW ACTIVATE was a no-op (attempt 97). This was wrong.

Attempt 104 revealed the truth: HW ACTIVATE has a ~50 second delay before taking effect.
After that delay, the modem initiates a full SoC restart:

1. Modem SBL sends SAHARA HELLO on the existing MHI channels
2. SAHARA firmware re-download completes successfully (all firmware images loaded)
3. SBL then sends a NEW SAHARA HELLO requesting EFS data (a second SAHARA session)
4. **Within ~200ms of the EFS HELLO: ESHUTDOWN (-107), PCIe link drops**
5. The MHI controller loses connection, AER device recovery fails
6. Modem is dead. Requires full device reboot.

### The crash loop pattern

With the PCIe link-down recovery patch (retry loop), the picture became clearer
(attempts 105-108):

| Cycle | Recovery | Images Loaded | Failure Point |
|-------|----------|---------------|---------------|
| 1 | SUCCESS (attempt 2/24) | 2 firmware | mode=2 crash dump (modem crashed) |
| 2 | SUCCESS (attempt 1/24) | 9 firmware | PCIe drops at EFS1 HELLO (~200ms) |
| 3 | ALL RETRIES FAIL | -- | Modem PHY permanently offline |

The modem enters a crash loop: firmware -> EFS -> crash -> restart. After 3 cycles, the
PCIe PHY dies permanently. The recovery patch successfully restores the link after the
first two drops (Gen.3 x2 renegotiated), but the third drop is fatal.

### Attempt 39: RPMB damage

One early HW ACTIVATE attempt (39) damaged the modem's RPMB (Replay Protected Memory
Block). After this, DMS band capabilities showed `'none'` permanently, across all firmware
versions and EFS combinations. PDC DEACTIVATE returned error 3. This damage appeared
permanent -- but stock Android (attempt 49) brought the modem fully online on MobiFone
LTE, proving either the damage is not truly permanent or stock has a bypass mechanism.

### Key insight

The fundamental problem is that HW MCFG activation triggers a modem restart, and the
modem's PCIe PHY resets during the SBL firmware-to-EFS transition. On cold boot, PBL
establishes a fresh PCIe link. During a warm restart, the inherited link breaks at the
AOP initialization phase. The 8 MB EFS transfer consistently kills the post-recovery
PCIe link -- cold boot handles 8 MB EFS fine (266ms), but the degraded post-recovery
link cannot.

### What changed

Confirmed that HW ACTIVATE IS the correct mechanism (not a no-op), but it requires
surviving a modem restart that kills the PCIe link. The recovery patch was extended from
6 retries to 24 active + 36 passive (300s total), but the pattern remained: 2/3 drops
recovered, 3rd is permanent.

---

## Phase 4: EFS Corruption Discovery

**Attempts 6, 16-17, 30-32, 41-46, 49, 52-53, 57, 92 | Duration: ~4 days**

### What was tried

Modem crashes were occurring at ~411 seconds after cold boot -- well after the initial
stability chain was solved. Investigation revealed a critical bug: `efs_writeback = true`
was set in `mhi_sahara_sdx55m.c`.

The EFS writeback path opens the EFS files with `O_WRONLY` (no truncate) and writes the
SAHARA mode=2 dump data (about 2 MB) at offset 0 of the 8 MB file. This overwrites the
first 2 MB of factory RF calibration and NV data with SAHARA protocol dump data, corrupting
the EFS.

Corrupted EFS causes the modem firmware to crash with `rf_wcdma_nv.c` NULL pointer
dereference -- the RF calibration NV database is destroyed. QRTR services die, and the
modem enters a crash loop identical to the HW ACTIVATE pattern.

### Stock-working EFS

Attempt 49 was pivotal: booting stock Android brought the modem fully online on MobiFone
LTE (Vietnam). EFS partitions were captured at this point as
`firmware/efs-backup/stock-working/efs{1,2,3}_stock_working.img`. These became the known-
good reference.

However, restoring these EFS files to the device (attempt 102) did NOT fix the offline
state. This proved that band capabilities are stored somewhere other than the SAHARA-served
EFS -- likely in RPMB or modem-internal NV that the ESOC framework properly initializes
but our driver does not.

### Key insight

EFS writeback was silently corrupting modem state every boot. The 512-byte dummy EFS files
in the repo were also problematic -- the modem crashes at ~164s if EFS files are not real
8 MB images (SBL EFS loader fails). The fix has two parts: disable EFS writeback
(`efs_writeback = false`, default since pkgrel=18), and deploy real 8 MB EFS files from
stock-working backups.

The SAHARA mode=2 dump protocol must still complete (MEMORY_READ + RESET) or the modem
crashes at ~26s after the dump, but the data must NOT be written back to the EFS files.

### What changed

EFS writeback permanently disabled. Real 8 MB EFS files deployed from stock-working
backups. Module parameter `efs_writeback` exposed for runtime override. A subtle initramfs
timing issue was also found: `modprobe.d/efs-writeback.conf` says `efs_writeback=N` but
the module loads from initramfs before modprobe.d is processed, so the default in source
code must be `false`.

---

## Phase 5: Firmware Version Confusion

**Attempts 38, 44, 59, 68, 93, 107 | Duration: ~2 days**

### What was tried

PDC LOAD was returning error 23 (`QMI_ERR_INTERNAL`) on every attempt -- both HW and SW
configs, any config type. This persisted across reboots and config file variations.

Investigation revealed that `/lib/firmware/qcom/sdx55m/` contained **MP3 firmware**
(MPSS.HI.1.0.c8-00633, from the 2020 base ROM) instead of **MR0 firmware**
(MPSS.HI.2.0.c7-00168, from the 2021 OTA update). The firmware had been inadvertently
swapped during an earlier debugging session.

MP3 firmware does not support PDC LOAD at all -- the QMI PDC service implementation simply
returns INTERNAL error for any LOAD request. This is a firmware limitation, not a protocol
or tooling issue.

### Key insight

Always verify firmware version before debugging PDC issues:

```
qmicli -d qrtr://3 --dms-get-revision
```

Expected for MR0: `MPSS.HI.2.0.c7-00168-SDX55_RMTEFS_PACK-1`

MP3 (`c8-00633`) has no PDC LOAD support. MR0 (`c7-00168`) supports it fully. Firmware
backups were organized into `/lib/firmware/qcom/sdx55m/backup-mp3/` and
`/lib/firmware/qcom/sdx55m/backup-mr0/` to prevent future confusion.

### What changed

MR0 firmware restored. PDC LOAD immediately started working. Both HW
(`mcfg_hw.mbn`, 105,356 bytes) and SW (`mcfg_sw.mbn`, 116,484 bytes) configs uploaded
successfully.

---

## Phase 6: PCIe Link Recovery

**Attempts 13-18, 37, 54, 56, 65, 82, 105-106, 108 | Duration: ~1 week**

### What was tried

Multiple approaches to recover the PCIe link after modem restart:

1. **PCI unbind/rebind**: Always fails with -28 (ENOSPC). The `qcom-pcie` driver cannot
   re-probe after unbind.

2. **PCI FLR (Function Level Reset)**: Kills the PCIe link entirely.

3. **SOC_RESET_REQ (BAR0+0xB0)**: Reboots the ENTIRE system (AP + modem), not just the
   modem. This is a system-wide reset register.

4. **PERST# toggle (GPIO 85)**: Gives true PBL but skips DDR init, crashes at QTI_MISC.

5. **PCIe link-down recovery patch**: Modified `qcom_pcie_reset_root_port()` with a retry
   loop -- 24 retries at 5 second intervals (active phase), then 36 retries at 5 second
   intervals (passive phase), totaling 300 seconds of recovery attempts.

The recovery patch was the only approach that showed any success. On the first PCIe link
drop after HW ACTIVATE, recovery succeeds within 2 attempts (~5-10 seconds). On the
second drop (after the modem crashes during firmware reload), recovery again succeeds
within 1-2 attempts. On the third drop (at the EFS phase), all retries fail permanently.

### Key insight

The PCIe recovery works when the modem's PHY is still alive but the link has dropped.
After 2-3 crash cycles, the modem SBL/PBL gives up and powers down the PHY permanently.
At that point, no amount of root port reset or link retraining can restore connectivity.

The alternating failure pattern observed during SPMI warm reset testing (attempt 106)
is revealing:

| Cycle | DDR Init? | Images Loaded | Outcome |
|-------|-----------|---------------|---------|
| Odd | No (skipped) | 2 | mode=2 crash (stale DRAM) |
| Even | Yes | 9 + partial EFS | PCIe dies at EFS transfer |

The modem alternates between DDR-init and DDR-skip on warm restart. Without fresh DDR
init, it crashes after 2 images. With DDR init, it gets through 9 firmware images but
the 8 MB EFS1 transfer kills the degraded PCIe link.

### What changed

The PCIe recovery patch is deployed and works for 2 out of 3 link drops. But the
fundamental limitation remains: the modem's PCIe PHY dies permanently after 3 crash
cycles, making restart-based approaches ultimately fail.

---

## Phase 7: SPMI Warm Reset

**Attempt 106 | Duration: 1 day**

### What was tried

Stock Android uses the ESOC framework to perform SPMI warm resets of the modem's
PMXPrairie PMIC. This was reverse-engineered from the ESOC driver and attempted from
Linux via debugfs:

The PMXPrairie PMIC is accessible on SPMI bus USID 8, with regmap debugfs at
`/sys/kernel/debug/regmap/0-08`. PON (Power-On) registers at offset `0x800+`:

```
0x863 = 0x00   # Disable reset
0x862 = 0x01   # Set warm reset type
0x863 = 0x80   # Enable reset
0x864 = 0xA5   # Trigger GO
```

A custom kernel patch (`regmap-allow-write-debugfs.patch`) was required to enable writes
via debugfs.

### Results

**The SPMI warm reset worked.** The modem's SBL log confirmed "PM: WARM reset by PS_HOLD".
PBL ran from scratch, and the PCIe link-down recovery succeeded (Gen.3 x2 restored on
attempt 2/24).

But the subsequent behavior was identical to the HW ACTIVATE restart: 6 crash-recovery
cycles observed, with the same alternating DDR-init/DDR-skip pattern. The modem never
reached AMSS. After the final cycle, the PHY died permanently.

One additional finding: in cycle 4 (DDR init), the modem actually loaded 9 firmware images
plus EFS1 (the full 8 MB transfer completed), but the PCIe link dropped 3ms after the
transfer finished. This is the closest any restart attempt came to completing EFS load.

### Key insight

SPMI warm reset is a working modem power-cycle mechanism and is the mainline equivalent of
stock's ESOC reset. But it does not solve the PCIe instability during the SAHARA EFS
phase. The same fundamental issue applies: the inherited/recovered PCIe link cannot
reliably handle the modem's full boot sequence. Stock Android avoids this entirely because
the ESOC framework coordinates the reset with PCIe link teardown and re-establishment at
the hardware level.

### What changed

SPMI warm reset capability confirmed and documented, but not deployed as a solution.
The register sequence is known and can be triggered from userspace, which may be useful
for future approaches that properly coordinate PCIe link state around the reset.

---

## Phase 8: Stock Android Capture and Revised Understanding

**Attempts 49-50, 83-88, 100-103 | Duration: ~3 days**

### What was tried

A comprehensive diagnostic capture was performed on stock Android (using
`tools/stock-android-full-capture.sh` -- 35 sections covering properties, dmesg, logcat,
ESOC state, MHI channels, PCIe, QRTR services, QMI queries, DIAG NV items, EFS dumps,
MCFG configs, GPIO state, and SPMI registers).

### Key discoveries

1. **Stock does ZERO PDC commands at runtime.** No PDC LOAD, no SET_SELECTED, no ACTIVATE.
   The MCFG configuration is already provisioned in EFS from the factory (or from a
   previous boot where ESOC properly handled the activation + restart). Stock simply sends
   `RADIO_POWER OFF -> 4s delay -> RADIO_POWER ON` (QMI DMS Set Operating Mode), which is
   equivalent to `mmcli --enable`.

2. **tqftpserv makes ZERO QRTR TFTP requests.** The SDX55M does not use QRTR TFTP for
   firmware access -- all firmware is served via SAHARA. This eliminates tqftpserv as a
   factor.

3. **pd-mapper is irrelevant for external PCIe modems.** The "no pd maps available"
   message is expected and harmless. pd-mapper is for PAS-based remoteproc subsystems
   (ADSP, CDSP, SLPI), not for PCIe-attached modems.

4. **Stock has 26 MHI channels vs our ~15.** Missing channels include QMI1 (DSDS), DCI
   (DIAG consumer), DUN (AT commands), RMNET_CTL, and various IPA offload channels.

5. **Stock ESOC boot takes ~3 seconds to modem ready.** Our cold boot takes ~14 seconds
   (SAHARA is 4x slower due to polling vs MSI).

6. **NAS has full band capabilities from boot WITHOUT any MCFG loading.** These are
   firmware defaults. DMS is the gatekeeper -- it reports `bands: 'none'` and blocks the
   offline-to-online transition.

7. **GPIO 56 (AP2MDM_STATUS) lifecycle is critical.** Removing the GPIO 56 output-high
   hog (attempt 100) caused the modem to crash at AMSS -- GPIO 1 (ERRFATAL) went HIGH.
   The modem requires AP2MDM_STATUS HIGH before it will complete AMSS boot. However,
   `gpioget` on GPIO 56 is fatal (attempt 103): it reconfigures the pin from output to
   input, dropping it LOW, which the modem interprets as "AP gone" and enters graceful
   shutdown. Only `gpioset` is safe.

8. **Modem shutdown works but restart does not.** `gpioset /dev/gpiochip4 56=0` triggers
   graceful modem shutdown (GPIO 3 goes LOW within 1 second). But re-asserting
   `gpioset 56=1` plus PCIe unbind/rebind does NOT restart the modem. It stays in
   permanent software shutdown. The modem die needs a PMIC-level power cycle, which is
   what stock's ESOC provides.

### Additional attempts

- **Attempt 101 (SSCTL AFTER_POWERUP)**: Sent subsystem control events to SSCTL service
  43 (instance 16) on QRTR node 2 port 63. Modem accepted (result=0) but nothing changed.
  The SSCTL on node 2 is the AP-side kernel sysmon, not the modem's SSCTL. The modem
  (node 3) does not advertise an SSCTL service at all.

- **Attempt 102 (stock-working EFS restore)**: Deployed EFS files captured from stock
  Android when modem was online. Still offline, bands='none'. Proves band capabilities
  are NOT stored in the SAHARA-served EFS -- they are in RPMB or modem-internal NV that
  only gets provisioned during a successful HW MCFG activation + restart.

- **Attempt 103 (pinctrl-only GPIO 56)**: Replaced gpio-hogs with pinctrl directives in
  the DTS. GPIO 56 driven HIGH by pinctrl from PCIe2 probe time. Boot succeeded, and
  GPIO 56 became available for userspace `gpioset` control. This enabled modem shutdown
  capability but not restart.

### DMS/DIAG dead ends

Multiple attempts (5, 11, 47, 54, 56, 78, 90, 94-95) explored alternative paths:

- **DMS Set Operating Mode = online**: Returns error 52 (DeviceNotReady). The
  `offline -> online` transition is invalid without band capabilities.
- **DMS RESET**: Kills QMI without restarting the modem. Recoverable only via device
  reboot.
- **DIAG CONTROL_F mode changes** (modes 0/3/4/5): Accepted but completely no-op.
- **DIAG subsystem dispatch (0x4B)**: Entirely disabled on this firmware -- EFS2, WCDMA,
  NAS subsystems all return BAD_MODE or INVALID.
- **NV 441 (band_pref) write**: Returns status=6 (BAD_SECURITY) even after SPC unlock +
  FTM mode. Only modem firmware can write this during HW MCFG activation.
- **NV 946 (mode_pref) write**: Accepts writes (status=0) but data reads back as all
  zeros and DMS is unchanged.

### Key insight

Stock Android's modem "just works" because the ESOC framework already activated HW MCFG
at some point in the device's history, and the activation state persists in RPMB/modem-
internal NV across reboots as long as EFS is properly maintained by `rmt_storage`. Stock
needs zero PDC commands -- it just sends RADIO_POWER cycling.

Our modem never had a successful HW MCFG activation (every attempt crashes the PCIe
link before EFS can be loaded), so the activation state was never written to RPMB. The
RPMB damage from attempt 39 may have additionally corrupted whatever factory-default
state existed.

### What changed

Understanding shifted from "we need to find the right PDC command sequence" to "we need
to survive a modem restart to complete HW MCFG activation." All alternative paths (DIAG
NV writes, SSCTL events, mode changes, EFS restoration) were confirmed as dead ends.

---

## Current Blocker Summary

**DeviceNotReady (QMI 52) -- modem stuck in offline mode, DMS bands='none'.**

The root cause chain:

1. **DMS is the gatekeeper.** NAS has full band preferences from boot (firmware defaults),
   but DMS reports no band capabilities and refuses the offline-to-online transition.

2. **HW MCFG activation is required** to provision DMS band capabilities. SW MCFG alone
   populates NAS but not DMS.

3. **HW MCFG activation triggers a modem restart** with ~50 second delay. The restart
   includes a full PBL -> SBL -> SAHARA -> AMSS sequence.

4. **The restart crashes the PCIe link** at the SBL firmware-to-EFS transition. The PCIe
   recovery patch recovers 2 out of 3 link drops, but the modem enters a crash loop and
   the PHY dies permanently on the 3rd drop.

5. **SPMI warm reset produces the same crash pattern.** The PCIe instability is
   fundamental to warm-restart scenarios -- the recovered link cannot handle the full
   SAHARA EFS load.

6. **No alternative provisioning path exists.** QMI MFS (service 21) does not support
   PUT/GET on this firmware. DIAG subsystem dispatch is entirely disabled. NV 441 is
   firmware-write-only. EFS restoration from stock-working backups does not restore band
   capabilities.

7. **Factory RPMB state damaged** by early HW ACTIVATE attempt (attempt 39). DEACTIVATE
   returns error 3. However, stock Android can bring the modem online, so the damage is
   either reversible by stock's ESOC framework or bypassed entirely.

---

## Possible Next Steps

### 1. Stock Android warm reboot to pmOS

Boot stock Android on slot A (modem comes online via ESOC). Then `reboot bootloader`,
flash pmOS to slot B, and boot. If the modem retains its online state across the AP
reboot -- specifically, if GPIO 56 stays HIGH and the PCIe link survives the kexec/warm
reboot -- the modem might remain online under pmOS.

**Risk**: GPIO 56 almost certainly drops during AP reset, triggering modem graceful
shutdown. Would need to verify whether the modem can tolerate a brief GPIO 56 LOW
glitch during Linux boot.

### 2. ESOC warm reset with proper PCIe preparation

Before triggering SPMI warm reset, fully tear down the PCIe link (remove PCI device,
power down PHY), reset the modem, then re-probe PCIe from scratch as if it were a cold
boot. This avoids the "recovered link" degradation. The challenge is that `qcom-pcie`
unbind/rebind fails with -28 (ENOSPC), so a kernel patch may be needed to support
proper PCIe re-initialization.

### 3. MHI channel pre-quiescing

Before HW ACTIVATE, quiesce all MHI channels and prepare the MHI controller for a full
reset. When the modem restarts, handle it as a fresh cold boot rather than trying to
recover the existing link. This requires MHI core changes to support controller-level
reset without PCI device removal.

### 4. Direct EFS provisioning

Extract the NV items and EFS files from the MCFG MBN (4 NV items + 38 EFS files per
`mbn-mcfg-tools` parsing), and write them directly to the SAHARA-served EFS before the
next boot. If the modem reads these at SAHARA boot time and applies the MCFG data, it
might provision DMS band capabilities without needing HW ACTIVATE. This is speculative
-- the modem firmware may only read MCFG from RPMB, not from EFS.

### 5. Investigate modem_b partition

The first 100+ attempts used firmware from `modem_b`. Later attempts switched to
`modem_a`. The two partitions may contain different MCFG configs or firmware builds.
This has not been systematically investigated.

### 6. MBIM mode

The modem exposes `wwan0mbim0` in addition to QMI ports. MBIM is a different management
protocol that may have different initialization requirements. ModemManager supports MBIM
natively. This is a long shot but unexplored.

---

## Technical Reference

### Register quick reference

| Register | Offset | Healthy Value | Meaning |
|----------|--------|---------------|---------|
| MHISTATUS | BAR0+0x48 | 0x201 | M0 + READY, no error |
| BHI_EXECENV | BAR0+0x248 | 2 (or 0xFFFFFFFB) | AMSS (garbage on this device) |
| SOC_RESET_REQ | BAR0+0xB0 | -- | Writing here reboots ENTIRE system |

BAR0 address varies between boots. Always read from
`/sys/bus/pci/devices/0002:01:00.0/resource`.

### GPIO quick reference

| GPIO | Signal | Direction | Healthy State |
|------|--------|-----------|---------------|
| 56 | AP2MDM_STATUS | Output | HIGH (AP alive) |
| 57 | AP2MDM_ERRFATAL | Output | LOW (no error) |
| 1 | MDM2AP_ERRFATAL | Input | LOW (no crash) |
| 3 | MDM2AP_STATUS | Input | HIGH (modem in AMSS) |

### Kernel patches required

| Patch | Purpose |
|-------|---------|
| `arm-smmu-sdx55-identity.patch` | IOMMU identity map for modem fixed addresses |
| `mhi-embedded-modem-sbl.patch` | SBL power-up support + context register zeroing |
| `mhi-foxconn-sdx55-add-firmware.patch` | Embedded SDX55M channel/ER config, .no_m3 |
| `mhi-event-ring-polling.patch` | 5ms polling workaround for broken MSI |
| `pcie-qcom-link-down-recovery.patch` | Retry loop for PCIe link recovery |
| `pcie-qcom-allow-unbind.patch` | Allow PCIe controller unbind |
| `regmap-allow-write-debugfs.patch` | SPMI writes via debugfs (for PMIC reset) |

### SAHARA image load order (cold boot, 15 images)

```
multi_image(37) -> mdmddr(34) -> apdp(40) -> multi_image_qti(36) ->
devcfg(41) -> tz(25) -> hyp(33) -> sec.elf(42) -> aop(23) ->
efs1(16) -> efs2(17) -> efs3(20) -> acdb(29) -> qdsp6sw(8) -> apps(6)
```

### SAHARA EFS sync protocol (runtime, every ~2.5 minutes)

```
Modem sends: HELLO (mode=2, Memory Debug)
Host sends:  HELLO_RESPONSE (mode=2)
Modem sends: MEMORY_DEBUG (dump table with region entries)
Host sends:  MEMORY_READ for dump table
Host parses: table entries, sends MEMORY_READ for each region
Host sends:  SAHARA_RESET (cmd 7)
Modem sends: RESET_RESP (cmd 8)
-- cycle complete, modem initiates next in ~2.5 minutes --
```

Failure to complete this protocol within ~26 seconds causes modem warm-reset via PS_HOLD.

---

*Last updated: 2026-03-25. 108 attempts logged across 48 debugging sessions.*
