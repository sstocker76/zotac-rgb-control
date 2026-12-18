# SPDX-License-Identifier: GPL-2.0-or-later
"""
zotac_rgb.py - control the RGB lighting on a ZOTAC RTX 5070 Ti AMP Extreme INFINITY.

Card:        PCI 10DE:2C05, subsystem 19DA:2762
Controller:  I2C 0x4B on the GPU bus (confirmed by zotac_probe.py)
Protocol:    registers 0x20-0x2F, commit 0x01 -> 0x17
             (community reverse engineering, OpenRGB ZotacBlackwellGPUController)

Safety:
  * Only runs if the exact card above is found.
  * Before the FIRST write it saves the current lighting to
    zotac_rgb_original.json (never overwritten) so you can always get back.
  * Every change also saves the previous state to zotac_rgb_last.json.
  * Reserved registers 0x2C-0x2F are written back with whatever the card
    already holds, never zeroed.
  * Every write is read back and checked.

Usage (close FireStorm / OpenRGB first):
  python zotac_rgb.py                  open the GUI
  python zotac_rgb.py status           show current registers
  python zotac_rgb.py off              all lights off
  python zotac_rgb.py set --zone all --mode static --color 0080FF --brightness 60
  python zotac_rgb.py restore          put back the original (pre-app) lighting
  python zotac_rgb.py restore --last   undo the most recent change
"""

import argparse
import ctypes
import json
import os
import sys
import time
from ctypes import (POINTER, Structure, byref, c_int32, c_uint8, c_uint32,
                    c_void_p, create_string_buffer)

# ----------------------------------------------------------------- constants
ID_Initialize            = 0x0150E828
ID_Unload                = 0xD22BDD7E
ID_EnumPhysicalGPUs      = 0xE5AC921F
ID_GPU_GetFullName       = 0xCEEE8E9F
ID_GPU_GetPCIIdentifiers = 0x2DDFB66E
ID_I2CReadEx             = 0x4D7B0709
ID_I2CWriteEx            = 0x283AC65A

NVAPI_OK = 0
EXPECTED_DEVICE = 0x2C0510DE
EXPECTED_SUBSYS = 0x276219DA
ADDR = 0x4B

REG_BASE   = 0x20          # 16 registers 0x20..0x2F
REG_COMMIT = 0x17
WRITE_DELAY  = 0.003       # 3 ms between register writes
COMMIT_DELAY = 0.010       # 10 ms after commit

ZONES = {"logo": 0x00, "sidebar": 0x01, "mirror": 0x02, "all": 0x03}
MODES = {
    "static": 0x01, "breathe": 0x02, "fade": 0x03, "wink": 0x04,
    "glide": 0x08, "prism": 0x09, "bokeh": 0x0A, "beacon": 0x0B,
    "tandem": 0x18, "tidal": 0x19, "astra": 0x20, "cosmic": 0x21, "volta": 0x22,
}
DIRECTIONS = {"left": 0x00, "right": 0x01}

FROZEN = getattr(sys, "frozen", False)   # True when running as a built .exe


def _data_dir():
    # A one-file .exe unpacks into a temp folder that is deleted on exit, so
    # backups must live somewhere permanent: %LOCALAPPDATA%\zotac-rgb-control.
    if FROZEN:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        path = os.path.join(base, "zotac-rgb-control")
        os.makedirs(path, exist_ok=True)
        return path
    return os.path.dirname(os.path.abspath(__file__))


HERE = _data_dir()
ORIGINAL_FILE = os.path.join(HERE, "zotac_rgb_original.json")
LAST_FILE = os.path.join(HERE, "zotac_rgb_last.json")


class NV_I2C_INFO_V3(Structure):
    _fields_ = [
        ("version", c_uint32), ("displayMask", c_uint32),
        ("bIsDDCPort", c_uint8), ("i2cDevAddress", c_uint8),
        ("pbI2cRegAddress", POINTER(c_uint8)), ("regAddrSize", c_uint32),
        ("pbData", POINTER(c_uint8)), ("cbSize", c_uint32),
        ("i2cSpeed", c_uint32), ("i2cSpeedKhz", c_uint32),
        ("portId", c_uint8), ("bIsPortIdSet", c_uint32),
    ]


class CardError(Exception):
    pass


