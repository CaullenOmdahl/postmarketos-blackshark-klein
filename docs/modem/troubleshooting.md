# SDX55M Modem Troubleshooting Guide

**Device**: Black Shark 3 (Klein), SM8250, SDX55M external modem on PCIe2
**Last updated**: 2026-03-07

---

## Quick Status Check

Run from host (all-in-one diagnostic):

```bash
sshpass -p '147147' ssh -o StrictHostKeyChecking=no user@172.16.42.1 '
echo "=== PCIe ==="
lspci -nn 2>/dev/null | grep -i 17cb
echo "=== MHI devices ==="
ls /sys/bus/mhi/devices/ 2>/dev/null
echo "=== QRTR ==="
cat /proc/net/qrtr 2>/dev/null
echo "=== QRTR END ==="
echo "=== GPIO 3 (mdm2ap-status) ==="
doas cat /sys/kernel/debug/gpio 2>/dev/null | grep "gpio3 "
echo "=== WWAN ==="
ls /dev/wwan* 2>/dev/null
echo "=== ModemManager ==="
doas mmcli -L 2>/dev/null
echo "=== Key dmesg ==="
dmesg | grep -iE "mhi mhi0:|sahara.*complete|sahara.*HELLO|mission.mode|ee.*transition" | tail -20
'
```

---

## Failure Scenarios

### 1. Modem Not Enumerating on PCIe

**Symptom**: `lspci` doesn't show `17cb:0306`, no `/sys/bus/mhi/devices/mhi0`

**Diagnostics**:
```bash
# Check PCIe2 controller
dmesg | grep -i pcie2
# Check PHY
dmesg | grep -i 'qmp.*modem\|pcie.*phy'
# Check SMMU
dmesg | grep -i 'smmu.*pcie\|iommu.*1c1'
# Check link training
dmesg | grep -iE 'pcie.*link|pcie.*speed|pcie.*width'
```

**Common causes**:
- PCIe2 or PHY not enabled in DTS (`status = "okay"` missing)
- SMMU misconfiguration — needs translated mode, NOT identity/disabled
- PCIe link training failure — check PERST GPIO 85, CLKREQ GPIO 86
- Modem PBL not running — hardware issue or power rail problem

**Verify DTS has**:
```dts
&pcie2 { status = "okay"; };
&pcie2_phy {
    vdda-phy-supply = <&vreg_l5a_0p88>;
    vdda-pll-supply = <&vreg_l9a_1p2>;
    status = "okay";
};
```

---

### 2. PCIe Enumerates but BHI Fails

**Symptom**: `lspci` shows `17cb:0306` but dmesg has BHI errors

**Diagnostics**:
```bash
# Check MHI probe
dmesg | grep -iE 'mhi.*pci|mhi.*power|mhi.*bhi'
# Check BAR0 (address varies between boots)
cat /sys/bus/pci/devices/0002:01:00.0/resource
# Check SMMU faults
dmesg | grep -i 'smmu.*fault\|iommu.*error'
```

**BHI error codes** (from MHISTATUS register):
| Error | Meaning |
|-------|---------|
| 0xef120700 | DMA address outside inbound window (SMMU disabled) |
| 0xef120200 | Same — SMMU identity mode also fails |
| 0x00000201 | Success (M0 + READY) |

**Common causes**:
- SMMU in wrong mode — must be translated, not identity or disabled
- SMMU identity mapping missing — `arm-smmu-sdx55-identity.patch` provides
  `IOMMU_RESV_DIRECT` for 0xaf000000-0xafffffff (modem fixed addresses)
- sbl1.mbn not found — check `/lib/firmware/qcom/sdx55m/sbl1.mbn` exists
- Warm reboot residue — `mhi-embedded-modem-sbl.patch` zeros context registers

**Key register**: MHISTATUS at BAR0 + 0x48
```bash
# Read MHISTATUS (requires knowing BAR0 address from sysfs)
BAR0=$(awk '/^0x/{print $1; exit}' /sys/bus/pci/devices/0002:01:00.0/resource)
doas devmem $((BAR0 + 0x48)) 32
```
Note: BAR0 address varies between boots. Always read from sysfs.

---

### 3. BHI Succeeds but SAHARA Hangs

**Symptom**: dmesg shows `Device already in SBL` but no SAHARA HELLO received

