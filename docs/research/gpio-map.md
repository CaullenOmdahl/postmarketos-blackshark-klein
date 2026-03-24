# Black Shark 3 (Klein) GPIO Map

Sources:
- Stock DTB (`firmware/stock-klein.dtb`) — base SoC GPIO map
- Stock DTBO (`firmware/stock-klein-dtbo.img`, entry 10 = Klein PVT 0x1010) — device-specific overlays

## TLMM (SoC) GPIO Map

| GPIO | Function | Notes |
|------|----------|-------|
| 0 | I2C: QUP SE19 SDA | |
| 1 | MDM: mdm2ap-errfatal | Also QUP SE19 SCL |
| 2 | LT9611 / QUP SE19 CS | HDMI bridge (likely unused) |
| 3 | MDM: mdm2ap-status | Also QUP SE19 SPI |
| 4 | I2C: QUP SE1 SDA | |
| 5 | I2C: QUP SE1 SCL | |
| 6 | NFC: enable | |
| 7 | NFC: clock request | |
| 8 | I2C: QUP SE4 SDA | |
| 9 | I2C: QUP SE4 SCL | |
| 10 | SPI: QUP SE4 MISO | |
| 11 | SPI: QUP SE4 MOSI | |
| 12 | I2C: QUP SE5 SDA | |
| 13 | I2C: QUP SE5 SCL | |
| 14 | wil6210 refclk enable | 60GHz WiGig, likely unused on Klein |
| 15 | SPI: QUP SE5 CLK | |
| 16 | UART: QUP SE6 CTS | BT HCI UART (QCA6390) |
| 17 | UART: QUP SE6 RTS | BT HCI UART |
| 18 | UART: QUP SE6 TX | BT HCI UART |
| 19 | UART: QUP SE6 RX | BT HCI UART |
| 20 | WLAN: enable | QCA6390 WiFi power enable |
| 21 | BT: enable | QCA6390 BT power enable / QUP SE7 |
| 22 | SPI: QUP SE7 CS | |
| 23 | SPI: QUP SE7 CLK | |
| 24 | I2C: QUP SE8 SDA | |
| 25 | I2C: QUP SE8 SCL | |
| 26 | CAM: rear sensor reset | |
| 27 | CAM: sensor rst2 | Auxiliary camera |
| 28 | I2C: QUP SE0 SDA | |
| 29 | I2C: QUP SE0 SCL | |
| 30 | SPI: QUP SE0 CS | |
| 31 | SPI: QUP SE0 CLK | |
| 32 | I2C: QUP SE12 SDA / WCD938x reset | WCD938x uses func2 mux on this pin |
| 33 | I2C: QUP SE12 SCL | |
| 34 | UART: QUP SE12 TX | Debug UART |
| 35 | UART: QUP SE12 RX | Debug UART |
| 36 | I2C: QUP SE13 SDA | Touchscreen bus |
| 37 | I2C: QUP SE13 SCL | Touchscreen bus |
| 38 | TOUCH: reset | GPIO_ACTIVE_LOW, Synaptics S3908 |
| 39 | TOUCH: IRQ | IRQ_TYPE_LEVEL_LOW, Synaptics S3908 |
| 40 | I2C: QUP SE14 SDA | |
| 41 | I2C: QUP SE14 SCL | |
| 42 | SPI: QUP SE14 CS | |
| 43 | SPI: QUP SE14 CLK | |
| 44 | I2C: QUP SE15 SDA | |
| 45 | I2C: QUP SE15 SCL | |
| 46 | SPI: QUP SE15 CS | |
| 47 | SPI: QUP SE15 CLK | |
| 48 | I2C: QUP SE16 SDA | |
| 49 | I2C: QUP SE16 SCL | |
| 50 | SPI: QUP SE16 CS | |
| 51 | FM: rtc6226 interrupt | FM radio (fmint-gpio) |
| 52 | UART: QUP SE17 CTS / I2C SDA | |
| 53 | UART: QUP SE17 RTS / I2C SCL | |
| 54 | UART: QUP SE17 TX | |
| 55 | UART: QUP SE17 RX | |
| 56 | MDM: ap2mdm-status | Modem status signal |
| 57 | MDM: ap2mdm-errfatal | Modem error signal |
| 58 | UART: QUP SE18 TX / I2C SDA | |
| 59 | UART: QUP SE18 RX / I2C SCL | |
| 60 | DISPLAY: DSI0 reset | |
| 61 | I2C: QUP SE11 SDA | |
| 62-64 | **UNMAPPED** | Not referenced in stock DTB |
| 65 | DISPLAY: DP USB plug CC detect | DisplayPort alt mode |
| 66 | DISPLAY: TE0 | Tearing effect signal, DSI0 |
| 67 | DISPLAY: TE1 | Tearing effect signal, DSI1 |
| 68 | **UNMAPPED** | |
| 69 | TSIF: tsif1_clk | Transport Stream IF (likely unused) |
| 70 | TSIF: tsif1_en | Likely unused |
| 71 | DISPLAY: Iris bypass | HIGH = bypass Pixelworks Iris, direct panel |
| 72 | TSIF: tsif1_sync | Likely unused |
| 73 | TSIF: tsif2_clk | Likely unused |
| 74 | TSIF: tsif2_en | Likely unused |
| 75 | TSIF: tsif2_data | Likely unused |
| 76 | TSIF: tsif2_sync | Likely unused |
| 77 | SDCARD: card detect | |
| 78 | CAM: RGB left sensor reset | |
| 79 | PCIE0: perst | WiFi QCA6390 PCIe reset |
| 80 | PCIE0: clkreq | |
| 81 | PCIE0: wake | |
| 82 | PCIE1: perst | |
| 83 | PCIE1: clkreq / 6DOF vio | |
| 84 | PCIE1: wake | |
| 85 | PCIE2: perst | |
| 86 | PCIE2: clkreq | |
| 87 | PCIE2: wake | |
| 88-90 | **UNMAPPED** | |
| 91 | CAM: sensor 3 reset / USB2 ID | Front camera? |
| 92 | CAM: ET right / rear aux reset | |
| 93 | CAM: ET left / rear main enable | |
| 94 | CAM: MCLK0 | |
| 95 | CAM: MCLK1 | |
| 96 | CAM: MCLK2 | |
| 97 | CAM: MCLK3 | |
| 98 | CAM: MCLK4 | Shared with MAX98927 speaker amp reset |
| 99 | CAM: MCLK5 | |
| 100 | CAM: MCLK6 | |
| 101 | CAM: CCI0 SDA | Camera I2C bus 0 |
| 102 | CAM: CCI0 SCL | |
| 103 | CAM: CCI1 SDA | Camera I2C bus 1 |
| 104 | CAM: CCI1 SCL | |
| 105 | CAM: CCI2 SDA | Camera I2C bus 2 |
| 106 | CAM: CCI2 SCL | |
| 107 | CAM: rear aux enable | |
| 108 | CAM: sensor 3 enable | |
| 109 | CAM: RGB right / rst2 | |
| 110 | NFC: enable (alt) | |
| 111 | NFC: interrupt | |
| 112-113 | **UNMAPPED** | |
| 114 | CAM: sensor 6 / ET vana enable | |
| 115 | CAM: RGB vdig enable | |
| 116 | CAM: RGB vio enable | |
| 117 | UART: QUP SE2 TX | I2C2 SDA in our DTS (speaker amp L) |
| 118 | UART: QUP SE2 RX | I2C2 SCL in our DTS (speaker amp L) |
| 119 | I2C: QUP SE3 SDA | |
| 120 | I2C: QUP SE3 SCL | |
| 121 | SPI: QUP SE3 CS | SLPI sensor SPI bus (LSM6DSO) |
| 122 | SPI: QUP SE3 CLK | SLPI sensor SPI bus |
| 123 | **UNMAPPED in DTB** | SLPI sensor IRQ (from stock sensor config JSON) |
| 124 | **UNMAPPED** | |
| 125 | I2C: QUP SE9 SDA | |
| 126 | I2C: QUP SE9 SCL | |
| 127 | SPI: QUP SE9 CS | |
| 128 | DISPLAY: DSI1 reset | Active display (DSI1, not DSI0) |
| 129 | I2C: QUP SE10 SDA | |
| 130 | CAM: sensor 4 / 6DOF left | |
| 131 | CAM: sensor 5 / 6DOF right | |
| 132 | SPI: QUP SE10 CLK | |
| 133 | AUDIO: TERT MI2S SCK (mi2s2_sck) | BCLK to speaker amps. Base DTB: display 1.8V / AUX PCM CLK |
| 134 | AUDIO: TERT MI2S DATA0 (mi2s2_data0) | MI2S RX line 0. Base DTB: LED 5V enable |
| 135 | AUDIO: TERT MI2S WS (mi2s2_ws) | LRCLK to speaker amps |
| 136 | AUDIO: PRI MI2S MCLK | |
| 137 | AUDIO: TERT MI2S DATA1 (mi2s2_data1) | MI2S TX line 1 — stock TX output to speaker amps. Base DTB: SEC MI2S MCLK |
| 138 | AUDIO: PRI AUX PCM CLK | |
| 139 | AUDIO: PRI AUX PCM DIN | |
| 140 | DISPLAY: LED driver en 2 | sde_led_driver_en2 |
| 141 | AUDIO: PRI AUX PCM SYNC | |
| 142 | AUDIO: SEC AUX PCM CLK | |
| 143 | AUDIO: SEC AUX PCM DIN | |
| 144 | DISPLAY: LED driver en 1 | sde_led_driver_en1 |
| 145 | CAM: ET vio enable | |
| 146-179 | **UNMAPPED** | Not referenced in stock DTB |