# ------------------------------------------------------------------ hardware
class ZotacCard:
    def __init__(self):
        if sys.platform != "win32":
            raise CardError("Run this on Windows with the NVIDIA driver installed.")
        if ctypes.sizeof(c_void_p) != 8:
            raise CardError("Please use 64-bit Python.")
        try:
            dll = ctypes.WinDLL("nvapi64.dll")
        except OSError:
            raise CardError("Could not load nvapi64.dll (NVIDIA driver missing?).")
        qi = dll.nvapi_QueryInterface
        qi.restype, qi.argtypes = c_void_p, [c_uint32]

        def fn(fid, *args):
            ptr = qi(fid)
            if not ptr:
                raise CardError(f"NvAPI function 0x{fid:08X} not available.")
            return ctypes.CFUNCTYPE(c_int32, *args)(ptr)

        self._init = fn(ID_Initialize)
        self._unload = fn(ID_Unload)
        enum = fn(ID_EnumPhysicalGPUs, POINTER(c_void_p), POINTER(c_uint32))
        get_name = fn(ID_GPU_GetFullName, c_void_p, ctypes.c_char_p)
        get_pci = fn(ID_GPU_GetPCIIdentifiers, c_void_p, POINTER(c_uint32),
                     POINTER(c_uint32), POINTER(c_uint32), POINTER(c_uint32))
        self._read = fn(ID_I2CReadEx, c_void_p, POINTER(NV_I2C_INFO_V3), POINTER(c_uint32))
        self._write = fn(ID_I2CWriteEx, c_void_p, POINTER(NV_I2C_INFO_V3), POINTER(c_uint32))

        if self._init() != NVAPI_OK:
            raise CardError("NvAPI_Initialize failed.")
        handles = (c_void_p * 64)()
        count = c_uint32()
        if enum(handles, byref(count)) != NVAPI_OK:
            raise CardError("Could not enumerate GPUs.")
        self.gpu = None
        for i in range(count.value):
            dev, sub, rev, ext = c_uint32(), c_uint32(), c_uint32(), c_uint32()
            get_pci(handles[i], byref(dev), byref(sub), byref(rev), byref(ext))
            if dev.value == EXPECTED_DEVICE and sub.value == EXPECTED_SUBSYS:
                name = create_string_buffer(64)
                get_name(handles[i], name)
                self.gpu = handles[i]
                self.name = name.value.decode(errors="replace")
        if self.gpu is None:
            self._unload()
            raise CardError("ZOTAC RTX 5070 Ti (19DA:2762) not found - nothing done.")
        # make sure the controller answers before we ever write
        self.read_regs()

    def close(self):
        self._unload()

    def _xfer(self, func, reg, data_buf, length):
        reg_buf = (c_uint8 * 1)(reg)
        info = NV_I2C_INFO_V3()
        info.version = ctypes.sizeof(NV_I2C_INFO_V3) | (3 << 16)
        info.bIsDDCPort = 0
        info.i2cDevAddress = (ADDR << 1) & 0xFF
        info.pbI2cRegAddress = ctypes.cast(reg_buf, POINTER(c_uint8))
        info.regAddrSize = 1
        info.pbData = ctypes.cast(data_buf, POINTER(c_uint8))
        info.cbSize = length
        info.i2cSpeed = 0xFFFF
        info.i2cSpeedKhz = 0
        info.portId = 1
        info.bIsPortIdSet = 1
        unknown = c_uint32(0)
        return func(self.gpu, byref(info), byref(unknown))

    def read_reg(self, reg):
        buf = (c_uint8 * 1)()
        status = self._xfer(self._read, reg, buf, 1)
        if status != NVAPI_OK:
            raise CardError(f"Read of register 0x{reg:02X} failed (status {status}).")
        return buf[0]

    def write_reg(self, reg, value):
        buf = (c_uint8 * 1)(value & 0xFF)
        status = self._xfer(self._write, reg, buf, 1)
        if status != NVAPI_OK:
            raise CardError(f"Write of register 0x{reg:02X} failed (status {status}).")

    def read_regs(self):
        return [self.read_reg(REG_BASE + i) for i in range(16)]

    def write_regs(self, regs):
        """Write 0x20..0x2F, commit, then verify by reading back."""
        if len(regs) != 16:
            raise CardError("Expected 16 register values.")
        for i, v in enumerate(regs):
            self.write_reg(REG_BASE + i, v)
            time.sleep(WRITE_DELAY)
        self.write_reg(REG_COMMIT, 0x01)
        time.sleep(COMMIT_DELAY)
        back = self.read_regs()
        # the controller may clamp values, so only the core fields must match
        core = slice(1, 12)
        if back[core] != list(regs)[core]:
            raise CardError(f"Read-back mismatch.\n wrote {fmt(regs)}\n  read {fmt(back)}")
        return back