**Diagnostics**:
```bash
# Check SAHARA driver loaded
lsmod | grep sahara
# Check SAHARA channel probed
dmesg | grep -i sahara
# Check firmware availability
ls -la /lib/firmware/qcom/sdx55m/
# Check firmware retry mechanism
dmesg | grep -i 'firmware.*unavailable\|retry'
```

**Common causes**:
- SAHARA driver not loaded — check `modules-initfs` includes `mhi_sahara_sdx55m`
- Firmware files missing — `firmware-blackshark-klein-modem` package not installed
- Firmware retry exhausted — driver retries 30 times at 1s intervals
- Wrong event ring assignment — SAHARA channels must use event_ring=1 (not 0)
- Image ID table mismatch — driver must use stock `libmdmimgload.so` IDs

**SAHARA image load order** (normal successful boot):
```
multi_image(37) → mdmddr(34) → apdp(40) → multi_image_qti(36) →
devcfg(41) → tz(25) → hyp(33) → sec.elf(42) → aop(23) →
efs1(16) → efs2(17) → efs3(20) → acdb(29) → qdsp6sw(8) → apps(6)
```

**SAHARA message types in dmesg**:
| cmd | Meaning |
|-----|---------|
| 0x1 | HELLO from modem |
| 0x3 | READ_DATA (firmware chunk request) |
| 0x4 | END_OF_IMAGE (status=0 is success) |
| 0x6 | DONE (image set complete) |

---

### 4. SAHARA Completes but QRTR Empty

**Symptom**: dmesg shows `SAHARA firmware download complete`, AMSS channels appear
in `/sys/bus/mhi/devices/`, but `/proc/net/qrtr` is empty

**Status**: RESOLVED (2026-03-07). Fix: forced EE transition + MMIO re-init.

**Diagnostics** (if regression):
```bash
# Verify AMSS channels are bound
ls /sys/bus/mhi/devices/
# Expected: mhi0_DIAG mhi0_IPCR mhi0_QMI mhi0_MBIM mhi0_IP_HW0 mhi0_IP_SW0

# Check GPIO 3 (mdm2ap-status) — HIGH means modem IS in AMSS
doas cat /sys/kernel/debug/gpio | grep "gpio3 "
# Expected: gpio3   : in  high func0 8mA no pull

# Check MHI EE (execution environment)
cat /sys/bus/mhi/devices/mhi0/ee
# Should show AMSS after fix; if empty, EE transition failed

# Check QRTR population
cat /proc/net/qrtr
# Should show 60+ services on modem node (typically node 3)

# Check for EE-related dmesg
dmesg | grep -iE 'ee.*transition|mission.mode|amss|mhi_intvec'

# Check ECONNRESET (modem MHI reset during SBL→AMSS)
dmesg | grep -i 'xfer error.*-107'
```

**Root cause was**: BHI_EXECENV register returns garbage (0xFFFFFFFB) after modem
transitions SBL→AMSS. Additionally, MMIO context registers (CCABAP/ECABAP/CRCBAP)
get zeroed during the transition, so the modem can't find channel context arrays.

**Fix applied** (two parts):
1. **Forced EE transition** in `mhi_poll_event_rings()`: when EE=SBL + MHISTATUS=M0+READY +
   timeout elapsed, force EE to AMSS. Also patched `mhi_pm_mission_mode_transition()` to
   accept cached EE when BHI_EXECENV returns garbage.
2. **MMIO re-initialization**: Full RESET→READY→MMIO→M0 cycle in mission mode transition
   to re-write CCABAP/ECABAP/CRCBAP (registers only writable during RESET/READY, not M0).

**Note**: CCABAP zeroing is intermittent — sometimes survives the transition. The MMIO
re-init patch handles both cases safely.

---

### 5. QRTR Has Nodes but ModemManager Can't Create Modem

**Symptom**: `/proc/net/qrtr` shows 60+ services, `qrtr-lookup` shows NAS/Voice/WDS/UIM,
ModemManager probes wwan0qmi0/wwan0qcdm0/wwan0mbim0 ports, but fails with:
`couldn't create modem for device 'qcom-soc': Failed to find a net port in the QMI modem`

**This is the current state as of 2026-03-07.**

