# Stock Audio Architecture — Black Shark 3 (Klein)

Comprehensive reference extracted from stock ROM dump (KLEN2008060OS00MP3).
ROM source: Stock ROM dump (KLEN2008060OS00MP3)

## Hardware Overview

```
                    ┌─────────────────────────────────────────────────┐
                    │                  SM8250 SoC                     │
                    │                                                 │
                    │  ┌──────────┐    ┌────────────┐                │
                    │  │  Apps    │    │   ADSP     │                │
                    │  │  CPU     │───→│  (Q6 DSP)  │                │
                    │  └──────────┘    └─────┬──────┘                │
                    │                        │                       │
                    │              ┌─────────┴─────────┐             │
                    │              │   LPASS (Bolero)   │             │
                    │              │  RX/TX/VA/WSA      │             │
                    │              │   CDC Macros       │             │
                    │              └──┬──────────┬──────┘             │
                    │                 │          │                    │
                    │           SoundWire    Tertiary MI2S            │
                    │                 │     GPIOs 133-137             │
                    └─────────────────┼──────────┼───────────────────┘
                                      │          │
                              ┌───────┴───┐   ┌──┴──────────────┐
                              │  WCD9380  │   │  MAX98937 x2    │
                              │  Codec    │   │  Speaker Amps   │
                              │  (I2S/    │   │  L: I2C2 0x39   │
                              │  SWR)     │   │  R: I2C3 0x3a   │
                              └─────┬─────┘   └──┬──────────────┘
                                    │            │
                              ┌─────┴─────┐   ┌──┴──┐
                              │ Headphone │   │Spkrs│
                              │ Jack      │   └─────┘
                              │ + Mics    │
                              └───────────┘
```

## Audio Paths (Stock)

### 1. Speaker Playback

**Route:** `MultiMedia1 → TERT_MI2S_RX → MI2S GPIOs → MAX98937 amps → Speakers`

**MI2S Pin Configuration (from stock DTBO fragment@71):**
| Pin | GPIO | Function | Direction |
|-----|------|----------|-----------|
| SCK/BCLK | 133 | mi2s2_sck | Clock |
| WS/LRCLK | 135 | mi2s2_ws | Frame sync |
| SD0/DATA0 | 134 | mi2s2_data0 | RX (input to SoC) |
| SD1/DATA1 | 137 | mi2s2_data1 | **TX (output to amps)** |

**Critical:** Stock uses `rx-lines = <0x01>` (line 0 = RX/input) and `tx-lines = <0x02>` (line 1 = TX/output). The speaker output goes through GPIO 137 (data line 1), NOT GPIO 134 (data line 0).

**Stock DTBO MI2S config (fragment@71, targeting dai_mi2s2):**
```
qcom,msm-mi2s-rx-lines = <0x01>;   // bit 0 = line 0 for RX
qcom,msm-mi2s-tx-lines = <0x02>;   // bit 1 = line 1 for TX
```
Four pinctrl entries: `tert_mi2s_sck_active`, `tert_mi2s_ws_active`, `tert_mi2s_sd0_active`, `tert_mi2s_sd1_active`

**Stock mixer controls (from mixer_paths_Klein.xml):**
```xml
<!-- Default MI2S config -->
<ctl name="TERT_MI2S_RX Channels" value="Two" />
<ctl name="TERT_MI2S_RX Format" value="S16_LE" />
<ctl name="TERT_MI2S_RX SampleRate" value="KHZ_48" />

<!-- Speaker playback routing -->
<path name="deep-buffer-playback speaker">
    <ctl name="TERT_MI2S_RX Audio Mixer MultiMedia1" value="1" />
</path>

<!-- Speaker amp controls -->
<path name="speaker">
    <ctl name="Left Speaker Volume" value="2" />
    <ctl name="Right Speaker Volume" value="4" />
    <ctl name="Left Digital Gain" value="64" />
    <ctl name="Right Digital Gain" value="64" />
    <ctl name="Left Channel Enable" value="1" />
    <ctl name="Right Channel Enable" value="1" />
    <ctl name="Boost Output Voltage" value="10" />
</path>
```

**Amp ALSA controls (from stock audio_max98937.ko strings):**
- `Left Speaker Volume` / `Right Speaker Volume`
- `Left Digital Gain` / `Right Digital Gain`
- `Left Channel Enable` / `Right Channel Enable`
- `Left Boost Output Voltage` / `Right Boost Output Voltage`
- `Left Speaker DSP Enable` / `Right Speaker DSP Enable`
- `Left Speaker Ramp` / `Right Speaker Ramp`

