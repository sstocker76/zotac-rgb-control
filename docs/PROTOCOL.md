# ZOTAC RTX 50-series lighting controller: protocol notes

These notes describe the lighting controller on the ZOTAC GAMING GeForce
RTX 5070 Ti AMP Extreme INFINITY (`10DE:2C05`, subsystem `19DA:2762`), as used
by `zotac_rgb.py`. The protocol is undocumented by ZOTAC. Register meanings come
from community reverse-engineering of FireStorm (OpenRGB
`ZotacBlackwellGPUController`) and were checked against a live read-out from
this card.

## Bus access

| Item | Value |
|---|---|
| Bus | GPU internal I2C, reached through NvAPI (`nvapi64.dll`) |
| Read call | `NvAPI_I2CReadEx` (interface ID `0x4D7B0709`) |
| Write call | `NvAPI_I2CWriteEx` (interface ID `0x283AC65A`) |
| Structure | `NV_I2C_INFO_V3`, version = `sizeof | (3 << 16)` |
| Device address | 7-bit `0x4B` (passed to NvAPI as 8-bit `0x96`) |
| Port | `portId = 1`, `bIsPortIdSet = 1`, `bIsDDCPort = 0` |
| Speed | `i2cSpeed = 0xFFFF` (deprecated field), `i2cSpeedKhz = default` |
| Register addressing | 1-byte register address, 1-byte data |

Address `0x4A` (used by some older ZOTAC cards) did not respond on this card.

## Lighting registers (`0x20`-`0x2F`)

| Reg | Name | Meaning |
|---|---|---|
| `0x20` | FIXED | Always `0x00` observed |
| `0x21` | ZONE | Target zone (see below) |
| `0x22` | MODE | Effect (see below) |
| `0x23`-`0x25` | R1 G1 B1 | Colour 1 |
| `0x26`-`0x28` | R2 G2 B2 | Colour 2 (two-colour effects) |
| `0x29` | BRIGHTNESS | 0-100 |
| `0x2A` | SPEED | 0-100 |
| `0x2B` | DIRECTION | `0x00` left, `0x01` right |
| `0x2C`-`0x2F` | reserved | Non-zero on this card (`05 01 01 01`); preserved, not zeroed |

## Control registers

| Reg | Name | Use |
|---|---|---|
| `0x17` | COMMIT | Write `0x01` to apply the values in `0x20`-`0x2F` |
| `0x11` | RELOAD | Listed by the community driver; **not used** by this tool |

## Zones

| Value | Zone |
|---|---|
| `0x00` | Logo (addressable LEDs) |
| `0x01` | Side bar (addressable LEDs) |
| `0x02` | Infinity mirror (single colour) |
| `0x03` | All zones (inferred: FireStorm left this value after a sync-all setting) |

## Modes

| Value | Mode | Value | Mode |
|---|---|---|---|
| `0x01` | Static | `0x0B` | Beacon |
| `0x02` | Breathe | `0x18` | Tandem |
| `0x03` | Fade | `0x19` | Tidal |
| `0x04` | Wink | `0x20` | Astra |
| `0x08` | Glide | `0x21` | Cosmic |
| `0x09` | Prism | `0x22` | Volta |
| `0x0A` | Bokeh | | |

Mode values were reverse-engineered from FireStorm v5.0.0.012E.

## Write sequence

1. Read the current `0x20`-`0x2F` values (and save them as a backup).
2. Write all 16 registers in order `0x20` → `0x2F`, one byte each, with a
   **3 ms** pause after each write.
3. Write `0x01` to `0x17` (commit), then pause **10 ms**.
4. Read `0x20`-`0x2F` back and compare `0x21`-`0x2B` with what was written.

## Reference read-out

Live values from this card while FireStorm's yellow/green *Tandem* effect was
running on all zones:

```
0x20  00   fixed
0x21  03   zone: all
0x22  18   mode: tandem
0x23  FF   R1 \
0x24  FF   G1  } colour 1 = #FFFF00 (yellow)
0x25  00   B1 /
0x26  1D   R2 \
0x27  FF   G2  } colour 2 = #1DFF00 (green)
0x28  00   B2 /
0x29  64   brightness 100
0x2A  14   speed 20
0x2B  01   direction right
0x2C  05   reserved
0x2D  01   reserved
0x2E  01   reserved
0x2F  01   reserved
```

A raw 32-byte read with no register address returned non-ASCII data
(no version string), so the card is identified by PCI IDs instead.

## Open questions

- Whether zone `0x03` always means "all zones" (inferred, not proven).
- What the reserved registers `0x2C`-`0x2F` control.
- Whether settings persist through a full power-off without FireStorm
  re-applying them, and the role of the `0x11` reload register.
- Per-LED (direct) control of the addressable logo and side-bar LEDs.