## PMIC GPIOs (from DTBO / our DTS)

| PMIC | GPIO | Function |
|------|------|----------|
| PM8150 | 6 | Volume Up button (GPIO_ACTIVE_LOW) |
| PM8150B | RESIN_N | Volume Down / Power key (PMIC hw block) |

## QUP Bus Summary

| QUP SE | GPIOs | Protocol | Device |
|--------|-------|----------|--------|
| SE0 | 28-31 | I2C/SPI | Unknown |
| SE1 | 4-5 | I2C | Unknown |
| SE2 | 117-118 | UART (stock) / I2C (our DTS) | Debug UART / MAX98927 speaker L |
| SE3 | 119-122 | I2C/SPI | SLPI sensors (LSM6DSO on SPI) |
| SE4 | 8-11 | I2C/SPI | Unknown |
| SE5 | 12-15 | I2C/SPI | Unknown |
| SE6 | 16-19 | UART | BT HCI (QCA6390) |
| SE7 | 20-23 | I2C/SPI | BT enable + unknown |
| SE8 | 24-25 | I2C | Unknown |
| SE9 | 125-127 | I2C/SPI | Unknown |
| SE10 | 129-132 | I2C/SPI | Unknown |
| SE11 | 60-63 | I2C/SPI | DSI0 reset shares GPIO 60 |
| SE12 | 32-35 | I2C/UART | WCD938x reset (func2) / debug UART |
| SE13 | 36-39 | I2C | Touchscreen (Synaptics S3908) |
| SE14 | 40-43 | I2C/SPI | Unknown |
| SE15 | 44-47 | I2C/SPI | Unknown |
| SE16 | 48-51 | I2C/SPI | FM radio IRQ on GPIO 51 |
| SE17 | 52-55 | UART/I2C | Unknown |
| SE18 | 56-59 | UART/I2C | MDM status GPIOs 56-57 |
| SE19 | 0-3 | I2C/SPI | MDM errfatal/status GPIOs 1,3 |

