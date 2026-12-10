"""
bootforge.bootimg — Android boot.img (v0..v4) & vendor_boot Parser/Repacker
===========================================================================
"""

from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass
from typing import Dict, Optional

BOOT_MAGIC = b"ANDROID!"
VENDOR_MAGIC = b"VNDRBOOT"


def _align(sz: int, page: int) -> int:
    return ((sz + page - 1) // page) * page


@dataclass
class BootImage:
    header_version: int
    page_size: int
    cmdline: str = ""
    name: str = ""
    os_version: int = 0
    kernel: bytes = b""
    ramdisk: bytes = b""
    second: bytes = b""
    dtb: bytes = b""


def unpack_boot_img(data: bytes) -> BootImage:
    if data[:8] == VENDOR_MAGIC:
        hver, ps, kaddr, raddr, vram_sz, cmd_b, tags, nm_b, hsz, dtb_sz, dtb_addr = struct.unpack_from(
            "<IIIIII2048sI16sIIQ", data, 8
        )
        pos = _align(max(2112, hsz), ps)
        ramdisk = data[pos: pos + vram_sz]
        pos += _align(vram_sz, ps)
        dtb = data[pos: pos + dtb_sz] if dtb_sz else b""
        return BootImage(
            header_version=hver,
            page_size=ps,
            cmdline=cmd_b.split(b"\x00", 1)[0].decode("utf-8", "replace"),
            name=nm_b.split(b"\x00", 1)[0].decode("utf-8", "replace"),
            ramdisk=ramdisk,
            dtb=dtb,
        )

    if data[:8] != BOOT_MAGIC:
        raise ValueError("Invalid boot.img magic (expected ANDROID! or VNDRBOOT)")

    # Detect v3/v4 vs v0..v2: in v3/v4 offset 40 is header_version (3 or 4)
    cand_v34 = struct.unpack_from("<I", data, 40)[0]
    cand_hsz = struct.unpack_from("<I", data, 20)[0]
    if cand_v34 in (3, 4) and cand_hsz in (1580, 1584):
        ksz, rsz, os_v, _hsz, _, _, _, _, hver, cmd_b = struct.unpack_from("<9I1536s", data, 8)
        ps = 4096
        pos = ps
        kernel = data[pos: pos + ksz]
        pos += _align(ksz, ps)
        ramdisk = data[pos: pos + rsz]
        return BootImage(
            header_version=hver,
            page_size=ps,
            cmdline=cmd_b.split(b"\x00", 1)[0].decode("utf-8", "replace"),
            os_version=os_v,
            kernel=kernel,
            ramdisk=ramdisk,
        )

    ksz, kaddr, rsz, raddr, ssz, saddr, tags, ps, hver, os_v, nm_b, cmd_b, _id, xcmd_b = struct.unpack_from(
        "<10I16s512s32s1024s", data, 8
    )
    dtb_sz = 0
    if hver >= 2 and 1660 <= len(data):
        rec_sz, _rec_off, _hsz, dtb_sz, _dtb_addr = struct.unpack_from("<IQIIQ", data, 1632)
        _ = rec_sz
    elif hver == 1:
        pass
    pos = ps
    kernel = data[pos: pos + ksz]
    pos += _align(ksz, ps)
    ramdisk = data[pos: pos + rsz]
    pos += _align(rsz, ps)
    second = data[pos: pos + ssz] if ssz else b""
    pos += _align(ssz, ps)
    if hver >= 1:
        rec_sz = struct.unpack_from("<I", data, 1632)[0]
        pos += _align(rec_sz, ps)
    dtb = data[pos: pos + dtb_sz] if dtb_sz else b""
    full_cmd = (cmd_b.split(b"\x00", 1)[0] + xcmd_b.split(b"\x00", 1)[0]).decode("utf-8", "replace")
    return BootImage(
        header_version=hver,
        page_size=ps,
        cmdline=full_cmd,
        name=nm_b.split(b"\x00", 1)[0].decode("utf-8", "replace"),
        os_version=os_v,
        kernel=kernel,
        ramdisk=ramdisk,
        second=second,
        dtb=dtb,
    )


def pack_boot_img(img: BootImage) -> bytes:
    ps = img.page_size or 4096
    if img.header_version in (3, 4):
        hdr = bytearray(4096)
        cmd_b = img.cmdline.encode("utf-8")[:1535].ljust(1536, b"\x00")
        hsz = 1584 if img.header_version == 4 else 1580
        struct.pack_into("<8s9I1536s", hdr, 0, BOOT_MAGIC, len(img.kernel), len(img.ramdisk), img.os_version, hsz, 0, 0, 0, 0, img.header_version, cmd_b)
        parts = [bytes(hdr), img.kernel.ljust(_align(len(img.kernel), 4096), b"\x00"), img.ramdisk.ljust(_align(len(img.ramdisk), 4096), b"\x00")]
        return b"".join(parts)

    hdr = bytearray(ps)
    h = hashlib.sha1()
    for part in (img.kernel, img.ramdisk, img.second, img.dtb):
        h.update(part)
        h.update(struct.pack("<I", len(part)))
    img_id = h.digest().ljust(32, b"\x00")
    cmd_full = img.cmdline.encode("utf-8")
    cmd_b = cmd_full[:511].ljust(512, b"\x00")
    xcmd_b = cmd_full[511:1534].ljust(1024, b"\x00")
    nm_b = img.name.encode("utf-8")[:15].ljust(16, b"\x00")
    struct.pack_into(
        "<8s10I16s512s32s1024s",
        hdr, 0,
        BOOT_MAGIC,
        len(img.kernel), 0x00008000,
        len(img.ramdisk), 0x01000000,
        len(img.second), 0x00F00000,
        0x00000100, ps, img.header_version, img.os_version,
        nm_b, cmd_b, img_id, xcmd_b,
    )
    if img.header_version >= 2:
        struct.pack_into("<IQIIQ", hdr, 1632, 0, 0, 1660, len(img.dtb), 0x01F00000)
    out = [bytes(hdr), img.kernel.ljust(_align(len(img.kernel), ps), b"\x00"), img.ramdisk.ljust(_align(len(img.ramdisk), ps), b"\x00")]
    if img.second:
        out.append(img.second.ljust(_align(len(img.second), ps), b"\x00"))
    if img.dtb:
        out.append(img.dtb.ljust(_align(len(img.dtb), ps), b"\x00"))
    return b"".join(out)