**Earpiece mode:** Uses LEFT speaker amp at low volume:
```xml
<path name="handset">
    <ctl name="Left Speaker Volume" value="1" />
    <ctl name="Left Digital Gain" value="44" />
    <ctl name="Left Channel Enable" value="1" />
    <ctl name="Boost Output Voltage" value="10" />
</path>
```

**Mono speaker default:** RIGHT channel
```
persist.vendor.audio.calfile0=/vendor/etc/acdbdata/Klein/common/Klein_Bluetooth_cal.acdb
persist.vendor.audio.mono_speaker=right
```

### 2. Headphone Playback

**Route:** `MultiMedia1 → RX_CDC_DMA_RX_0 → SoundWire RX → WCD9380 → HPHL/HPHR → 3.5mm jack`

**Stock mixer controls:**
```xml
<!-- Headphone routing -->
<path name="deep-buffer-playback headphones">
    <ctl name="RX_CDC_DMA_RX_0 Audio Mixer MultiMedia1" value="1" />
</path>

<!-- Codec internal routing -->
<path name="headphones">
    <ctl name="RX_MACRO RX0 MUX" value="AIF1_PB" />
    <ctl name="RX_MACRO RX1 MUX" value="AIF1_PB" />
    <ctl name="RX_CDC_DMA_RX_0 Channels" value="Two" />
    <ctl name="HPHL_RDAC" value="Switch" />
    <ctl name="HPHR_RDAC" value="Switch" />
    <ctl name="RX INT0 DEM MUX" value="CLSH_DSM_OUT" />
    <ctl name="RX INT1 DEM MUX" value="CLSH_DSM_OUT" />
    <ctl name="RX_COMP1 Switch" value="1" />
    <ctl name="RX_COMP2 Switch" value="1" />
    <ctl name="RX INT0_1 MIX1 INP0" value="RX0" />
    <ctl name="RX INT1_1 MIX1 INP0" value="RX1" />
    <ctl name="RX0 Digital Volume" value="84" />
    <ctl name="RX1 Digital Volume" value="84" />
    <ctl name="HPHL Volume" value="14" />
    <ctl name="HPHR Volume" value="14" />
</path>
```

**Headphone + speaker combo:**
```xml
<path name="deep-buffer-playback speaker-and-headphones">
    <path name="deep-buffer-playback headphones" />
    <path name="deep-buffer-playback" />
</path>
```

**Headphone detection:** WCD9380 built-in MBHC (Microphone Bias Headphone Controller) handles jack detection and button press via SoundWire interrupt. Stock uses `qcom,msm-mbhc-usbc-audio-supported = <0>` (NOT USB-C audio, standard 3.5mm jack).

### 3. Microphone Capture

**Route:** `Mic → WCD9380 ADC → SoundWire TX → TX_CDC_DMA_TX_3 → MultiMedia capture`

**Stock mixer controls:**
```xml
<!-- Handset mic (bottom mic, voice calls) -->
<path name="handset-mic">
    <ctl name="TX_AIF1_CAP Mixer DEC0" value="1" />
    <ctl name="TX DMIC MUX0" value="DMIC1" />
    <ctl name="TX_CDC_DMA_TX_3 Channels" value="One" />
    <ctl name="MultiMedia1 Mixer TX_CDC_DMA_TX_3" value="1" />
</path>

<!-- Speaker mic (speakerphone, uses dual mics) -->
<path name="speaker-mic">
    <ctl name="TX_AIF1_CAP Mixer DEC0" value="1" />
    <ctl name="TX_AIF1_CAP Mixer DEC1" value="1" />
    <ctl name="TX DMIC MUX0" value="DMIC1" />
    <ctl name="TX DMIC MUX1" value="DMIC3" />
    <ctl name="TX_CDC_DMA_TX_3 Channels" value="Two" />
    <ctl name="MultiMedia1 Mixer TX_CDC_DMA_TX_3" value="1" />
</path>

<!-- Headset mic (inline mic on headset cable) -->
<path name="headset-mic">
    <ctl name="TX_AIF1_CAP Mixer DEC0" value="1" />
    <ctl name="TX SMIC MUX0" value="ADC0" />
    <ctl name="TX_CDC_DMA_TX_3 Channels" value="One" />
    <ctl name="MultiMedia1 Mixer TX_CDC_DMA_TX_3" value="1" />
    <ctl name="ADC1 Volume" value="12" />
    <ctl name="ADC1_MIXER Switch" value="1" />
    <ctl name="AMIC1_MIXER Switch" value="1" />
    <ctl name="HDR12 MUX" value="NO_HDR12" />
</path>

<!-- Recording (multimedia capture, stereo) -->
<path name="audio-record">
    <ctl name="MultiMedia1 Mixer TX_CDC_DMA_TX_3" value="1" />
</path>
```