**Diagnostics**:
```bash
# Check QRTR services (should show 60+ on modem node)
cat /proc/net/qrtr
qrtr-lookup 2>/dev/null

# Check for network interfaces from modem
ip link show | grep -iE 'wwan|rmnet|mhi'
ls /dev/wwan*

# Check mhi_net module loaded and bound
lsmod | grep mhi_net
ls /sys/bus/mhi/devices/mhi0_IP_SW0/driver
ls /sys/bus/mhi/devices/mhi0_IP_HW0/driver

# Check IPA driver (hardware data path)
dmesg | grep -i ipa
lsmod | grep ipa

# Check ModemManager
doas journalctl -u ModemManager --no-pager | tail -30
doas mmcli -L

# Check msm-modem-uim-selection (dependency, may time out)
doas systemctl status msm-modem-uim-selection
doas journalctl -u msm-modem-uim-selection --no-pager | tail -10

# Check pd-mapper
doas journalctl -u pd-mapper --no-pager | tail -20
```

**Root cause**: ModemManager's `qcom-soc` plugin finds the modem via QRTR and probes
wwan0qmi0, wwan0qcdm0, wwan0mbim0 ports, but requires a network interface (like rmnet0
or wwan0) for data connectivity. The modem has IP_HW0 (IPA hardware) and IP_SW0 (software
fallback) MHI channels bound, but no net device is created.

**Possible causes**:
- `mhi_net` module loaded but IP_SW0 channel START may have failed during MMIO re-init
- IPA (IP Accelerator) driver may need additional setup for IP_HW0 hardware path
- MMIO re-init (RESET→READY→M0 cycle) may disrupt already-started AMSS channels

**Secondary issue**: `msm-modem-uim-selection.service` times out because modem boots
~14s after service starts. Fix: add delay/retry or order after modem boot completion.

**Fix approaches**:
1. Check if `mhi_net` creates a net device after `ip link` — may need channel re-START
2. Try `qmicli --device=/dev/wwan0qmi0 --wds-start-network` to manually bring up data
3. Check if IPA needs its own configuration (qcom,ipa node in DTS)
4. As fallback, try MBIM mode via `mbimcli` instead of QMI

---

## Register Reference

### MHISTATUS (BAR0 + 0x48)
```
Bit 0:      READY          (1 = MHI ready)
Bit 2:      SYSERR         (1 = system error)
Bits[15:8]: MHISTATE       (hardware state machine)
```

| Value  | State | SYSERR | READY | Meaning |
|--------|-------|--------|-------|---------|
| 0x201  | M0    | no     | yes   | Running, no error |
| 0x101  | READY | no     | yes   | Ready, not yet M0 |
| 0x105  | READY | YES    | yes   | Ready + system error |
| 0x001  | RESET | no     | yes   | Reset state |

### BHI_EXECENV (BAR0 + BHIOFF + 0x28 = BAR0 + 0x248)
| Value | EE | Meaning |
|-------|----|---------|
| 0     | PBL | Primary bootloader |
| 1     | SBL | Secondary bootloader |
| 2     | AMSS | Mission mode (modem running) |
| 3     | RDDM | Ramdump |
| 0xFFFFFFFB | GARBAGE | Broken on this device after AMSS transition |

### MHI PM States (software, from internal.h)
```
MHI_PM_DISABLE = 1 (BIT 0)
MHI_PM_POR     = 2 (BIT 1)
MHI_PM_M0      = 4 (BIT 2)  <-- PM=4 means M0, NOT M2
MHI_PM_M2      = 8 (BIT 3)
MHI_PM_M3      = 16 (BIT 4)
```

### MHI EE Values (from include/linux/mhi.h)
```
MHI_EE_PBL  = 0   Primary Bootloader
MHI_EE_SBL  = 1   Secondary Bootloader
MHI_EE_AMSS = 2   Mission mode
MHI_EE_RDDM = 3   Ramdump
MHI_EE_WFW  = 4   WLAN firmware
MHI_EE_PTHRU = 5  Passthrough
MHI_EE_EDL  = 6   Emergency download
MHI_EE_FP   = 7   Flash programmer (FIREHOSE)
MHI_EE_MAX  = 8   Invalid / out of range
```

---

## MDM GPIO Quick Reference