## Modem (SDX55M) GPIOs

| GPIO | Signal | Direction |
|------|--------|-----------|
| 1 | mdm2ap-errfatal | MDM -> AP |
| 3 | mdm2ap-status | MDM -> AP |
| 56 | ap2mdm-status | AP -> MDM |
| 57 | ap2mdm-errfatal | AP -> MDM |

## Display GPIOs

| GPIO | Function |
|------|----------|
| 60 | DSI0 reset (not used — display is on DSI1) |
| 65 | DP USB plug CC detect (DisplayPort alt mode) |
| 66 | TE0 (tearing effect, DSI0) |
| 67 | TE1 (tearing effect, DSI1 — active display) |
| 71 | Iris bypass (HIGH = bypass Pixelworks, direct panel) |
| 128 | DSI1 reset (active display reset) |
| 133 | Display 1.8V enable (shared with TERT AUX PCM CLK) |
| 134 | LED 5V enable (backlight power) |
| 140 | LED driver enable 2 |
| 144 | LED driver enable 1 |

## Camera GPIOs

| GPIO | Function |
|------|----------|
| 26 | Rear main reset |
| 27 | Aux sensor rst2 |
| 78 | RGB left sensor reset |
| 91 | Sensor 3 reset (front?) |
| 92 | ET right / rear aux reset |
| 93 | ET left / rear main enable |
| 94-100 | MCLK0-MCLK6 (7 camera clocks) |
| 101-106 | CCI0-CCI2 SDA/SCL (3 camera I2C buses) |
| 107 | Rear aux enable |
| 108 | Sensor 3 enable |
| 109 | RGB right / rst2 |
| 114 | Sensor 6 / ET vana enable |
| 115 | RGB vdig enable |
| 116 | RGB vio enable |
| 130 | Sensor 4 / 6DOF left |
| 131 | Sensor 5 / 6DOF right |
| 145 | ET vio enable |