**DMIC mapping (from stock mixer paths):**
- DMIC1 = bottom mic (handset/voice calls)
- DMIC3 = top mic (secondary for noise cancellation)
- DMIC5 = back mic (used in camcorder mode)
- ADC0/SMIC = headset inline mic

**Mic bias:**
```xml
<ctl name="MIC BIAS1 Standalone" value="1" />  <!-- DMIC bias -->
<ctl name="MIC BIAS3 Standalone" value="1" />  <!-- DMIC bias -->
```

### 4. Voice Call Audio

**Downlink (earpiece/speaker):**
```xml
<path name="voice-call">
    <ctl name="TERT_MI2S_RX_Voice Mixer VoiceMMode1" value="1" />  <!-- for speaker -->
</path>

<path name="compress-voip-call headphones">
    <ctl name="RX_CDC_DMA_RX_0_Voice Mixer VoiceMMode1" value="1" />  <!-- for headphones -->
</path>
```

**Uplink (mic):**
```xml
<path name="voice-mic">
    <ctl name="VoiceMMode1_Tx Mixer TX_CDC_DMA_TX_3_MMode1" value="1" />
</path>
```

### 5. Bluetooth Audio

```xml
<path name="deep-buffer-playback bt-sco">
    <ctl name="SLIM7_RX Audio Mixer MultiMedia1" value="1" />
</path>
<path name="deep-buffer-playback bt-a2dp">
    <ctl name="SLIM7_RX Audio Mixer MultiMedia1" value="1" />  <!-- same path -->
</path>
<path name="bt-sco-mic">
    <ctl name="MultiMedia1 Mixer SLIM7_TX" value="1" />
</path>
```

### 6. Haptic Feedback

