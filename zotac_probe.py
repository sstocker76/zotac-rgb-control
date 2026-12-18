# SPDX-License-Identifier: GPL-2.0-or-later
"""
zotac_probe.py - READ-ONLY probe for the ZOTAC RTX 50-series RGB controller.

Target: ZOTAC GAMING GeForce RTX 5070 Ti AMP Extreme INFINITY
        PCI 10DE:2C05, subsystem 19DA:2762

What it does:
  1. Loads the NVIDIA driver's NvAPI (nvapi64.dll) and finds your GPU.
  2. Checks the PCI IDs match the card above (stops if they don't).
  3. Does a raw I2C *read* at address 0x4B (and 0x4A for comparison)
     and prints what comes back, looking for an ASCII version string.
  4. Optionally (--regs) reads the lighting registers 0x20-0x2F at 0x4B.

It never calls NvAPI_I2CWriteEx. Nothing on the card is changed.

Run on the gaming PC (Windows, 64-bit Python 3.9+), with FireStorm,
OpenRGB, iCUE etc. closed:
    python zotac_probe.py
    python zotac_probe.py --regs
"""

import argparse
import ctypes
import sys
from ctypes import (POINTER, Structure, byref, c_int32, c_uint8, c_uint32,
                    c_void_p, create_string_buffer)

# ---- NvAPI function IDs (resolved via nvapi_QueryInterface) ----
ID_Initialize            = 0x0150E828
ID_Unload                = 0xD22BDD7E
ID_EnumPhysicalGPUs      = 0xE5AC921F
ID_GPU_GetFullName       = 0xCEEE8E9F
ID_GPU_GetPCIIdentifiers = 0x2DDFB66E
ID_I2CReadEx             = 0x4D7B0709

NVAPI_OK = 0
NVAPI_MAX_PHYSICAL_GPUS = 64
NVAPI_I2C_SPEED_DEPRECATED = 0xFFFF
NVAPI_I2C_SPEED_DEFAULT = 0

EXPECTED_DEVICE = 0x2C0510DE      # device 2C05, vendor 10DE (NVIDIA)
EXPECTED_SUBSYS = 0x276219DA      # subsystem 2762, vendor 19DA (ZOTAC)

PRIMARY_ADDR = 0x4B               # ZOTAC Blackwell controller (community driver)
COMPARE_ADDR = 0x4A               # address used by older ZOTAC cards
BLOCK_MAX = 32


class NV_I2C_INFO_V3(Structure):
    _fields_ = [
        ("version",          c_uint32),
        ("displayMask",      c_uint32),
        ("bIsDDCPort",       c_uint8),
        ("i2cDevAddress",    c_uint8),
        ("pbI2cRegAddress",  POINTER(c_uint8)),
        ("regAddrSize",      c_uint32),
        ("pbData",           POINTER(c_uint8)),
        ("cbSize",           c_uint32),
        ("i2cSpeed",         c_uint32),
        ("i2cSpeedKhz",      c_uint32),
        ("portId",           c_uint8),
        ("bIsPortIdSet",     c_uint32),
    ]


def load_nvapi():
    if sys.platform != "win32":
        sys.exit("This script must run on Windows with the NVIDIA driver installed.")
    if ctypes.sizeof(c_void_p) != 8:
        sys.exit("Please use 64-bit Python.")
    try:
        dll = ctypes.WinDLL("nvapi64.dll")
    except OSError:
        sys.exit("Could not load nvapi64.dll - is the NVIDIA driver installed?")
    qi = dll.nvapi_QueryInterface
    qi.restype = c_void_p
    qi.argtypes = [c_uint32]

    def fn(func_id, *argtypes):
        ptr = qi(func_id)
        if not ptr:
            sys.exit(f"NvAPI function 0x{func_id:08X} not available in this driver.")
        proto = ctypes.CFUNCTYPE(c_int32, *argtypes)
        return proto(ptr)

    return fn


def check(status, what):
    if status != NVAPI_OK:
        print(f"  {what} failed (NvAPI status {status})")
        return False
    return True


