# Display Fix: Pixelworks Iris Bypass and DSC Removal

## Summary

The Black Shark 3 (klein) display was non-functional under mainline Linux because the stock
Android display pipeline routes DSI output through a **Pixelworks Iris display processor**
before it reaches the panel. The stock device tree overlay (DTBO) configured DSI at
1440x3120 with Display Stream Compression (DSC) -- parameters intended for the Iris chip's
input, not the panel's native format. The fix bypasses Iris entirely via GPIO 71, disables
DSC, and drives the panel directly at its native 1080x2400@60Hz resolution.

## Hardware Overview

### Display Pipeline (Stock Android)

```
SoC DSI1 --> Pixelworks Iris --> Novatek NT37800 Panel
             (upscale, HDR)      (1080x2400 native)
```

In stock Android, the Qualcomm SM8250 SoC outputs DSI video at 1440x3120 with DSC
compression enabled. This signal feeds into the Pixelworks Iris display processor, which
handles upscaling, content-adaptive HDR tone mapping, and other image processing. The Iris
chip then drives the physical Novatek NT37800 AMOLED panel at its native 1080x2400
resolution.

### Display Pipeline (Mainline Linux)

```
SoC DSI1 --> Novatek NT37800 Panel
             (1080x2400 native, uncompressed)
```

In the mainline Linux configuration, GPIO 71 is driven HIGH to activate Iris analog bypass
mode. The DSI signal from the SoC reaches the panel directly, skipping the Iris chip
entirely. DSC is disabled, and the panel runs at its native resolution uncompressed.

### Panel

- **IC**: Novatek NT37800
- **Stock driver name**: `mdss_dsi_nt37800_cmd_boe` (BOE panel manufacturer)
- **DTS compatible**: `novatek,nt37801` (closest upstream mainline driver)
- **Interface**: MIPI DSI, connected to **DSI1** (not DSI0)
- **Native resolution**: 1080x2400
- **Reset GPIO**: 75 (active-low)

### Pixelworks Iris Display Processor

The Iris chip is an external display co-processor that sits on the DSI bus between the SoC
and the panel. On the Black Shark 3, it occupies several GPIOs:

| GPIO | Function |
|------|----------|
| 10   | Iris chip reset |
| 63   | Iris analog bypass status (readback) |
| 71   | Iris analog bypass control (HIGH = bypass, direct to panel) |
| 75   | Panel reset (active-low, active in both Iris and bypass modes) |
| 157  | Iris DSP 0.9V power enable |

In stock Android, the Iris driver (`pxlw,iris`) initializes the chip, configures its
processing pipeline, and manages the DSI link on both sides (SoC-to-Iris and
Iris-to-panel). There is no mainline Linux driver for Pixelworks Iris hardware.

## The Problem

### Symptom

No display output. The DRM subsystem failed to initialize the DSI link. The panel driver
could not complete its initialization sequence because the DSC parameters and
column/page addresses did not match what the panel expected.

### Root Cause

The stock DTBO for Klein (entry 10, "Klein QRD PVT") configured the DSI output with
parameters designed for the Pixelworks Iris chip's input interface:

- **Column address range**: 0x0000 to 0x059F (1440 pixels)
- **Page address range**: 0x0000 to 0x0C7F (3200 lines, including porch)
- **DSC enabled**: Version 1.1, 8bpc, 8bpp, slice 720x40, 2 slices per line

These parameters are what the Iris chip expects on its DSI input. They do not correspond to
the physical panel's native interface. When mainline Linux attempted to drive the panel
directly (Iris has no driver, so the DSI signal passes through it unprogrammed), the panel
rejected the configuration because:

1. It does not natively accept 1440x3120 addressing
2. The DSC Picture Parameter Set (PPS) was calibrated for the Iris chip, not the panel
3. The Iris chip, being uninitialized, did not forward or process the signal correctly

## The Fix

The fix consists of three parts: an Iris bypass pinctrl entry in the DTS, a kernel patch
to the panel driver, and a kernel configuration change.

### 1. Iris Bypass via GPIO 71

