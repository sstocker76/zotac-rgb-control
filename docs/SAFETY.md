# Safety design and recovery

The GPU's I2C bus carries more than the lighting controller, so this tool is
deliberately narrow about what it touches.

## What the tool will and won't do

- **Identity check.** It only proceeds if NvAPI reports a GPU with PCI device
  `10DE:2C05` **and** subsystem `19DA:2762`. Any other card: it exits without
  touching the bus.
- **Controller check.** It reads the lighting registers at `0x4B` before any
  write. If the controller doesn't answer, it stops.
- **Fixed address, fixed registers.** Writes go only to device `0x4B`,
  registers `0x20`-`0x2F` and the commit register `0x17`. Nothing else.
- **Reserved registers preserved.** `0x2C`-`0x2F` are rewritten with the values
  the card already holds, never forced to zero.
- **Value clamping.** Brightness and speed are clamped to 0-100. Zones, modes
  and directions come from fixed lists.
- **Read-back verification.** After each commit, registers are read back. A
  mismatch is reported as an error.
- **The probe is read-only.** `zotac_probe.py` never calls `NvAPI_I2CWriteEx`.

## Backups

| File | Written | Used by |
|---|---|---|
| `zotac_rgb_original.json` | Once, before the very first change; never overwritten | `restore` / *Restore original* |
| `zotac_rgb_last.json` | Before every change | `restore --last` / *Undo* |

When running from source, both live next to `zotac_rgb.py` and are ignored by
git. When running the built `.exe`, they live in
`%LOCALAPPDATA%\zotac-rgb-control\`, because a one-file executable unpacks into
a temporary folder that Windows deletes when it exits.

## Recovery

1. `python zotac_rgb.py restore --last` undoes the most recent change.
2. `python zotac_rgb.py restore` returns to the lighting you had before first use.
3. Open ZOTAC FireStorm and choose any lighting setting. FireStorm rewrites the
   whole lighting configuration, so this undoes anything this tool has done.
4. FireStorm also offers a lighting reset in its SPECTRA settings.

## Good practice

- Close FireStorm, OpenRGB, SignalRGB, iCUE and similar tools first. Two
  programs writing to the same controller at once can leave it in a mixed state.
- Run `zotac_probe.py --regs` after driver or GPU firmware updates to confirm the
  controller still answers at `0x4B` before making changes.
- Don't run the tool on a different card model, even one with the same subsystem
  ID, without first checking it with the probe.
