# MCFG Provisioning

MCFG (Modem Configuration) is Qualcomm's carrier configuration framework. It controls
which RF bands the modem activates, which carrier-specific features are enabled, and how
the modem presents its capabilities to the host. On the SDX55M, MCFG provisioning is the
critical missing piece that prevents the modem from going online.

## Architecture

### modem_a Partition

The modem firmware and carrier configuration files reside on a FAT16 partition:

```
/dev/block/by-name/modem_a (or modem_b for the alternate slot)

image/
  sdx55m/              -- Modem firmware (sbl1.mbn, qdsp6sw.mbn, etc.)
  modem_pr/
    mcfg/
      configs/
        mcfg_hw/       -- Hardware MCFG configs
          .../SDX55/FUSION/LA/DSDS/mcfg_hw.mbn (~150 KB)
        mcfg_sw/       -- Software MCFG configs (241 carrier-specific)
          .../common/ROW/Commercial/mcfg_sw.mbn (~116 KB)
          .../[carrier]/[region]/mcfg_sw.mbn
```

To mount the partition:
```bash
mount -o ro /dev/disk/by-partlabel/modem_a /tmp/modem_a
```

### Two Types of MCFG Configuration

| Type | PDC config_type | Effect | Restart Required | Purpose |
|------|----------------|--------|-----------------|---------|
| Hardware (HW) | 0 | Sets DMS band capabilities, hardware-level RF config | Yes (full SoC restart) | Controls which bands the modem can physically use |
| Software (SW) | 1 | Sets NAS band preferences, carrier features | No (hot-swap) | Controls carrier-specific behavior and band selection |

The distinction is critical: **HW MCFG controls DMS band capabilities** (the gatekeeper
for online mode), while **SW MCFG only controls NAS-level preferences** (which are already
populated from firmware defaults). Without successful HW activation, DMS reports
bands='none' and the modem refuses to go online.

### MCFG MBN File Contents

Each MCFG MBN file is a container with NV items and EFS files:

- Typically 4 NV items (band filtering, device config)
- Typically 38 EFS files (policy XML files, band configuration)
- Band capabilities are encoded in policyman XML files within the EFS entries

These items are written to the modem's internal NV/EFS during MCFG activation.

## PDC Protocol (Platform Device Configuration)

PDC is the QMI service (service ID 0x24) used to manage MCFG configurations. The
protocol has three stages:

### 1. LOAD

Upload an MCFG MBN file to the modem in chunks:

```
PDC_LOAD_CONFIG_REQ:
  config_type:  0 (HW) or 1 (SW)
  total_size:   file size in bytes
  config_id:    unique identifier string
  frame_index:  chunk number (0-based)
  frame_data:   chunk payload (typically 900 bytes per frame)
  is_last:      true for final frame

Response: result=0 (success), error varies
```

A typical SW MCFG (~116 KB) requires approximately 130 frames. A typical HW MCFG
(~150 KB) requires approximately 105 frames.

The PDC LOAD last-frame timeout is benign: the modem sometimes does not send a response
indication for the final frame, but the configuration IS stored successfully. The
subsequent SELECT command confirms this.

### 2. SELECT

Mark a loaded configuration as the pending selection:

```
PDC_SET_SELECTED_CONFIG_REQ:
  config_type:  0 (HW) or 1 (SW)
  config_id:    identifier from LOAD step
  subscription_id: 0 (slot 1) or 1 (slot 2)
```

SELECT without ACTIVATE has no effect on modem behavior.

### 3. ACTIVATE

Apply the selected configuration:

```
PDC_ACTIVATE_CONFIG_REQ:
  config_type:  0 (HW) or 1 (SW)
  subscription_id: 0
```

The behavior differs dramatically between HW and SW activation:

**SW ACTIVATE (config_type=1)**:
- Takes effect immediately (hot-swap)
- No modem restart required
- NAS band preferences updated
- DMS capabilities unchanged (bands='none' persists)
- Error indication 4 is a warning (RAM-only, not NV-committed), activation still works