In the device tree, a pinctrl node drives GPIO 71 HIGH at DSI1 probe time, activating the
Iris chip's analog bypass mode. This electrically routes the DSI signal around the Iris
processing pipeline directly to the panel.

In `sm8250-blackshark-klein.dts`:

```dts
&tlmm {
    iris_bypass_pins: iris-bypass-pins {
        pins = "gpio71";
        function = "gpio";
        drive-strength = <2>;
        bias-disable;
        output-high;
    };
};

&mdss_dsi1 {
    vdda-supply = <&vreg_l9a_1p2>;
    pinctrl-names = "default";
    pinctrl-0 = <&iris_bypass_pins>;
    status = "okay";

    panel@0 {
        compatible = "novatek,nt37801";
        reg = <0>;

        vddio-supply = <&vreg_l12a_1p8>;
        vci-supply = <&vreg_bob>;
        vdd-supply = <&vreg_l9a_1p2>;

        reset-gpios = <&tlmm 75 GPIO_ACTIVE_LOW>;

        port {
            panel_in: endpoint {
                remote-endpoint = <&mdss_dsi1_out>;
            };
        };
    };
};

&mdss_dsi1_out {
    data-lanes = <0 1 2 3>;
    remote-endpoint = <&panel_in>;
};
```

Key details:
- The panel is on **DSI1**, not DSI0. The stock base DTB confirms DSI controller 1 at
  `0xae96000` is the active display controller.
- Four data lanes are used (`<0 1 2 3>`).
- The `iris_bypass_pins` pinctrl is bound to `&mdss_dsi1` so it activates when the DSI
  controller probes, before the panel driver runs its initialization sequence.

### 2. Panel Driver Patch: DSC Removal and Resolution Correction

The kernel patch `nt37801-klein-resolution.patch` modifies the upstream `panel-novatek-nt37801`
driver in three ways:

**a) Disable DSC initialization**

The original driver unconditionally enables DSC v1.1 with parameters matching the Iris
input (720x40 slices, 8bpc, 8bpp). The patch removes:
- The `drm_dsc_pps_payload_pack()` and `mipi_dsi_picture_parameter_set()` calls
- The `mipi_dsi_compression_mode(ctx->dsi, true)` call
- All DSC parameter assignment in the probe function (`dsc_version_major`,
  `slice_height`, `slice_width`, `slice_count`, `bits_per_component`,
  `bits_per_pixel`, `block_pred_enable`)

**b) Correct column and page addresses**

The stock values targeted the Iris input resolution:
- Column: 0x0000 to 0x059F (0x05A0 = 1440 pixels)
- Page: 0x0000 to 0x0C7F (0x0C80 = 3200 lines)

The patch changes these to the panel's native resolution:
- Column: 0x0000 to 0x0437 (0x0438 = 1080 pixels)
- Page: 0x0000 to 0x095F (0x0960 = 2400 lines)

**c) Update display mode timings**

The `drm_display_mode` structure is changed from 1440x3200@120Hz to 1080x2400@60Hz:

```c
/* Before (Iris input, 120Hz with DSC) */
.clock = (1440 + 20 + 4 + 20) * (3200 + 20 + 2 + 18) * 120 / 1000,
.hdisplay = 1440, .vdisplay = 3200,

/* After (panel native, 60Hz uncompressed) */
.clock = (1080 + 60 + 12 + 40) * (2400 + 8 + 1 + 36) * 60 / 1000,
.hdisplay = 1080, .vdisplay = 2400,
```

The patch also simplifies the panel initialization sequence. The original sequence included
vendor-specific register writes for DSC configuration (page 0x01 commands, QSEED
configuration, gamma curves). These are replaced with a minimal sequence: disable DSC
on the panel side (register 0x90 = 0x00), set correct column/page addresses, enable tear
effect, configure backlight control, and issue sleep-out/display-on.

### 3. Kernel Configuration: Panel Driver Built-In

The panel driver must be compiled as a built-in (`=y`), not a loadable module (`=m`):

```
CONFIG_DRM_PANEL_NOVATEK_NT37801=y
```

