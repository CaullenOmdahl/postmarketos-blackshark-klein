# PCIe Link Recovery

The SDX55M connects to the application processor via PCIe2. During modem restart events
(triggered by HW MCFG activation or SPMI warm reset), the PCIe link drops and must be
recovered. This document describes the link-down behavior, the recovery patch, and the
fundamental limitations that prevent successful modem restart.

## PCIe2 Configuration

```
Controller: Qualcomm PCIe2 at 0x1c10000
PHY:        0x1c16000
Device:     17cb:0306 (Foxconn SDX55M)
Subsystem:  17cb:010c
Domain:     2
Bus:        0002:01:00.0
Link:       Gen3 x2 (cold boot)
BAR0:       4 KB (address varies between boots)
SMMU:       SID 0x1D00/0x1D01, translated mode
IOMMU:      0xaf000000-0xafffffff reserved (identity mapped)

GPIO Signals:
  85: PERST# (PCIe fundamental reset)
  86: CLKREQ# (clock request)
  87: WAKE# (wake signal)
```

### BAR0 Address

The BAR0 base address is assigned by the PCIe host bridge during enumeration and changes
between boots. Always read the current address from sysfs before accessing registers:

```bash
cat /sys/bus/pci/devices/0002:01:00.0/resource
# First line contains BAR0: start_addr size flags
```

Direct register reads via `/dev/mem` return 0x00000000 for many registers due to TrustZone
protection. This does not mean the register value is zero. Similarly, BAR0 reads may
return 0xFFFFFFFF if the PCIe link is down or the BAR address has changed since the last
read.

## Link-Down Events During Modem Restart

When the modem undergoes a restart (whether from HW MCFG activation or SPMI warm reset),
the PCIe link drops at a consistent point in the boot sequence. The pattern has been
observed across dozens of restart attempts:

### Three-Phase Restart Pattern

```
Phase 1: HW ACTIVATE or SPMI warm reset triggered
  ~50 seconds delay (HW ACTIVATE) or immediate (SPMI)
  Modem begins PBL -> SBL -> SAHARA firmware download
  SAHARA firmware phase completes successfully (9 images)
  Time: 0-60s

Phase 2: Firmware-to-EFS transition
  SBL sends SAHARA HELLO requesting EFS1 (image 16)
  Host receives HELLO, begins 8 MB transfer
  ~200ms later: MHI error -107 (ESHUTDOWN)
  PCIe link drops
  First link-down event
  Time: ~60-65s

Phase 3: Crash loop (3 cycles observed)
  Cycle 1: Recovery succeeds -> 2 images loaded -> crash (mode=2 dump)
  Cycle 2: Recovery succeeds -> 9 images loaded -> EFS1 crash
  Cycle 3: Recovery fails permanently -> PHY offline
  Time: 65-180s
```

### Root Cause

During warm restart, the modem's AOP (Always-On Processor) reinitializes and resets the
PCIe PHY. On cold boot, PBL establishes the PCIe link fresh before any firmware loads.
During restart, the link was inherited from the previous session and breaks when AOP
reconfigures the PHY hardware.

The EFS phase is particularly vulnerable because:
- Each EFS image is 8 MB (compared to <2 MB for most firmware images)
- The 8 MB transfer takes ~266ms on a healthy link but the post-recovery link degrades
- The modem's SBL appears to have a tight timeout for EFS transfers
- Multiple rapid link-down/recovery cycles exhaust the modem's PCIe PHY retry budget

### DDR Initialization Alternation

An additional complication observed during SPMI warm reset testing: the modem does not
fully reinitialize DDR on every restart cycle. Instead, it alternates:

| Restart Cycle | DDR Init | Images Loaded | Outcome |
|---------------|----------|---------------|---------|
| Odd cycles | Skipped | 2 | Crash (stale DRAM state) |
| Even cycles | Full (mdmddr.mbn) | 9 | Reaches EFS, then crash |

Without DDR initialization, the modem cannot run beyond 2 firmware images. With DDR
initialization, it reaches the EFS phase before the PCIe link fails.

## PCIe Link-Down Recovery Patch

The `pcie-qcom-link-down-recovery.patch` modifies the Qualcomm PCIe controller driver
to attempt link recovery after detecting a link-down event.