Klein has 7 MCLK lines suggesting up to 7 cameras / depth sensors (rear main + ultra-wide + macro + depth + front + 2x IR/6DOF).

## DTBO-Only GPIOs (from Klein PVT overlay, dtbo_10)

These GPIOs are defined only in the DTBO overlay, not the base DTB.

### Gaming / Shoulder Buttons (gpio-keys)

| GPIO | Label | Key Code | Flags | Notes |
|------|-------|----------|-------|-------|
| 22 | slide_left | 0x3b (KEY_F1) | ACTIVE_LOW | Left shoulder trigger |
| 99 | slide_right | 0x3c (KEY_F2) | ACTIVE_LOW | Right shoulder trigger |
| 77 | slide_shark | 0x0a (KEY_9??) | ACTIVE_HIGH | Shark mode physical switch |
| PM8150 GPIO 6 | vol_up | KEY_VOLUMEUP | ACTIVE_LOW | Volume up |

### Pixelworks Iris 5 Display Processor

| GPIO | Function |
|------|----------|
| 10 | Iris chip reset (qcom,platform-iris-reset-gpio) |
| 63 | Iris analog bypass status |
| 71 | Iris analog bypass (HIGH = bypass, direct to panel) |
| 75 | Panel reset (qcom,platform-reset-gpio) — via Iris path |
| 157 | Iris DSP 0.9V power enable |
| 46 | ESD error IRQ |

### Force/Pressure Sensors (NIF)

| I2C Addr | Compatible | GPIO (IRQ) | Name | I2C Bus |
|----------|------------|------------|------|---------|
| 0x46 | nif,ni_force0 | GPIO 118 | ni_force_0 | Bus with hall_0 |
| 0x47 | nif,ni_force1 | GPIO 112 | ni_force_1 | Bus with hall_0 |
| 0x46 | nif,ni_force2 | GPIO 118 | ni_force_2 | Bus with hall_1 |
| 0x47 | nif,ni_force3 | GPIO 112 | ni_force_3 | Bus with hall_1 |

These are the pressure-sensitive shoulder triggers for gaming.

### RGB Gaming LEDs (Awinic AW22xxx)

| I2C Addr | Compatible | Reset GPIO | IRQ GPIO | Status on KLE-H0 |
|----------|------------|-----------|---------|-------------------|
| 0x64 | awinic,aw22xxx_led_logo | GPIO 82 | GPIO 11 | DISABLED |
| 0x6a | awinic,aw22xxx_led_a | GPIO 82 | GPIO 69 | Side LED — enabled |
| 0x6b | awinic,aw22xxx_led_b | GPIO 82 | — | DISABLED |

Only LED strip A (@0x6a) is enabled on non-Pro. Logo and strip B are disabled.

### Fingerprint Sensor (Goodix)

| Property | Value |
|----------|-------|
| Compatible | goodix,fingerprint |
| Reset GPIO | GPIO 113 (0x71) |
| IRQ GPIO | GPIO 23 (0x17) |
| Finger detect | PM8150B GPIO 1 |

### Hall Sensors (AKM AKM09970) — NOT PRESENT on KLE-H0

Both instances overridden to `compatible = "akm_disable"` in Klein DTBO.

| I2C Addr | Name | Reset GPIO |
|----------|------|-----------|
| 0x0D | hall_0 | GPIO 158 (0x9e) |
| 0x0D | hall_1 | GPIO 130 (0x82) |

### Stepper Motor (Haptic) — PRO ONLY, not on KLE-H0

mode3-stck overridden to NULL in Klein DTBO. Pop-up mechanical triggers are Pro-only.