Stock has a dedicated MAX98937 haptic amplifier at I2C address 0x3d (completely separate from speaker amps):
- **I2C bus:** 11 (qupv3_se11_i2c) — NOT bus 2/3 like speaker amps
- Reset GPIO: 145 base, 155 PVT override (distinct from speaker amp GPIO 98)
- Has MCLK clock input (speaker amps don't)
- Stock driver: `audio_max98937hap.ko`
- Compatible: `maxim,max98927HAPL`
- mono_stereo=0, interleave=0
- PVT adds `lra_type = <1>` (Linear Resonant Actuator motor)

## MAX98937 Amplifier Details

### IC Confirmation
- **Hardware is MAX98937** — confirmed via stock `audio_max98937.ko` module containing `"This is max98937! device version 0x%02X"`
- Stock DTBO uses `maxim,max98927` compatible string as legacy DT binding
- REV_ID = 0x43 at register 0x0600 (MAX98937 address)
- REV_ID at 0x01FF (MAX98927 address) returns 0x00

### Register Map (MAX98937 vs MAX98927)

| Register | MAX98937 | MAX98927 | Notes |
|----------|----------|----------|-------|
| Interrupt_Raw_1 | 0x0001 | 0x0001 | Same |
| Interrupt_State_2 | 0x0002 | 0x0002 | Same — CLKSTART bit here |
| PCM_Rx_Enables_A | 0x0018 | 0x0018 | Same |
| PCM_Mode_Config | **0x0023** | 0x0020 | DIFFERENT |
| PCM_Clock_setup | **0x0025** | 0x0022 | DIFFERENT |
| PCM_Sample_rate | **0x0026** | 0x0023 | DIFFERENT |
| PCM_to_spk_monomix_A | **0x0028** | 0x0025 | DIFFERENT |
| PCM_to_spk_monomix_B | **0x0029** | 0x0026 | DIFFERENT |
| AMP_volume_control | **0x0036** | 0x0036 | Same addr, verify |
| AMP_DSP_Config | **0x0037** | 0x0037 | Same addr, verify |
| Tone_Generator | **0x0038** | — | MAX98937 only |
| AMP_enables | **0x0039** | 0x003A | DIFFERENT, bit layout differs |
| Speaker_source_select | **0x003A** | 0x003B | DIFFERENT |
| Speaker_Gain | **0x003B** | 0x003C | DIFFERENT |
| SSM_Configuration | **0x003C** | 0x003D | DIFFERENT |
| Boost_Control_0 | **0x003F** | 0x0042 | DIFFERENT |
| Boost_Control_1 | **0x0041** | 0x0043 | DIFFERENT |
| Boost_Vout_ReadBack | **0x0078** | — | MAX98937 only |
| Global_Enable | **0x0500** | 0x00FF | COMPLETELY DIFFERENT |
| REV_ID | **0x0600** | 0x01FF | COMPLETELY DIFFERENT |

### AMP_enables (0x0039) Bit Layout
- Bit 0: SPK_EN (speaker enable)
- Bit 7: DEM (digital emphasis)
- Write 0x81 for both enabled (NOT 0x80!)

### Initialization Sequence (from OPPO vendor driver + stock mixer analysis)

**Left amp (bus 2, addr 0x39):**
| Step | Register | Value | Purpose |
|------|----------|-------|---------|
| 1 | 0x0018 | 0x01 | PCM_Rx_Enables: CH0 (left) |
| 2 | 0x0023 | 0x40 | PCM_Mode: I2S, 16-bit |
| 3 | 0x0025 | 0x02 | PCM_Clock: 64 BCLK/LRCLK |
| 4 | 0x0026 | 0x08 | PCM_Sample_rate: 48kHz |
| 5 | 0x0028 | 0x80 | Monomix_A: left channel |
| 6 | 0x0029 | 0x00 | Monomix_B: left channel |
| 7 | 0x0036 | 0x38 | AMP_volume: +13dB |
| 8 | 0x0037 | 0x0F | AMP_DSP: DC blocker + dither + ramp |
| 9 | 0x0039 | 0x81 | AMP_enables: SPK_EN + DEM |
| 10 | 0x003A | 0x00 | Spk_Src: PCM source |
| 11 | 0x003B | 0x55 | Speaker_Gain: default |
| 12 | 0x003C | 0x85 | SSM: spread spectrum on |
| 13 | 0x003F | 0x1C | Boost_Ctrl_0: voltage |
| 14 | 0x0041 | 0x40 | Boost_Ctrl_1: current |
| 15 | 0x0500 | 0x01 | Global_Enable: ON |

**Right amp (bus 3, addr 0x3a) — same except:**
- 0x0018 = 0x02 (CH1)
- 0x0028 = 0x81 (right channel)
- 0x0029 = 0x01 (right channel)

### Success Indicators
- Int_State_2 (0x0002): CLKSTART bit set = clock detected
- Boost_Vout_ReadBack (0x0078): non-zero = boost converter running
- Live_Status (0x0003 or similar): check for thermal/OCP flags

## WCD9380 Codec

**Connection:** SoundWire (NOT I2C/SPI direct) — managed through LPASS Bolero macros
**Mainline driver:** `snd-soc-wcd938x` (WCD9380 and WCD9385 share driver, "wcd938x")

**Key codec DAIs (from stock):**
- `wcd9380_cdc` — main codec
- RX ports: HPHL (port 1), HPHR (port 2), EAR/AUX (port 3)
- TX ports: ADC1 (port 1), ADC2 (port 2), ADC3 (port 3), DMIC0-3 (ports 4-7)

**Bolero CDC macros (LPASS internal):**
- RX macro: `rx_macro` — headphone/earpiece output
- TX macro: `tx_macro` — microphone input
- VA macro: `va_macro` — voice activation (always-listening)
- WSA macro: `wsa_macro` — Wall/Speaker Amplifier (NOT used on Klein — Klein uses MI2S for external amps)

## Stock Audio Properties (from vendor/build.prop)

```properties
vendor.audio.feature.a2dp_offload.enable=true
vendor.audio.feature.compress_meta_data.enable=true
vendor.audio.feature.compr_voip.enable=false
vendor.audio.feature.deepbuffer_as_primary.enable=true
vendor.audio.feature.display_port.enable=true
vendor.audio.feature.fm.enable=true
vendor.audio.feature.hdmi_edid.enable=true
vendor.audio.feature.hfp.enable=true
vendor.audio.feature.incall_music.enable=true
vendor.audio.feature.multi_voice_session.enable=true
vendor.audio.feature.spkr_prot.enable=false
vendor.audio.feature.usb_offload.enable=true
vendor.audio.feature.vbat.enable=true
vendor.audio.feature.wsa.enable=false
vendor.audio.feature.audiozoom.enable=false
vendor.audio.feature.snd_mon.enable=true
vendor.audio.offload.buffer.size.kb=32
vendor.audio.offload.gapless.enabled=true
vendor.audio_hal.period_size=192
persist.vendor.audio.calfile0=/vendor/etc/acdbdata/Klein/common/Klein_Bluetooth_cal.acdb
persist.vendor.audio.calfile1=/vendor/etc/acdbdata/Klein/common/Klein_Codec_cal.acdb
persist.vendor.audio.calfile2=/vendor/etc/acdbdata/Klein/common/Klein_Codec_B_cal.acdb
persist.vendor.audio.calfile3=/vendor/etc/acdbdata/Klein/common/Klein_General_cal.acdb
persist.vendor.audio.calfile4=/vendor/etc/acdbdata/Klein/common/Klein_Global_cal.acdb
persist.vendor.audio.calfile5=/vendor/etc/acdbdata/Klein/common/Klein_Handset_cal.acdb
persist.vendor.audio.calfile6=/vendor/etc/acdbdata/Klein/common/Klein_Hdmi_cal.acdb
persist.vendor.audio.calfile7=/vendor/etc/acdbdata/Klein/common/Klein_Headset_cal.acdb
persist.vendor.audio.calfile8=/vendor/etc/acdbdata/Klein/common/Klein_Speaker_cal.acdb
persist.vendor.audio.mono_speaker=right
persist.vendor.audio.spv3.enable=true
persist.vendor.audio.avs.afe_api_version=2
persist.vendor.audio.vbat.enabled=true
ro.vendor.audio.sdk.fluencetype=fluence
```

**Key takeaways from properties:**
- `spkr_prot.enable=false` — no speaker protection (stock doesn't use DSP speaker protection)
- `wsa.enable=false` — WSA codec macro NOT used (confirms external amps via MI2S, not WSA SoundWire)
- `fm.enable=true` — generic Qualcomm flag, but NO FM radio IC on Klein (no rtc6226 in DTBO)
- `mono_speaker=right` — default mono playback uses RIGHT speaker
- `period_size=192` — audio buffer period size

## Stock Kernel Modules (Audio)

29 audio modules in `/vendor/lib/modules/`:
```
audio_apr.ko          audio_adsp_loader.ko   audio_q6_notifier.ko
audio_q6.ko           audio_usf.ko           audio_native_auditing.ko
audio_q6_pdr.ko       audio_pinctrl_lpi.ko   audio_swr.ko
audio_swr_ctrl.ko     audio_platform.ko      audio_hdmi.ko
audio_stub.ko         audio_wcd_core.ko      audio_wcd9xxx.ko
audio_bolero_cdc.ko   audio_wsa_macro.ko     audio_va_macro.ko
audio_rx_macro.ko     audio_tx_macro.ko       audio_wcd938x.ko
audio_wcd938x_slave.ko audio_machine_kona.ko  audio_max98937.ko
audio_max98937hap.ko  audio_tfa98xx.ko       audio_snd_event.ko
audio_mbhc.ko         audio_wcd_spi.ko
```

**Module load order (from stock init):**
1. `audio_apr` → `audio_q6` → `audio_q6_notifier` → `audio_q6_pdr` — Q6 DSP communication
2. `audio_adsp_loader` — triggers ADSP firmware load
3. `audio_pinctrl_lpi` → `audio_swr` → `audio_swr_ctrl` — SoundWire bus
4. `audio_bolero_cdc` → `audio_rx_macro` → `audio_tx_macro` → `audio_va_macro` → `audio_wsa_macro` — Bolero CDC macros
5. `audio_wcd_core` → `audio_wcd9xxx` → `audio_wcd938x` → `audio_wcd938x_slave` — WCD9380 codec
6. `audio_max98937` → `audio_max98937hap` — Speaker amps
7. `audio_machine_kona` → `audio_snd_event` — Sound card / machine driver
8. `audio_mbhc` — Headphone jack detection

## ACDB Calibration Files

Located at `/vendor/etc/acdbdata/Klein/`:
```
common/
  Klein_Bluetooth_cal.acdb    (15 KB)
  Klein_Codec_cal.acdb        (390 KB)
  Klein_Codec_B_cal.acdb      (3 KB)
  Klein_General_cal.acdb      (53 KB)
  Klein_Global_cal.acdb       (5 KB)
  Klein_Handset_cal.acdb      (9 KB)
  Klein_Hdmi_cal.acdb         (2 KB)
  Klein_Headset_cal.acdb      (9 KB)
  Klein_Speaker_cal.acdb      (9 KB)
factory/
  Klein_Bluetooth_cal.acdb    (duplicate)
  ...
oversea/
  Klein_Bluetooth_cal.acdb    (different tuning for global variant)
  ...
```

These are Android-specific calibration databases (not usable on pmOS directly). The mainline kernel handles calibration differently — through codec driver defaults and UCM profiles.

## Stock DTBO Audio Nodes (Entry 10: Klein QRD PVT)

### Speaker Amplifiers (Full Raw DTS)
```
fragment@78 → i2c2 (qupv3_se2_i2c, bus 2):
  spkamp@39 {
    compatible = "maxim,max98927L";
    status = "okay";
    reg = <0x39>;
    mono_stereo_mode = <0x03>;      // stereo, both channels active
    interleave_mode = <0x01>;       // interleaved data
    pinctrl-names = "pinctrl_default", "pinctrl_suspend";
    pinctrl-0 = <&smartpa0_reset_high>;  // GPIO 98 output-high, pull-up, drive-strength 2
    pinctrl-1 = <&smartpa0_reset_low>;   // GPIO 98 output-low, pull-down, drive-strength 2
    maxim,98927-reset-gpio = <&tlmm 98 0>;
    // NO supply properties — amp power is hardwired at board level
  };

fragment@79 → i2c3 (qupv3_se3_i2c, bus 3):
  spkamp@3a {
    compatible = "maxim,max98927R";
    status = "okay";
    reg = <0x3a>;
    mono_stereo_mode = <0x03>;
    interleave_mode = <0x01>;
    pinctrl-names = "pinctrl_default", "pinctrl_suspend";
    pinctrl-0 = <&smartpa0_reset_high>;  // same pinctrl as left (shared GPIO 98)
    pinctrl-1 = <&smartpa0_reset_low>;
    maxim,98927-reset-gpio = <&tlmm 98 0>;
    // NO supply properties
  };

fragment@82 → i2c11 (qupv3_se11_i2c, bus 11):
  spkamp@3d {
    compatible = "maxim,max98927HAPL";
    status = "okay";
    reg = <0x3d>;
    mono_stereo_mode = <0x00>;      // mono
    interleave_mode = <0x00>;       // no interleave
    pinctrl-names = "pinctrl_default", "pinctrl_suspend";
    pinctrl-0 = <&smartpa1_reset_high>;  // GPIO 145
    pinctrl-1 = <&smartpa1_reset_low>;
    maxim,98927-reset-gpio = <&tlmm 145 0>;
    clock-names = "mclk";
    clocks = <&phandle 0x06>;       // has MCLK, speaker amps don't
  };

fragment@92 → PVT override for haptic amp:
  spkamp@3d {
    pinctrl-0 = <&smartpa2_reset_high>;  // GPIO 155 (PVT revision)
    pinctrl-1 = <&smartpa2_reset_low>;
    maxim,98927-reset-gpio = <&tlmm 155 0>;
    lra_type = <0x01>;              // LRA haptic motor type
  };
```

**Power supply note:** Stock DTBO defines NO regulator supply properties (vdd-supply, vbat-supply, etc.)
for any amp node. Amp power is hardwired/always-on at the board level. No software regulator control needed.

### MI2S Configuration
```
fragment@71 → dai_mi2s2 (Tertiary MI2S):
  qcom,msm-mi2s-rx-lines = <0x01>;  // line 0 for RX
  qcom,msm-mi2s-tx-lines = <0x02>;  // line 1 for TX
  pinctrl-0 = <&tert_mi2s_sck_active>,
              <&tert_mi2s_ws_active>,
              <&tert_mi2s_sd0_active>,
              <&tert_mi2s_sd1_active>;  // GPIO 137!

fragment@43 → sound card:
  qcom,model = "kona-mtp-snd-card";
  qcom,msm-mi2s-master = <1>, <1>, <1>, <1>, <1>;  // all MI2S ports master mode
```

## Resolved Blindspots

### Amp power supplies — NOT needed
Stock DTBO has zero supply properties on amp nodes. Power is hardwired at board level. No regulator
control required in DTS or driver.

### WSA codec path — NOT used on Klein
`audio_tuning_mixer.txt` has WSA SoundWire path (SpkrLeft/Right COMP/BOOST/VISENSE/SWR DAC_Port
switches), but `vendor.audio.feature.wsa.enable=false` confirms Klein uses MI2S for external amps,
not WSA. WSA controls in stock configs are generic Qualcomm boilerplate.

### FM radio — NOT present
GPIO 51 labeled "rtc6226 interrupt" in GPIO map, but no FM radio IC in stock DTBO entry 10.
FM mixer paths and vendor libraries are generic Qualcomm DSP support, not device-specific hardware.

### Tone generator silence — EXPLAINED
The MAX98937 DAC output stage needs a valid MI2S frame (WS toggling) even for internal tone
generation. Without frame sync, output is gated. Same root cause as no MI2S output — fixing
sd-lines + GPIO 137 should fix both. Secondary factor: mainline MAX98927 driver corrupts chip
registers during probe (writes to wrong addresses), potentially putting chip in undefined state.

### Stock audio init — SIMPLE
No hidden GPIO toggles or regulator sequences in init.rc for audio. HAL service starts, loads
modules in order, applies mixer_paths. No speaker-specific daemon or calibration loader.

### Haptic amp — SEPARATE
Haptic MAX98937 at 0x3d is on I2C bus 11 (qupv3_se11_i2c), not bus 2/3. Has MCLK clock input
that speaker amps don't have. PVT reset GPIO 155 (not 98). Completely independent of speaker path.

## Current pmOS Audio State (Gaps)

### What Works
- ADSP firmware loads (remoteproc shows ADSP running)
- Sound card probes: `SM8250-BlackShark-Klein`
- Both amps respond on I2C (REV_ID = 0x43)
- MI2S signals toggle: BCLK (GPIO 133), WS (GPIO 135), DATA0 (GPIO 134)
- ALSA PCM opens and runs (aplay reaches RUNNING state)

### What's Broken / Missing

**Speakers (3 blockers):**
1. **sd-lines wrong** — DTS has `qcom,sd-lines = <0>` (data line 0), stock uses line 1 (GPIO 137) for TX output. Need `qcom,sd-lines = <1>`.
2. **GPIO 137 not muxed** — upstream sm8250.dtsi `tert_mi2s_active` only defines 3 pins (133, 134, 135). Must add custom pinctrl for GPIO 137 (`mi2s2_data1` function).
3. **MAX98927 driver corrupts MAX98937 on every boot** — mainline driver writes to wrong register addresses during probe. Key corruption: writes to 0x00FF (MAX98927 Global_Enable → unknown MAX98937 register), writes to 0x003A (MAX98927 AMP_enables → MAX98937 Speaker_source_select). Must be blocked or replaced before speakers can work.

**Driver fix options (pick one):**
- **Option A: Blacklist module** — `echo "blacklist snd-soc-max98927" > /etc/modprobe.d/blacklist-max98927.conf`, init amps via i2ctransfer script. Fastest PoC, no kernel rebuild.
- **Option B: Disable in kconfig** — `CONFIG_SND_SOC_MAX98927=n`, rebuild kernel. Clean but no ALSA controls.
- **Option C: Patch max98927.c** — Add MAX98937 compatible + register map. Proper fix, upstreamable, provides ALSA controls. Most work.

**Headphones (likely works, needs testing):**
4. **Headphone path UNTESTED** — WCD938x HPHL/HPHR output is independent of MI2S/speaker issues. DTS already has proper SoundWire + MBHC config. May already work with correct mixer controls.
5. **UCM profile incomplete** — current `Klein-HiFi.conf` only has speaker verb, no headphone verb.
6. **Jack detection untested** — WCD938x MBHC should handle automatically (mainline sm8250 machine driver manages it). Stock confirms standard 3.5mm jack (msm-mbhc-usbc-audio-supported = 0).

**Microphones (unconfigured):**
7. **Capture path NOT configured** — TX_CDC_DMA_TX_3 mixer controls not set up in UCM.
8. **DMIC routing unknown** — need to test each DMIC MUX to map to physical mics (DMIC1=bottom, DMIC3=top, DMIC5=back per stock mixer paths, but needs verification on pmOS).

**Remaining unknowns:**
9. **Interleave mode** — stock sets `interleave_mode = <1>` on both speaker amps. This is a vendor driver property (not mainline). Unknown if it affects MI2S data format or if mainline ignores it.

### Current Kernel Config (Audio)
```
CONFIG_SND_SOC_QDSP6=m
CONFIG_SND_SOC_QDSP6_COMMON=m
CONFIG_SND_SOC_QDSP6_CORE=m
CONFIG_SND_SOC_QDSP6_AFE=m
CONFIG_SND_SOC_QDSP6_AFE_DAI=m
CONFIG_SND_SOC_QDSP6_AFE_CLOCKS=m
CONFIG_SND_SOC_QDSP6_APM=m
CONFIG_SND_SOC_QDSP6_APM_DAI=m
CONFIG_SND_SOC_QDSP6_PRM=m
CONFIG_SND_SOC_SM8250=m
CONFIG_SND_SOC_WCD938X=m
CONFIG_SND_SOC_WCD938X_SDW=m
CONFIG_SND_SOC_MAX98927=m       # WRONG for MAX98937!
CONFIG_SOUNDWIRE=m
CONFIG_SOUNDWIRE_QCOM=m
CONFIG_QCOM_APR=m
```

### Current UCM Profile (Klein-HiFi.conf)
Located at: `pmaports/device/testing/device-blackshark-klein/Klein-HiFi.conf`
- Has Speaker verb with `TERT_MI2S_RX Audio Mixer MultiMedia1` routing
- Missing: Headphone verb, Headset verb, Mic verb, Voice Call verb

### Current DTS Audio Nodes
```dts
&q6afedai {
    dai@20 {
        reg = <TERTIARY_MI2S_RX>;
        qcom,sd-lines = <0>;        // WRONG — should be <1>
    };
};

sound: &{/} {
    compatible = "qcom,sm8250-sndcard";
    model = "SM8250-BlackShark-Klein";
    pinctrl-0 = <&tert_mi2s_active>;  // Missing GPIO 137 pinctrl
    // ...
};
```

## Implementation Plan (Priority Order)

### Phase 1: Fix Speaker Output (3 changes + 1 driver decision)
1. **Add GPIO 137 pinctrl** — define `tert_mi2s_sd1_active` state in DTS for `mi2s2_data1` function
2. **Fix sd-lines** — change `qcom,sd-lines = <0>` to `<1>` in q6afedai dai@20
3. **Add pinctrl to sound node** — `pinctrl-0 = <&tert_mi2s_active>, <&tert_mi2s_sd1_active>;`
4. **Block MAX98927 driver** — blacklist module to prevent register corruption, then:
   - Write i2ctransfer init script using the 15-step sequence from "Initialization Sequence" section
   - OR patch max98927.c (better long-term, but more work)
5. Test with `aplay` after setting `TERT_MI2S_RX Audio Mixer MultiMedia1 = 1`
6. Verify: `Boost_Vout_ReadBack (0x0078)` should be non-zero, `Int_State_2 (0x0002)` CLKSTART set

### Phase 2: Test Headphones (likely already works)
1. Test headphone output with raw ALSA — set mixer controls from stock headphone path:
   ```
   amixer cset name='RX_CDC_DMA_RX_0 Audio Mixer MultiMedia1' 1
   amixer cset name='RX_MACRO RX0 MUX' 'AIF1_PB'
   amixer cset name='RX_MACRO RX1 MUX' 'AIF1_PB'
   amixer cset name='RX_CDC_DMA_RX_0 Channels' 'Two'
   amixer cset name='HPHL_RDAC' 'Switch'
   amixer cset name='HPHR_RDAC' 'Switch'
   amixer cset name='HPHL Volume' 14
   amixer cset name='HPHR Volume' 14
   aplay -D hw:0,0 /tmp/test.wav  # with headphones plugged in
   ```
2. Verify jack detection (WCD938x MBHC — should auto-detect)
3. If working, add Headphone verb to UCM profile

### Phase 3: Enable Microphones
1. Set stock mixer controls and test capture:
   ```
   amixer cset name='TX_AIF1_CAP Mixer DEC0' 1
   amixer cset name='TX DMIC MUX0' 'DMIC1'
   amixer cset name='TX_CDC_DMA_TX_3 Channels' 'One'
   amixer cset name='MultiMedia1 Mixer TX_CDC_DMA_TX_3' 1
   arecord -D hw:0,0 -f S16_LE -r 48000 -c 1 /tmp/test_record.wav
   ```
2. Test each DMIC MUX (DMIC1, DMIC3, DMIC5) to map to physical mics
3. Add mic capture controls to UCM profile

### Phase 4: UCM Profile + Desktop Integration
1. Complete UCM with all verbs: Speaker, Headphones, Headset, HandsetMic, SpeakerMic
2. Add jack detection hooks (JackControl for headphone insertion)
3. Install `pipewire-pulse pipewire-pulse-systemd` for desktop integration
4. Test volume keys (gsd-media-keys → pipewire-pulse → ALSA)
5. Unmask `alsa-restore` service (currently masked in device package)

## References
- Stock mixer_paths_Klein.xml: `ROM/vendor_b/vendor/etc/mixer_paths_Klein.xml` (3578 lines)
- Stock audio_platform_info.xml: `ROM/vendor_b/vendor/etc/audio_platform_info.xml`
- OPPO MAX98937 vendor driver: `github.com/oppo-source/kernel-4.19_audio/.../max989xx/max98937.h`
- Issue brief: `docs/research/speaker-audio-issue-brief.md`
- PoC design: `docs/plans/2026-03-05-speaker-audio-poc-design.md`
- PoC plan: `docs/plans/2026-03-05-speaker-audio-poc-plan.md`
