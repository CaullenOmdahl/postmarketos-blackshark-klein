# Speaker Audio Issue Brief — Black Shark 3 (Klein)

## Status: No Sound From Speakers

We have display and touch working on postmarketOS. Speaker audio does not work.

## What We Know Works

- **ADSP firmware loads** — remoteproc shows ADSP running, APR communication works
- **Sound card probes** — `SM8250-BlackShark-Klein` sound card registered
- **Both amps respond on I2C** — REV_ID = 0x43 at bus 2/0x39 (left) and bus 3/0x3a (right)
- **DPCM routing connects** — MultiMedia1 frontend → TERT_MI2S_RX backend, both in "start" state
- **DAPM path fully powered** — Every widget from mixer to codec output is ON
- **ALSA PCM opens and runs** — `aplay` reaches RUNNING state
- **q6afe_port_start called** — ftrace confirms full call chain through to ADSP ACK
- **BCLK toggles on GPIO 133** — 1.536 MHz clock measured via /dev/mem GPIO register reads
- **Stock firmware confirms TERT_MI2S_RX for speakers** — mixer_paths_Klein.xml uses this path
- **ALSA mixer controls present** — `TERT_MI2S_RX Audio Mixer MultiMedia1` exists (numid=288)

## What Is Broken

**WS (word select / LRCLK) on GPIO 135 is stuck at 0.**
**DATA on GPIO 134 is stuck at 0.**

BCLK runs but the MI2S frame generator never starts. Without WS, the amps have no frame sync and ignore the BCLK. Without DATA, there's no audio signal.

## What This Means

The ADSP receives the MI2S port configuration and ACKs it, but doesn't actually start the MI2S frame generator. The clock (set by a separate `q6afe_set_lpass_clock` call) works, but the I2S port itself (configured by `AFE_PARAM_ID_I2S_CONFIG` + `AFE_PORT_CMD_DEVICE_START`) doesn't start generating WS or serializing data.

## Known Issues (4 total)

### 1. Missing GPIO 137 (mi2s2_data1) in pinctrl — LIKELY ROOT CAUSE

**Stock DTBO fragment@71** (targeting `dai_mi2s2` = Tertiary MI2S) configures **4 pinctrl entries**:
- `tert_mi2s_sck_active` — GPIO 133
- `tert_mi2s_ws_active` — GPIO 135
- `tert_mi2s_sd0_active` — GPIO 134
- **`tert_mi2s_sd1_active` — GPIO 137** ← MISSING from our config

**Our DTS** references only `&tert_mi2s_active` from upstream sm8250.dtsi, which defines only 3 pins (133, 134, 135). GPIO 137 (`mi2s2_data1`) is never muxed to its MI2S function.

Stock DTBO also sets the MI2S data line configuration:
```
qcom,msm-mi2s-rx-lines = <0x01>;   // line 0 for RX (data IN to SoC)
qcom,msm-mi2s-tx-lines = <0x02>;   // line 1 for TX (data OUT to amps)
```

**This means the stock firmware uses data line 1 (GPIO 137) as the TX output to speakers, NOT data line 0 (GPIO 134).** Our DTS only configures `qcom,sd-lines = <0>` (line 0), and never muxes GPIO 137 at all.

### 2. Wrong sd-lines in q6afedai

Our DTS:
```dts
&q6afedai {
    dai@20 {
        reg = <TERTIARY_MI2S_RX>;
        qcom,sd-lines = <0>;        // Only data line 0
    };
};
```

Stock expects line 1 for TX (output to speakers). We may need `qcom,sd-lines = <1>` or `<0 1>`.

### 3. Amp IC identification — RESOLVED: MAX98937

**Confirmed MAX98937** via stock ROM analysis (2026-03-07):
- Stock kernel modules: `audio_max98937.ko` and `audio_max98937hap.ko` in `/vendor/lib/modules/`
- Modules contain version detection code: `"This is max98937! device version 0x%02X"`
- REV_ID = 0x43 at address 0x0600 (MAX98937 register, confirmed on live device)
- Stock DTBO uses `maxim,max98927` compatible as **legacy DT binding** — the module accepts
  this string for backward compatibility but the hardware is MAX98937
- The mainline kernel MAX98927 driver writes to wrong register addresses for MAX98937

### 4. Reset GPIO uncertainty

Stock DTBO has TWO configurations:
- **Main speaker amps** (fragment@78, @79): `maxim,98927-reset-gpio = <... 0x62 0x00>` → GPIO 98
- **HAP amp at 0x3d** (fragment@93): `maxim,98927-reset-gpio = <... 0x9b 0x00>` → GPIO 155

The GPIO 155 override is for the **haptic amp (0x3d)**, NOT the main speaker amps. The main amps use GPIO 98, which matches our DTS. The earlier claim that "PVT DTBO overrides reset to GPIO 155" was wrong — that override targets a different amp.

## Hardware Path (Updated)

```
CPU → ADSP (q6afe) → LPASS MI2S2 → GPIO 133 (BCLK/SCK)    ✓ toggles
                                   → GPIO 134 (SD0/DATA0)   ✗ stuck 0 (may be RX-only)
                                   → GPIO 135 (WS/LRCLK)    ✗ stuck 0
                                   → GPIO 137 (SD1/DATA1)   ✗ NOT MUXED (stock TX output!)
                                              ↓
                                   MAX98927 left  (I2C bus 2, 0x39, reset GPIO 98)
                                   MAX98927 right (I2C bus 3, 0x3a, reset GPIO 98)
                                              ↓
                                         Speakers
```

## What We've Tried