### Recovery Algorithm

```
On link-down detection:
  1. Signal modem: GPIO 56 LOW (AP not ready)
  2. Active retry phase: 24 attempts x 5 seconds = 120 seconds
     - Reset root port (assert PERST#, wait, deassert)
     - Attempt to retrain link
     - Check for Gen3 x2 link establishment
  3. Passive retry phase: 36 attempts x 5 seconds = 180 seconds
     - Monitor for spontaneous link recovery
     - Reduced intervention (no root port reset)
  4. If all retries fail: mark PHY as permanently offline
  Total maximum recovery time: 300 seconds (5 minutes)
```

### Recovery Success Rate

| Link-Down Event | Recovery Success | Notes |
|-----------------|-----------------|-------|
| First drop (firmware -> EFS) | 2/24 attempts typically | Gen3 x2 restored |
| Second drop (crash dump) | 1/24 attempts typically | Gen3 x2 restored |
| Third drop (EFS after crash) | 0/60 attempts | PHY permanently offline |

The recovery patch successfully restores the link for the first two drops in a modem
restart cycle. The third drop is always fatal — the modem's PCIe PHY enters a permanent
offline state after three crash cycles and does not respond to further reset attempts.

### Pinctrl Bug and Recovery

A bug was discovered where the PCIe2 device tree node set:
```
pinctrl-0 = <&ap2mdm_active>, <&mdm2ap_active>;
```

This overwrote the upstream `pcie2_default_state` (which configures GPIO 85 PERST#,
GPIO 86 CLKREQ#, and GPIO 87 WAKE#). Without proper PERST# control, PCIe link recovery
has significantly reduced chances of success. The fix:
```
pinctrl-0 = <&pcie2_default_state>, <&ap2mdm_active>, <&mdm2ap_active>;
```

## SOC_RESET_REQ Register

The SOC_RESET_REQ register at BAR0 + 0xB0 is a modem reset trigger. However, writing to
this register reboots the **entire system** (AP + modem), not just the modem. It is not
useful for modem-only restart:

```
BAR0 + 0xB0: SOC_RESET_REQ
  Write any value -> full system reboot
  NOT modem-only — resets the application processor as well
```

## PERST# Toggle (GPIO 85)

Toggling GPIO 85 (PERST#) directly gives the modem a true PBL cold start, but with a
critical limitation: DDR initialization is skipped, causing a crash at the QTI_MISC
phase. PERST# alone does not provide a clean restart path.

## GPIO 56 Modem Shutdown

Driving GPIO 56 (AP2MDM_STATUS) LOW signals the modem that the AP is shutting down.
The modem responds with a graceful shutdown (GPIO 3 goes LOW within ~1 second).

However, modem restart from software shutdown is not possible:
- Re-asserting GPIO 56 HIGH does not restart the modem
- PCIe unbind/rebind after GPIO 56 toggle does not restart the modem
- The modem die requires a PMIC-level power cycle to restart from software shutdown
- Stock Android uses SPMI warm reset to the PMXPrairie PMIC for this purpose

**Critical warning**: Never use `gpioget` on GPIO 56. The `gpioget` command reconfigures
the pin from output to input, which drops the signal LOW. The modem interprets this as
"AP gone" and enters graceful shutdown. Recovery requires a full device reboot.

## Limitations and Future Work

The fundamental limitation is that no current mechanism successfully completes a modem
restart with EFS transfer over PCIe. All approaches — HW MCFG activation, SPMI warm
reset, PERST# toggle — fail at the same point: the 8 MB EFS transfer after firmware
download.

Potential avenues for improvement:

1. **Reduce EFS transfer size**: Investigate whether the modem can accept a partial or
   compressed EFS image during restart (unlikely given SAHARA protocol constraints)

2. **Improve PHY recovery**: Study why the modem's PCIe PHY dies permanently after three
   link-down cycles. A PMIC-level modem power cycle between attempts might reset the PHY.

3. **PCIe link parameter tuning**: Experiment with Gen2 x1 instead of Gen3 x2 during
   recovery to reduce signal integrity requirements

4. **Pre-load EFS before restart**: If the modem could cache EFS data in DRAM before
   the restart, it might not need the host-served EFS images during the restart sequence