def i2c_read(read_ex, gpu, addr7, length, reg=None):
    """Raw I2C read. With reg=None no register byte is sent at all."""
    data = (c_uint8 * length)()
    info = NV_I2C_INFO_V3()
    info.version = ctypes.sizeof(NV_I2C_INFO_V3) | (3 << 16)
    info.displayMask = 0
    info.bIsDDCPort = 0
    info.i2cDevAddress = (addr7 << 1) & 0xFF   # NvAPI expects the 8-bit form
    if reg is None:
        info.pbI2cRegAddress = None
        info.regAddrSize = 0
    else:
        reg_buf = (c_uint8 * 1)(reg)
        info.pbI2cRegAddress = ctypes.cast(reg_buf, POINTER(c_uint8))
        info.regAddrSize = 1
    info.pbData = ctypes.cast(data, POINTER(c_uint8))
    info.cbSize = length
    info.i2cSpeed = NVAPI_I2C_SPEED_DEPRECATED
    info.i2cSpeedKhz = NVAPI_I2C_SPEED_DEFAULT
    info.portId = 1
    info.bIsPortIdSet = 1
    unknown = c_uint32(0)
    status = read_ex(gpu, byref(info), byref(unknown))
    return status, bytes(data)


def describe(buf):
    hexs = " ".join(f"{b:02X}" for b in buf)
    text = buf.split(b"\x00", 1)[0]
    printable = text and all(32 <= b < 127 for b in text)
    return hexs, (text.decode("ascii") if printable else None)


def main():
    ap = argparse.ArgumentParser(description="Read-only ZOTAC RGB controller probe")
    ap.add_argument("--regs", action="store_true",
                    help="also read lighting registers 0x20-0x2F at 0x4B")
    args = ap.parse_args()

    fn = load_nvapi()
    initialize = fn(ID_Initialize)
    unload = fn(ID_Unload)
    enum_gpus = fn(ID_EnumPhysicalGPUs, POINTER(c_void_p), POINTER(c_uint32))
    get_name = fn(ID_GPU_GetFullName, c_void_p, ctypes.c_char_p)
    get_pci = fn(ID_GPU_GetPCIIdentifiers, c_void_p, POINTER(c_uint32),
                 POINTER(c_uint32), POINTER(c_uint32), POINTER(c_uint32))
    read_ex = fn(ID_I2CReadEx, c_void_p, POINTER(NV_I2C_INFO_V3), POINTER(c_uint32))

    if not check(initialize(), "NvAPI_Initialize"):
        sys.exit(1)

    try:
        handles = (c_void_p * NVAPI_MAX_PHYSICAL_GPUS)()
        count = c_uint32(0)
        if not check(enum_gpus(handles, byref(count)), "EnumPhysicalGPUs"):
            sys.exit(1)

        target = None
        for i in range(count.value):
            name = create_string_buffer(64)
            get_name(handles[i], name)
            dev, sub, rev, ext = c_uint32(), c_uint32(), c_uint32(), c_uint32()
            get_pci(handles[i], byref(dev), byref(sub), byref(rev), byref(ext))
            print(f"GPU {i}: {name.value.decode(errors='replace')}  "
                  f"device={dev.value:08X} subsystem={sub.value:08X}")
            if dev.value == EXPECTED_DEVICE and sub.value == EXPECTED_SUBSYS:
                target = handles[i]

        if target is None:
            sys.exit("\nNo GPU with 10DE:2C05 / 19DA:2762 found - stopping without probing.")

        print("\nTarget card found. Read-only probing (no writes)...\n")

        for addr in (PRIMARY_ADDR, COMPARE_ADDR):
            status, buf = i2c_read(read_ex, target, addr, BLOCK_MAX)
            if status != NVAPI_OK:
                print(f"0x{addr:02X}: no response (NvAPI status {status})")
                continue
            hexs, text = describe(buf)
            print(f"0x{addr:02X}: {hexs}")
            print(f"       version string: {text!r}" if text
                  else "       (no ASCII version string)")

        if args.regs:
            print(f"\nLighting registers at 0x{PRIMARY_ADDR:02X}:")
            names = ["FIXED", "ZONE", "MODE", "R1", "G1", "B1", "R2", "G2", "B2",
                     "BRIGHT", "SPEED", "DIR", "RES", "RES", "RES", "RES"]
            for off, label in enumerate(names):
                reg = 0x20 + off
                status, buf = i2c_read(read_ex, target, PRIMARY_ADDR, 1, reg=reg)
                val = f"0x{buf[0]:02X} ({buf[0]})" if status == NVAPI_OK else f"error {status}"
                print(f"  0x{reg:02X} {label:<6} {val}")
    finally:
        unload()

    print("\nDone. Nothing was written to the card.")


if __name__ == "__main__":
    main()