# ------------------------------------------------------------------- helpers
def fmt(regs):
    return " ".join(f"{v:02X}" for v in regs)


def parse_hex_colour(text):
    t = text.strip().lstrip("#")
    if len(t) != 6:
        raise ValueError(f"Colour must be RRGGBB, got {text!r}")
    return int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16)


def name_for(table, value):
    for k, v in table.items():
        if v == value:
            return k
    return f"0x{value:02X}"


def describe(regs):
    return (f"zone={name_for(ZONES, regs[1])}  mode={name_for(MODES, regs[2])}  "
            f"colour1=#{regs[3]:02X}{regs[4]:02X}{regs[5]:02X}  "
            f"colour2=#{regs[6]:02X}{regs[7]:02X}{regs[8]:02X}  "
            f"brightness={regs[9]}  speed={regs[10]}  "
            f"direction={name_for(DIRECTIONS, regs[11])}")


def save(path, regs):
    with open(path, "w") as f:
        json.dump({"saved": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "registers": list(regs)}, f, indent=2)


def load(path):
    with open(path) as f:
        regs = json.load(f)["registers"]
    if len(regs) != 16 or not all(0 <= v <= 255 for v in regs):
        raise CardError(f"{path} doesn't contain 16 valid register values.")
    return regs


def apply(card, zone, mode, c1, c2, brightness, speed, direction):
    current = card.read_regs()
    if not os.path.exists(ORIGINAL_FILE):
        save(ORIGINAL_FILE, current)          # one-time safety copy
    save(LAST_FILE, current)
    regs = list(current)                      # keeps 0x20 and 0x2C-0x2F as-is
    regs[1] = ZONES[zone]
    regs[2] = MODES[mode]
    regs[3:6] = c1
    regs[6:9] = c2
    regs[9] = max(0, min(100, int(brightness)))
    regs[10] = max(0, min(100, int(speed)))
    regs[11] = DIRECTIONS[direction]
    return card.write_regs(regs)


def restore(card, path):
    if not os.path.exists(path):
        raise CardError(f"No backup found at {path}.")
    regs = load(path)
    save(LAST_FILE, card.read_regs())
    return card.write_regs(regs)