**HW ACTIVATE (config_type=0)**:
- Returns result=0 immediately
- Approximately 50 seconds later, triggers a full modem SoC restart
- Modem goes through PBL -> SBL -> SAHARA firmware download -> AMSS
- On this device, the restart consistently crashes at the EFS phase due to PCIe link
  loss (see [pcie-link-recovery.md](pcie-link-recovery.md))

## PDC Configuration Persistence

**PDC configurations do not persist across full power cycles.** After a device reboot,
all loaded PDC configurations are gone and must be reloaded. This is by design — the
modem expects MCFG state to be maintained in its internal EFS/RPMB, not in the PDC
staging area.

This means any PDC-based provisioning must run on every boot. The device package includes
a `modem-pdc-config.service` that loads SW MCFG on boot.

## RPMB Damage

During debugging attempt 39, a PDC HW ACTIVATE command permanently damaged the factory
MCFG provisioning state stored in the modem's RPMB (Replay Protected Memory Block).

Before the damage:
- Modem had factory-provisioned band capabilities
- DMS reported full band support
- Stock Android could bring the modem online with a simple RADIO_POWER sequence

After the damage:
- DMS reports bands='none' regardless of firmware version
- Band capabilities are not recoverable through EFS restore (stored in RPMB, not EFS)
- PDC DEACTIVATE returns error 3 (cannot deactivate what was damaged)
- Stock Android still works (ESOC warm-resets the modem, triggering full re-provisioning)

## Stock Android Approach

Analysis of stock Android radio logs (5660 lines of logcat radio output) reveals that
stock Android sends **zero PDC commands at runtime**:

1. Stock `qcrild` sends `RADIO_POWER OFF` followed by `RADIO_POWER ON` (with a 4-second
   gap between them)
2. The modem auto-selects MCFG from its internal EFS
3. The modem goes online in approximately 4 seconds
4. No PDC LOAD, SELECT, or ACTIVATE commands are ever issued

This works because:
- The modem's MCFG is pre-provisioned from factory, stored in RPMB/EFS
- Stock `rmt_storage` maintains EFS integrity across boots
- Stock ESOC can warm-reset the modem if MCFG needs re-provisioning
- The `ks` daemon and RFS symlink hierarchy provide all runtime files

## Tool Compatibility

### qmicli Limitations

`qmicli` version 1.38.0 (the version available in postmarketOS) has a critical bug:
`--pdc-load-config` triggers a segfault in musl's malloc (double-free). This is not
fixable without patching qmicli itself.

### Alternative Tools

PDC operations must use raw QRTR messaging instead of qmicli:

- **pdc-load-mcfg.c**: C tool compiled on-device for loading MCFG files via QRTR
- **Python PDC tools**: `pdc_mcfg.py`, `pdc_load.py`, `pdc_activate.py` for scripted
  PDC operations via QRTR sockets

### Firmware Version Requirement

PDC LOAD is only supported on MR0 firmware (MPSS.HI.2.0.c7-00168). The earlier MP3
firmware (MPSS.HI.1.0.c8-00633) returns error 23 (QMI_ERR_INTERNAL) on every PDC LOAD
attempt, regardless of config type or content.

Always verify firmware version before attempting PDC operations:
```bash
qmicli -d qrtr://3 --dms-get-revision
# Expected: MPSS.HI.2.0.c7-00168-SDX55_RMTEFS_PACK
```

## Current State and Limitations

| Capability | Status | Notes |
|------------|--------|-------|
| PDC LOAD (SW) | Working | MR0 firmware required |
| PDC LOAD (HW) | Working | MR0 firmware required |
| PDC SELECT | Working | Both HW and SW |
| SW ACTIVATE | Working | Hot-swap, no restart, but insufficient alone |
| HW ACTIVATE | Triggers crash | Full SoC restart, PCIe link dies at EFS phase |
| Config persistence | Not working | Must reload every boot |
| NV 441 direct write | Blocked | Firmware-protected (BAD_SECURITY) |
| NV 946 direct write | No effect | Accepts write but data is discarded |

The fundamental problem: the modem needs HW MCFG activation to populate DMS band
capabilities, but HW ACTIVATE triggers a modem restart that the PCIe link cannot survive.
Stock Android solves this with ESOC warm reset, which provides a clean modem power cycle.
The mainline port has no equivalent mechanism that successfully completes the full
restart sequence.
