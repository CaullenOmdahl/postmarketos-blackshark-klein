# Contributing

Contributions are welcome. This is a single-device port with limited hardware availability, so please keep the following in mind.

## Reporting Issues

Open a GitHub issue with:
- What you tried (build commands, flash steps)
- What happened (error messages, dmesg output)
- Your pmbootstrap version and kernel version

## Pull Requests

- Follow existing code style and conventions
- Add `SPDX-License-Identifier` headers to new source files (MIT for tools/configs, GPL-2.0-only for kernel code)
- Kernel patches must apply cleanly against the `linux-postmarketos-qcom-sm8250` tree
- Test on actual hardware when possible; clearly mark untested changes

## Code Style

- Shell scripts: POSIX sh where possible, bash only when needed
- Python tools: Python 3, no external dependencies beyond `socket`/`struct`/`os`
- C code: kernel style for kernel modules, standard C99 for userspace

## Device Access

Only one Black Shark 3 (KLE-H0) exists for testing this port. If you have access to another unit, your testing is especially valuable. The device has a Snapdragon 865 (SM8250) SoC and an external SDX55M modem on PCIe — findings from similar hardware (QRB5165-RB5, other SM8250 devices with SDX55M) are relevant.

## What Needs Help

See the [hardware status](docs/hardware-status.md) for current state. The highest-impact areas:

1. **Modem online mode** — SDX55M boots but stays offline (DeviceNotReady). Needs ESOC-equivalent warm reset or alternative MCFG activation approach.
2. **Speaker audio** — MAX98937 amps respond to I2C but produce no sound. Register map differs from MAX98927 kernel driver.
3. **Camera** — Not started. Four sensors, needs ISP and libcamera work.
4. **Upstream** — Getting patches accepted into mainline Linux and the pmaports tree.