| GPIO | Signal | Dir | Expected State | How to Check |
|------|--------|-----|----------------|--------------|
| 56 | AP2MDM_STATUS | OUT | HIGH (AP alive) | `doas cat /sys/kernel/debug/gpio \| grep gpio56` |
| 57 | AP2MDM_ERRFATAL | OUT | LOW (no error) | `doas cat /sys/kernel/debug/gpio \| grep gpio57` |
| 1 | MDM2AP_ERRFATAL | IN | LOW (no crash) | `doas cat /sys/kernel/debug/gpio \| grep "gpio1 "` |
| 3 | MDM2AP_STATUS | IN | HIGH = AMSS | `doas cat /sys/kernel/debug/gpio \| grep "gpio3 "` |

GPIO 3 is the most important diagnostic — if HIGH, the modem has reached AMSS
regardless of what BHI_EXECENV says.

---

## Boot Timeline (Normal Successful Boot)

```
T+0.0s   PCIe2 link training
T+1.5s   MHI PCI device found: embedded-sdx55m
T+1.6s   MHI async power up started, event ring polling enabled
T+1.9s   Device already in SBL, queuing transition
T+1.9s   SAHARA channel probed, HELLO received
T+1.9s   BL channel probed, SBL log received
T+2.0s   First firmware image requested (multi_image.mbn)
T+2.0s   Firmware unavailable (initramfs), retry mechanism starts
T+6.0s   Firmware available (rootfs mounted), loading begins
T+6-13s  SAHARA firmware transfer (14 images)
T+13.2s  ECONNRESET (-107) on SAHARA/BL channels (modem resets MHI for AMSS)
T+13.2s+ AMSS MHI channels enumerate (DIAG, IPCR, QMI, MBIM, IP_HW0, IP_SW0)
T+13.1s  EE transition detected (BHI_EXECENV briefly valid, or forced after timeout)
T+13.2s  MMIO re-init: RESET→READY→MMIO write→M0 (re-writes CCABAP/ECABAP/CRCBAP)
T+14s+   QRTR populates (60+ QMI services on modem node 3)
```

---

## Kernel Patches (in shared APKBUILD)

| Patch | Purpose |
|-------|---------|
| `arm-smmu-sdx55-identity.patch` | IOMMU identity map for modem fixed addresses (0xaf000000) |
| `mhi-embedded-modem-sbl.patch` | SBL power-up support + context register zeroing |
| `mhi-foxconn-sdx55-add-firmware.patch` | Embedded SDX55M channel/ER config, async power up, .no_m3 |
| `mhi-event-ring-polling.patch` | MSI workaround: 5ms event ring polling + intvec EE detection |
| `mhi_sahara_sdx55m.c` | Out-of-tree SAHARA firmware download driver |

---

## Build/Flash/Test Cycle

```bash
# After modifying any patch or mhi_sahara_sdx55m.c:
pmbootstrap checksum linux-postmarketos-qcom-sm8250
pmbootstrap build --force linux-postmarketos-qcom-sm8250
pmbootstrap flasher flash_kernel

# After modifying device package (modules-initfs, scripts):
pmbootstrap build --force device-blackshark-klein
printf '147147\n147147\n' | pmbootstrap install
pmbootstrap flasher flash_rootfs
pmbootstrap flasher flash_kernel

# Set up USB networking on host:
sudo ip addr add 172.16.42.2/24 dev enp13s0f3u2u3  # interface name may vary
sudo sysctl -w net.ipv4.ip_forward=1
sudo iptables -t nat -A POSTROUTING -s 172.16.42.0/24 -o wlp4s0 -j MASQUERADE

# SSH in:
ssh-keygen -R 172.16.42.1  # clear old host key after reflash
sshpass -p '147147' ssh -o StrictHostKeyChecking=no user@172.16.42.1
```

---

## Common Gotchas

- **BAR0 address changes between boots** — always read from `/sys/bus/pci/devices/0002:01:00.0/resource`
- **/dev/mem reads return 0 for TZ-protected registers** — use sysfs/debugfs instead
- **mhi0 is modem (PCIe2), mhi1 is WiFi (PCIe0)** — don't confuse them
- **USB interface name varies** — check `ip link | grep enp` after plugging in
- **SSH host key changes after reflash** — `ssh-keygen -R 172.16.42.1` first
- **`pmbootstrap build --force` does NOT regenerate boot.img** — use `pmbootstrap flasher flash_kernel`
- **Kernel tarball checksums drift** — if build fails on checksum, recompute with `sha512sum`