# ----------------------------------------------------------------------- GUI
def run_gui(card):
    import tkinter as tk
    from tkinter import colorchooser, messagebox, ttk

    regs = card.read_regs()
    root = tk.Tk()
    root.title("ZOTAC RGB - " + card.name)
    root.resizable(False, False)
    pad = {"padx": 8, "pady": 4}

    zone = tk.StringVar(value="all")
    mode = tk.StringVar(value=name_for(MODES, regs[2]) if regs[2] in MODES.values() else "static")
    c1 = [tuple(regs[3:6])]
    c2 = [tuple(regs[6:9])]
    bright = tk.IntVar(value=regs[9])
    speed = tk.IntVar(value=regs[10])
    direction = tk.StringVar(value=name_for(DIRECTIONS, regs[11]) if regs[11] in DIRECTIONS.values() else "right")
    status = tk.StringVar(value=describe(regs))

    def hexc(c):
        return "#%02X%02X%02X" % c

    frm = ttk.Frame(root, padding=10)
    frm.grid()
    ttk.Label(frm, text="Zone").grid(row=0, column=0, sticky="w", **pad)
    ttk.Combobox(frm, textvariable=zone, values=list(ZONES), state="readonly", width=14).grid(row=0, column=1, **pad)
    ttk.Label(frm, text="Mode").grid(row=1, column=0, sticky="w", **pad)
    ttk.Combobox(frm, textvariable=mode, values=list(MODES), state="readonly", width=14).grid(row=1, column=1, **pad)

    sw1 = tk.Label(frm, width=4, bg=hexc(c1[0]), relief="groove")
    sw2 = tk.Label(frm, width=4, bg=hexc(c2[0]), relief="groove")

    def pick(store, swatch):
        res = colorchooser.askcolor(color=hexc(store[0]), parent=root)
        if res and res[0]:
            store[0] = tuple(int(x) for x in res[0])
            swatch.config(bg=hexc(store[0]))

    ttk.Button(frm, text="Colour 1", command=lambda: pick(c1, sw1)).grid(row=2, column=0, **pad)
    sw1.grid(row=2, column=1, sticky="w", **pad)
    ttk.Button(frm, text="Colour 2", command=lambda: pick(c2, sw2)).grid(row=3, column=0, **pad)
    sw2.grid(row=3, column=1, sticky="w", **pad)

    ttk.Label(frm, text="Brightness").grid(row=4, column=0, sticky="w", **pad)
    tk.Scale(frm, from_=0, to=100, orient="horizontal", variable=bright, length=160).grid(row=4, column=1, **pad)
    ttk.Label(frm, text="Speed").grid(row=5, column=0, sticky="w", **pad)
    tk.Scale(frm, from_=0, to=100, orient="horizontal", variable=speed, length=160).grid(row=5, column=1, **pad)
    ttk.Label(frm, text="Direction").grid(row=6, column=0, sticky="w", **pad)
    ttk.Combobox(frm, textvariable=direction, values=list(DIRECTIONS), state="readonly", width=14).grid(row=6, column=1, **pad)

    def run(action):
        try:
            result = action()
            status.set(describe(result))
        except Exception as e:  # show any hardware error instead of crashing
            messagebox.showerror("ZOTAC RGB", str(e), parent=root)

    btns = ttk.Frame(frm)
    btns.grid(row=7, column=0, columnspan=2, pady=(10, 4))
    ttk.Button(btns, text="Apply", command=lambda: run(lambda: apply(
        card, zone.get(), mode.get(), c1[0], c2[0], bright.get(), speed.get(), direction.get()))).grid(row=0, column=0, padx=4)
    ttk.Button(btns, text="All off", command=lambda: run(lambda: apply(
        card, "all", "static", (0, 0, 0), (0, 0, 0), 0, 0, "right"))).grid(row=0, column=1, padx=4)
    ttk.Button(btns, text="Undo", command=lambda: run(lambda: restore(card, LAST_FILE))).grid(row=0, column=2, padx=4)
    ttk.Button(btns, text="Restore original", command=lambda: run(lambda: restore(card, ORIGINAL_FILE))).grid(row=0, column=3, padx=4)

    ttk.Label(frm, textvariable=status, wraplength=380, foreground="#555").grid(row=8, column=0, columnspan=2, **pad)
    root.mainloop()


# ----------------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description="ZOTAC RTX 5070 Ti RGB control")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status", help="show current lighting registers")
    sub.add_parser("off", help="turn all lights off")
    s = sub.add_parser("set", help="set a lighting effect")
    s.add_argument("--zone", choices=ZONES, default="all")
    s.add_argument("--mode", choices=MODES, default="static")
    s.add_argument("--color", default="FFFFFF", help="colour 1 as RRGGBB")
    s.add_argument("--color2", default="000000", help="colour 2 as RRGGBB")
    s.add_argument("--brightness", type=int, default=100)
    s.add_argument("--speed", type=int, default=20)
    s.add_argument("--direction", choices=DIRECTIONS, default="right")
    r = sub.add_parser("restore", help="restore the original lighting")
    r.add_argument("--last", action="store_true", help="undo only the most recent change")
    args = ap.parse_args()

    try:
        card = ZotacCard()
    except CardError as e:
        if args.cmd is None:
            # GUI launch (e.g. double-clicked .exe with no console): show the error
            try:
                import tkinter as tk
                from tkinter import messagebox
                root = tk.Tk()
                root.withdraw()
                messagebox.showerror("ZOTAC RGB", str(e))
                root.destroy()
            except Exception:
                pass
        sys.exit(str(e))

    try:
        if args.cmd is None:
            run_gui(card)
        elif args.cmd == "status":
            regs = card.read_regs()
            print(card.name)
            print("registers 0x20-0x2F:", fmt(regs))
            print(describe(regs))
        elif args.cmd == "off":
            print(describe(apply(card, "all", "static", (0, 0, 0), (0, 0, 0), 0, 0, "right")))
        elif args.cmd == "set":
            print(describe(apply(card, args.zone, args.mode,
                                 parse_hex_colour(args.color), parse_hex_colour(args.color2),
                                 args.brightness, args.speed, args.direction)))
        elif args.cmd == "restore":
            print(describe(restore(card, LAST_FILE if args.last else ORIGINAL_FILE)))
    except (CardError, ValueError) as e:
        sys.exit(f"Error: {e}")
    finally:
        card.close()


if __name__ == "__main__":
    main()