This is a hard requirement of the DRM MSM driver architecture. The MSM display controller
needs the panel to probe and provide its display mode before the DSI link initialization
can complete. This probe happens during the MDSS (Mobile Display Subsystem) initialization
chain:

```
MDSS probe --> DSI controller probe --> Panel probe (mode info needed here)
                                        --> DSI link up --> DRM connector ready
```

During early boot, only built-in drivers are available. Loadable modules are not inserted
until the initramfs hands off to the root filesystem. If the panel driver is `=m`, the DSI
controller probe stalls waiting for the panel, and the entire DRM subsystem fails to
initialize.

### 4. simpledrm Blacklist

The kernel command line includes:

```
initcall_blacklist=simpledrm_platform_driver_init
```

The `simpledrm` driver claims the framebuffer early in boot using the EFI/UEFI framebuffer
configuration left by the bootloader. On this device, the bootloader's framebuffer
configuration does not match the mainline display pipeline, and `simpledrm` interferes with
the MSM DRM driver's ability to take control of the display hardware. Blacklisting it
prevents this conflict.

## Bandwidth Analysis

Removing DSC increases the required DSI bandwidth. The 4-lane MIPI DSI D-PHY link on
SM8250 provides sufficient bandwidth for uncompressed 1080x2400@60Hz:

| Parameter | With DSC (stock) | Without DSC (current) |
|-----------|------------------|-----------------------|
| Resolution | 1440x3200 | 1080x2400 |
| Refresh rate | 120 Hz | 60 Hz |
| Bits per pixel | 8 (compressed) | 24 (RGB888) |
| Raw bandwidth | ~3.7 Gbps | ~3.7 Gbps |
| DSI lanes | 4 | 4 |
| Per-lane rate | ~0.93 Gbps | ~0.93 Gbps |

The SM8250's DSI PHY (v4.1) supports up to 2.5 Gbps per lane, so 0.93 Gbps per lane is
well within its capability. The uncompressed 1080x2400@60Hz mode uses roughly the same total
bandwidth as the compressed 1440x3200@120Hz mode, just with different tradeoffs.

## Result

With these changes applied, the display initializes successfully:

- **Resolution**: 1080x2400 at 60 Hz
- **Color depth**: 24-bit RGB (8 bits per component, uncompressed)
- **Interface**: DSI1, 4 lanes
- **Connector**: DRM connector registered, Phosh desktop environment renders correctly
- **Backlight**: Controlled via DCS WRITE_CONTROL_DISPLAY register

## Future Work

### DSC Re-enablement

The current uncompressed mode works but leaves bandwidth on the table. With correct DSC
parameters for the NT37800 panel (as opposed to the Iris chip), DSC could be re-enabled.
This would:

- Free DSI bandwidth, potentially enabling 90Hz or 120Hz refresh rates
- Reduce power consumption on the DSI PHY

This requires the NT37800 panel datasheet to determine the correct DSC PPS parameters
(slice dimensions, bits per component, bits per pixel, and the RC model parameters). The
stock DTBO's DSC parameters cannot be reused because they were calibrated for the Iris
chip's input, not the panel.

### Iris Driver

A mainline Pixelworks Iris driver would allow re-enabling the full display pipeline with
upscaling and HDR processing. This is a significant undertaking and is not planned. The
bypass approach provides a fully functional display with no image quality loss at the
panel's native resolution.

## File References

| File | Purpose |
|------|---------|
| `dts/sm8250-blackshark-klein.dts` | Device tree with Iris bypass pinctrl and DSI1 panel node |
| `nt37801-klein-resolution.patch` | Kernel patch: DSC removal, 1080x2400 timings, simplified init |
| `kernel config` | `CONFIG_DRM_PANEL_NOVATEK_NT37801=y` (built-in, not module) |
| `deviceinfo` | `initcall_blacklist=simpledrm_platform_driver_init` in kernel cmdline |

The kernel patch is applied in the shared community kernel package
(`linux-postmarketos-qcom-sm8250`) and is listed as a source file in its APKBUILD.