- Verified GPIOs 133-135 are correctly muxed to `mi2s2_sck`, `mi2s2_data0`, `mi2s2_ws`
- Verified `tert_mi2s_active` pinctrl is applied (from upstream sm8250.dtsi)
- Confirmed q6afe_port_start sends both I2S config and device start, ADSP ACKs both
- Confirmed sm8250 machine driver sets correct master mode (BP_FP) and format (I2S)
- Confirmed stock mixer_paths_Klein.xml uses same TERT_MI2S_RX path
- Set mixer controls: `TERT_MI2S_RX Audio Mixer MultiMedia1 = 1`
- Attempted MAX98937 register overwrite via i2ctransfer (irrelevant without I2S data)

## What To Try Next (Priority Order)

### HIGH PRIORITY — Likely to fix WS/DATA issue

1. **Add GPIO 137 pinctrl** — Define a `tert_mi2s_sd1_active` pin state in our DTS and add it to the sound node's pinctrl-0. This muxes GPIO 137 to `mi2s2_data1` function:
   ```dts
   tert_mi2s_sd1_active: tert-mi2s-sd1-active-state {
       pins = "gpio137";
       function = "mi2s2_data1";
       drive-strength = <8>;
       bias-disable;
       output-high;
   };
   ```

2. **Update q6afedai sd-lines** — Change from `<0>` to `<1>` (use data line 1 for TX, matching stock `tx-lines = <0x02>`) or `<0 1>` (both lines):
   ```dts
   &q6afedai {
       dai@20 {
           reg = <TERTIARY_MI2S_RX>;
           qcom,sd-lines = <1>;  // or <0 1>
       };
   };
   ```

3. **Add sd1 to sound node pinctrl** — Include the new pin state alongside the existing one:
   ```dts
   &sound {
       pinctrl-0 = <&tert_mi2s_active>, <&tert_mi2s_sd1_active>;
   };
   ```

### MEDIUM PRIORITY — Should be done regardless

4. **Confirm amp IC** — On the live device, read REV_ID from both MAX98927 (0x01FF) and MAX98937 (0x0600) addresses:
   ```bash
   i2ctransfer -f -y 2 w2@0x39 0x01 0xFF r1  # MAX98927 REV_ID
   i2ctransfer -f -y 2 w2@0x39 0x06 0x00 r1  # MAX98937 REV_ID
   ```

5. **Check headphone output** — WCD938x headphone path (RX_CODEC_DMA_RX_0 → HPHL/HPHR) is independent of MI2S. It may already work. Test:
   ```bash
   amixer -c 0 cset name='TERT_MI2S_RX Audio Mixer MultiMedia1' 0
   amixer -c 0 cset name='RX_CODEC_DMA_RX_0 Audio Mixer MultiMedia1' 1  # if this control exists
   aplay -D hw:0,0 /tmp/test.wav  # with headphones plugged in
   ```

### LOW PRIORITY — Only if above doesn't work

6. **Compare downstream CAF q6afe I2S config struct** — check if stock ADSP expects different params
7. **Try TDM port type** — same physical pins but different AFE config path
8. **Enable ADSP logging** — extract firmware logs to see what ADSP does with our config

## Stock Mixer Path Reference

From `mixer_paths_Klein.xml`:
```xml
<!-- Default TERT MI2S config -->
<ctl name="TERT_MI2S_RX Channels" value="Two" />
<ctl name="TERT_MI2S_RX Format" value="S16_LE" />

<!-- Speaker playback -->
<path name="deep-buffer-playback speaker">
    <ctl name="TERT_MI2S_RX Audio Mixer MultiMedia1" value="1" />
</path>

<!-- Speaker + headphone combo -->
<path name="deep-buffer-playback speaker-and-headphones">
    <path name="deep-buffer-playback headphones" />
    <path name="deep-buffer-playback" />
</path>
```

## Stock DTBO Audio Summary (Klein PVT, entry 10)

| Node | Compatible | I2C | Reset GPIO | Notes |
|------|-----------|-----|------------|-------|
| spkamp@39 | maxim,max98927L | bus 2 | 98 | Left speaker, mono_stereo=3, interleave=1 |
| spkamp@3a | maxim,max98927R | bus 3 | 98 | Right speaker, mono_stereo=3, interleave=1 |
| spkamp@3d | maxim,max98927HAPL | bus ? | 155 | Haptic amp, mono_stereo=0, interleave=0 |
| fragment@71 | dai_mi2s2 target | - | - | rx-lines=0x01, tx-lines=0x02, 4-pin pinctrl |
| fragment@43 | sound card | - | - | mi2s-master all=1, model="kona-mtp-snd-card" |

## PipeWire / PulseAudio Status

PipeWire is running as the audio backend, NOT PulseAudio (contrary to previous belief).
- `pipewire.service` — active and running
- `wireplumber.service` — active and running
- `pipewire-pulse` package — NOT INSTALLED (PulseAudio compat layer missing)
- `pipewire-pulse.socket` — refuses to start (service unit not found)
- `gsd-media-keys` — running but can't control volume (no PulseAudio socket)

Volume keys work at the kernel input level (evtest confirms KEY_VOLUMEUP and KEY_VOLUMEDOWN) but have no effect in Phosh because `gsd-media-keys` needs PulseAudio (or pipewire-pulse) to adjust volume.

**Fix:** `apk add pipewire-pulse pipewire-pulse-systemd` then reboot.

## Core Question (Refined)

**Is the ADSP failing to start the MI2S frame generator because GPIO 137 (data line 1) was never muxed, and the stock firmware expects TX on line 1?**

The stock DTBO explicitly configures `tx-lines = <0x02>` (bit 1 = line 1) for tertiary MI2S. Our DTS only configures `sd-lines = <0>` (line 0) and never muxes GPIO 137. If the ADSP firmware routes TX audio to data line 1 but that pin isn't muxed to MI2S function, the frame generator may refuse to start or the data simply has nowhere to go.