| Property | GPIO |
|----------|------|
| mode1 | GPIO 78 (0x4e) |
| mode2 | GPIO 114 (0x72) |
| mode3-stck | PM8150L GPIO 6 (PWM) |
| mode4-dir | GPIO 6 |
| drv_boost_en | GPIO 117 (0x75) |
| stdby_reset_0 | GPIO 74 (0x4a) |
| bridge_en_0 | GPIO 121 (0x79) |
| fault_irq_0 | GPIO 84 (0x54) |
| stdby_reset_1 | GPIO 100 (0x64) |
| bridge_en_1 | GPIO 76 (0x4c) |
| fault_irq_1 | GPIO 51 (0x33) |

### Physical Extension Interface (Gaming Accessory Port) — PRO ONLY

Magnetic charging/accessory connector. Not present on KLE-H0.

| Property | GPIO |
|----------|------|
| pei-mos1-en | GPIO 15 (0x0f) |
| pei-mos2-en | GPIO 73 (0x49) |
| pei-ovp2-en | GPIO 72 (0x48) |
| pei-cc-on | GPIO 68 (0x44) |
| pei-otgBoost-en | GPIO 14 (0x0e) |
| pei-dpdmOvp-en | GPIO 129 (0x81) |

### Dual Battery System

| I2C Addr | Compatible | Notes |
|----------|------------|-------|
| 0x55 | ti,bq27750-1 | Battery gauge 1, capacity-full-ratio=96 |
| 0x55 | ti,bq27750-2 | Battery gauge 2 (different I2C bus) |
| — | blackshark,batt-controller | Dual battery selector, GPIO 159 (0x9f) |

### Speaker Amp Reset GPIO (PVT Override)

The PVT overlay changes MAX98927 reset from GPIO 98 to **GPIO 155** (0x9b).
Also adds MAX98927HAPL (haptic amp) with reset GPIO 145 (0x91).

### Misc

| GPIO | Device |
|------|--------|
| 83 | UART enable (qcom,uart-en-gpio) |
| 172 | Fingerprint IPC GPIO (alternative, qbt_handler disabled) |

## DTBO Variant List

The stock DTBO contains 33 entries covering Klein + Mobius (Black Shark 3 Pro):

| Entry | Model | board-id | Notes |
|-------|-------|----------|-------|
| 0-6 | Qualcomm reference (HDK/MTP/RUMI/CDP/QRD) | various | |
| 7 | Klein POST P1 ES | 0x211 | |
| 8 | Klein PVT OVERSEA | 0x1011 | |
| 9 | Klein PVT OVERSEA V4 | 0x1020 | |
| **10** | **Klein PVT** | **0x1010** | **OUR DEVICE** |
| 11 | Klein PRE-P1 | 0x210 | |
| 12 | Klein P2 | 0x1001 | |
| 13-18 | Klein POST P1 CS/1T4R/KOREA/etc. | various | |
| 19 | Klein K2 | 0x00 | |
| 20-32 | Mobius (Black Shark 3 Pro) variants | various | |

## Audio GPIOs

| GPIO | Function |
|------|----------|
| 133 | TERT MI2S SCK / BCLK (mi2s2_sck) — speaker amp clock |
| 134 | TERT MI2S DATA0 (mi2s2_data0) — RX line 0 |
| 135 | TERT MI2S WS / LRCLK (mi2s2_ws) — speaker amp frame sync |
| 136 | PRI MI2S MCLK |
| 137 | TERT MI2S DATA1 (mi2s2_data1) — TX line 1, stock speaker data output |
| 138 | PRI AUX PCM CLK |
| 139 | PRI AUX PCM DIN |
| 140 | PRI AUX PCM DOUT (shared: LED driver en 2) |
| 141 | PRI AUX PCM SYNC |
| 142 | SEC AUX PCM CLK |
| 143 | SEC AUX PCM DIN |
| 98 | MAX98927 speaker amp reset (shared with CAM MCLK4) |

## Interesting Peripherals Found

- **NFC**: GPIOs 6 (enable), 7 (clkreq), 110 (enable alt), 111 (interrupt)
- **FM Radio**: RTC6226, GPIO 51 (interrupt)
- **SD Card**: GPIO 77 (card detect) — Klein may have microSD slot?
- **USB2 ID**: GPIO 91 (shared with camera)
- **6DOF sensors**: GPIOs 83 (vio), 130 (left), 131 (right) — motion tracking cameras
- **WCD938x codec**: GPIO 32 (reset, func2 mux)
- **LT9611**: GPIO 2 — HDMI bridge (reference design, likely not populated)
