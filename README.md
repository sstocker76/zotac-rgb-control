# zotac-rgb-control

A small, dependency-free Windows tool for controlling the RGB lighting on a
**ZOTAC GAMING GeForce RTX 5070 Ti AMP Extreme INFINITY** without ZOTAC
FireStorm. It talks to the card's lighting controller over the GPU's I2C bus
through the NVIDIA driver (NvAPI), with a simple GUI and a command-line
interface.

> **Status: experimental.** The read-only probe has been run on real hardware
> and confirmed the controller address and register layout. The write path
> (changing colours/modes) follows the same register map but should be
> treated as early-stage. A backup of your current lighting is saved before
> the first change, and it can always be restored.

## Features

- Set mode, two colours, brightness, speed and direction per zone
  (logo, side bar, infinity mirror, or all zones at once)
- One-click **All off**
- **Undo** the last change and **Restore original** (pre-app) lighting
- Automatic backup before the first write; read-back check after every write
- Pure Python standard library (`ctypes` + `tkinter`) with no installs and no
  extra drivers, because it uses the NVIDIA driver that's already installed
- Refuses to run on any card other than the exact one it was built for

## Supported hardware

| Item | Value |
|---|---|
| Card | ZOTAC GAMING GeForce RTX 5070 Ti AMP Extreme INFINITY |
| PCI ID | `10DE:2C05` (NVIDIA RTX 5070 Ti) |
| Subsystem | `19DA:2762` (ZOTAC) |
| Lighting controller | I2C address `0x4B` on the GPU bus |
| OS | Windows 10/11, 64-bit, NVIDIA driver installed |

ZOTAC reuses subsystem `19DA:2762` across several RTX 5070 Ti models
(e.g. SOLID OC, AMP Extreme). Those may use the same controller but have
fewer zones; this has **not** been tested.

To check your card: Device Manager → Display adapters → your GPU →
Properties → Details → *Hardware Ids*. Look for
`PCI\VEN_10DE&DEV_2C05&SUBSYS_276219DA`.

## Windows executables (no Python needed)

Each push to `main` builds three standalone executables on a GitHub-hosted
Windows runner (see `.github/workflows/build-windows.yml`). Download
`ZotacRGB-windows.zip` from the latest run on the **Actions** tab, or from
**Releases** for tagged versions (`v*`).

| File | What it is |
|---|---|
| `ZotacRGB.exe` | The GUI. Double-click to open. |
| `zotac-rgb-cli.exe` | Same app for the command line, e.g. `zotac-rgb-cli status`, `zotac-rgb-cli off` |
| `zotac-probe.exe` | Read-only diagnostic (`zotac-probe --regs`) |

When run as an .exe, the backup files are kept in
`%LOCALAPPDATA%\zotac-rgb-control\` instead of next to the program.

The executables are not code-signed, so Windows SmartScreen may show
"Windows protected your PC" the first time; choose **More info → Run anyway**.
Some antivirus tools also flag PyInstaller one-file apps by mistake.

## Requirements (running from source)

- Windows 10 or 11 (64-bit)
- 64-bit Python 3.9 or newer (from python.org; includes tkinter)
- NVIDIA graphics driver
- Close **ZOTAC FireStorm**, **OpenRGB** and other RGB tools while using it,
  so they don't fight over the lighting controller

## Quick start

```powershell
git clone https://github.com/sstocker76/zotac-rgb-control.git
cd zotac-rgb-control

# 1. Optional: read-only check that your card and controller are found
python zotac_probe.py --regs

# 2. Show the current lighting
python zotac_rgb.py status

# 3. Open the GUI
python zotac_rgb.py
```

## Command-line usage

```powershell
python zotac_rgb.py                 # GUI
python zotac_rgb.py status          # print current settings
python zotac_rgb.py off             # all lights off

# static blue on every zone at 50% brightness
python zotac_rgb.py set --zone all --mode static --color 0080FF --brightness 50

# two-colour effect on the side bar only
python zotac_rgb.py set --zone sidebar --mode tandem --color FFFF00 --color2 1DFF00 --speed 20 --direction right

python zotac_rgb.py restore --last  # undo the most recent change
python zotac_rgb.py restore         # back to the lighting you had before first use
```

### Options for `set`

| Option | Values | Default |
|---|---|---|
| `--zone` | `logo`, `sidebar`, `mirror`, `all` | `all` |
| `--mode` | `static`, `breathe`, `fade`, `wink`, `glide`, `prism`, `bokeh`, `beacon`, `tandem`, `tidal`, `astra`, `cosmic`, `volta` | `static` |
| `--color` | colour 1, `RRGGBB` | `FFFFFF` |
| `--color2` | colour 2, `RRGGBB` (used by two-colour effects) | `000000` |
| `--brightness` | 0-100 | 100 |
| `--speed` | 0-100 | 20 |
| `--direction` | `left`, `right` | `right` |

## Files

| File | Purpose |
|---|---|
| `zotac_rgb.py` | The control app (GUI + CLI) |
| `zotac_probe.py` | Read-only diagnostic: finds the card and dumps the controller registers. Never writes. |
| `docs/PROTOCOL.md` | How the controller is addressed and what each register does |
| `docs/SAFETY.md` | Safety design, backups and recovery |
| `zotac_rgb_original.json` | Created on first change: your original lighting (never overwritten) |
| `zotac_rgb_last.json` | Created on every change: the state before that change (used by Undo) |

The two `.json` backup files are machine-specific and are excluded by
`.gitignore`. When running the built .exe they live in
`%LOCALAPPDATA%\zotac-rgb-control\`.

## Safety and recovery

- The app checks the exact PCI IDs and that the controller answers at `0x4B`
  before doing anything.
- It only writes to the lighting registers (`0x20`-`0x2F`) and the commit
  register (`0x17`). Reserved registers `0x2C`-`0x2F` are written back with
  whatever the card already holds.
- If anything looks wrong: run `python zotac_rgb.py restore`, or open
  FireStorm and set your lighting there, which overwrites everything this tool
  did.

See [docs/SAFETY.md](docs/SAFETY.md) for details.

## How it works

The card's lighting controller sits on the GPU's internal I2C bus. NvAPI
(the NVIDIA driver's own API, `nvapi64.dll`) exposes `NvAPI_I2CReadEx` and
`NvAPI_I2CWriteEx`, which this tool calls through `ctypes`. A lighting change
is 16 single-byte writes to registers `0x20`-`0x2F` followed by writing `0x01`
to the commit register `0x17`. Full details in
[docs/PROTOCOL.md](docs/PROTOCOL.md).

## Credits

The register map and mode values come from community reverse-engineering of
ZOTAC FireStorm in the [OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB)
ecosystem (the `ZotacBlackwellGPUController` work for RTX 50-series ZOTAC
cards, and OpenRGB issue #4790 for this card). This project is an independent
implementation built on that published information.

## Disclaimer

Not affiliated with or endorsed by ZOTAC or NVIDIA. The lighting protocol is
undocumented and was reverse-engineered by the community. Use at your own
risk.

## License

GPL-2.0-or-later, matching the OpenRGB work it builds on. See [LICENSE](LICENSE).
