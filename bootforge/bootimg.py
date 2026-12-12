"""
bootforge.bootimg — Android boot.img (v0..v4) & vendor_boot Parser/Repacker
===========================================================================
Implements the AOSP ``boot_img_hdr`` v0-v4 layouts (1632 / 1648 / 1660 bytes,
1580 / 1584 bytes) and the ``VNDRBOOT`` v3/v4 layout (2112 / 2128 bytes + table
and bootconfig sections), with page-aligned section extraction and repacking.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from typing import Dict

BOOT_MAGIC = b"ANDROID!"
VENDOR_MAGIC = b"VNDRBOOT"

BOOT_HDR_V0 = 1632
BOOT_HDR_V1 = 1648
BOOT_HDR_V2 = 1660
BOOT_HDR_V3 = 1580
BOOT_HDR_V4 = 1584
VENDOR_HDR_V3 = 2112
VENDOR_HDR_V4 = 2128

V3_PAGE_SIZE = 4096
CMDLINE_SIZE = 1536
ARG_SIZE = 512
EXTRA_ARG_SIZE = 1024
VENDOR_CMDLINE_SIZE = 2048

MAX_BOOT_HDR_VERSION = 4
MAX_VENDOR_HDR_VERSION = 4


def _align(size: int, page: int) -> int:
    return ((size + page - 1) // page) * page


def _check_page(page: int) -> int:
    if page < 512 or page > 65536 or (page & (page - 1)):
        raise ValueError(f"Invalid page size {page} (expected a power of two in 512..65536)")
    return page


def _require(data: bytes, offset: int, size: int, what: str) -> None:
    if offset < 0 or size < 0 or offset + size > len(data):
        raise ValueError(f"{what} runs past end of image (offset={offset}, size={size}, file={len(data)})")


def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")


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
    recovery_dtbo: bytes = b""
    signature: bytes = b""
    vendor_ramdisk_table: bytes = b""
    bootconfig: bytes = b""
    dtb_addr: int = 0x01F00000
    kind: str = "boot"
    header_size: int = 0


def _compute_id(img: BootImage) -> bytes:
    h = hashlib.sha1()
    for part in (img.kernel, img.ramdisk, img.second):
        h.update(part)
        h.update(struct.pack("<I", len(part)))
    if img.header_version >= 1:
        h.update(img.recovery_dtbo)
        h.update(struct.pack("<I", len(img.recovery_dtbo)))
    if img.header_version >= 2:
        h.update(img.dtb)
        h.update(struct.pack("<I", len(img.dtb)))
    return h.digest().ljust(32, b"\x00")


def unpack_boot_img(data: bytes) -> BootImage:
    """Parse a ``boot.img`` (v0-v4) or ``vendor_boot.img`` (v3/v4)."""
    if len(data) < 8:
        raise ValueError("Image is too small to hold a boot header magic")
    if data[:8] == VENDOR_MAGIC:
        return _unpack_vendor_boot(data)
    if data[:8] != BOOT_MAGIC:
        raise ValueError("Invalid boot.img magic (expected ANDROID! or VNDRBOOT)")

    if len(data) < 44:
        raise ValueError("Truncated boot.img header")
    hdr_ver_field = struct.unpack_from("<I", data, 40)[0]
    hsize_field = struct.unpack_from("<I", data, 20)[0]
    if hdr_ver_field in (3, 4) and hsize_field in (BOOT_HDR_V3, BOOT_HDR_V4):
        return _unpack_boot_v3_v4(data, hder=hdr_ver_field, hsize=hsize_field)

    if len(data) < BOOT_HDR_V0:
        raise ValueError("Truncated boot.img v0 header (need 1632 B)")
    (ksz, _kaddr, rsz, _raddr, ssz, _saddr, _tags, ps, hver, os_v,
     nm_b, cmd_b, _img_id, xcmd_b) = struct.unpack_from("<10I16s512s32s1024s", data, 8)
    if hver > 2:
        raise ValueError(f"Unsupported boot.img header version {hver}")
    ps = _check_page(ps)
    if hver >= 1:
        if len(data) < BOOT_HDR_V1:
            raise ValueError("Truncated boot.img v1 header")
        rec_sz, _rec_off, hsz = struct.unpack_from("<IQI", data, BOOT_HDR_V0)
        if hsz not in (BOOT_HDR_V1, BOOT_HDR_V2, 0):
            raise ValueError(f"Unexpected boot.img header_size {hsz}")
    else:
        rec_sz = 0
    dtb_sz = 0
    dtb_addr = 0
    if hver >= 2:
        if len(data) < BOOT_HDR_V2:
            raise ValueError("Truncated boot.img v2 header")
        dtb_sz, dtb_addr = struct.unpack_from("<IQ", data, BOOT_HDR_V1 + 4)

    pos = ps
    _require(data, pos, ksz, "boot kernel")
    kernel = data[pos: pos + ksz]
    pos += _align(ksz, ps)
    _require(data, pos, rsz, "boot ramdisk")
    ramdisk = data[pos: pos + rsz]
    pos += _align(rsz, ps)
    second = b""
    if ssz:
        _require(data, pos, ssz, "boot second stage")
        second = data[pos: pos + ssz]
    pos += _align(ssz, ps)
    recovery_dtbo = b""
    if rec_sz:
        _require(data, pos, rec_sz, "boot recovery_dtbo")
        recovery_dtbo = data[pos: pos + rec_sz]
    pos += _align(rec_sz, ps)
    dtb = b""
    if dtb_sz:
        _require(data, pos, dtb_sz, "boot dtb")
        dtb = data[pos: pos + dtb_sz]

    return BootImage(
        header_version=hver,
        page_size=ps,
        cmdline=(_cstr(cmd_b) + _cstr(xcmd_b)),
        name=_cstr(nm_b),
        os_version=os_v,
        kernel=kernel,
        ramdisk=ramdisk,
        second=second,
        dtb=dtb,
        recovery_dtbo=recovery_dtbo,
        dtb_addr=dtb_addr,
        kind="boot",
        header_size=BOOT_HDR_V0 if hver == 0 else (BOOT_HDR_V1 if hver == 1 else BOOT_HDR_V2),
    )


def _unpack_boot_v3_v4(data: bytes, *, hder: int, hsize: int) -> BootImage:
    if len(data) < V3_PAGE_SIZE:
        raise ValueError("Truncated boot.img v3/v4 header page")
    ksz, rsz, os_v, _hsz, _r0, _r1, _r2, _r3, hver, cmd_b = struct.unpack_from("<9I1536s", data, 8)
    if hver != hder:
        raise ValueError(f"boot.img header_version {hver} disagrees with detection ({hder})")
    ps = V3_PAGE_SIZE
    pos = ps
    _require(data, pos, ksz, "boot kernel")
    kernel = data[pos: pos + ksz]
    pos += _align(ksz, ps)
    _require(data, pos, rsz, "boot ramdisk")
    ramdisk = data[pos: pos + rsz]
    pos += _align(rsz, ps)
    signature = b""
    if hver == 4:
        sig_sz = struct.unpack_from("<I", data, BOOT_HDR_V3)[0]
        if sig_sz:
            _require(data, pos, sig_sz, "boot v4 signature")
            signature = data[pos: pos + sig_sz]
    return BootImage(
        header_version=hver,
        page_size=ps,
        cmdline=_cstr(cmd_b),
        os_version=os_v,
        kernel=kernel,
        ramdisk=ramdisk,
        signature=signature,
        kind="boot",
        header_size=hsize,
    )


def _unpack_vendor_boot(data: bytes) -> BootImage:
    if len(data) < VENDOR_HDR_V3:
        raise ValueError("Truncated vendor_boot header (need 2112 B)")
    (hver, ps, _kaddr, _raddr, vram_sz, cmd_b, _tags, nm_b, hsz, dtb_sz, dtb_addr) = struct.unpack_from(
        "<5I2048sI16sIIQ", data, 8
    )
    if hver not in (3, 4):
        raise ValueError(f"Unsupported vendor_boot header version {hver}")
    ps = _check_page(ps)
    expect_hsz = VENDOR_HDR_V4 if hver == 4 else VENDOR_HDR_V3
    if hsz not in (VENDOR_HDR_V3, VENDOR_HDR_V4, 0):
        raise ValueError(f"Unexpected vendor_boot header_size {hsz}")
    hsz = expect_hsz

    ramdisk_off = _align(hsz, ps)
    _require(data, ramdisk_off, vram_sz, "vendor ramdisk")
    ramdisk = data[ramdisk_off: ramdisk_off + vram_sz]
    dtb_off = _align(ramdisk_off + vram_sz, ps)
    dtb = b""
    if dtb_sz:
        _require(data, dtb_off, dtb_sz, "vendor dtb")
        dtb = data[dtb_off: dtb_off + dtb_sz]

    table = b""
    bootconfig = b""
    if hver == 4:
        _require(data, VENDOR_HDR_V3, 16, "vendor_boot v4 extra header fields")
        tbl_sz, tbl_entries, tbl_esz, bc_sz = struct.unpack_from("<IIII", data, VENDOR_HDR_V3)
        if tbl_sz:
            if tbl_esz and tbl_sz != tbl_entries * tbl_esz:
                raise ValueError(
                    f"vendor_ramdisk_table_size {tbl_sz} != {tbl_entries} * entry_size {tbl_esz}"
                )
            tbl_off = _align(dtb_off + dtb_sz, ps)
            _require(data, tbl_off, tbl_sz, "vendor ramdisk table")
            table = data[tbl_off: tbl_off + tbl_sz]
        if bc_sz:
            bc_off = _align(_align(dtb_off + dtb_sz, ps) + len(table), ps)
            _require(data, bc_off, bc_sz, "vendor bootconfig")
            bootconfig = data[bc_off: bc_off + bc_sz]

    return BootImage(
        header_version=hver,
        page_size=ps,
        cmdline=_cstr(cmd_b),
        name=_cstr(nm_b),
        ramdisk=ramdisk,
        dtb=dtb,
        dtb_addr=dtb_addr,
        vendor_ramdisk_table=table,
        bootconfig=bootconfig,
        kind="vendor_boot",
        header_size=hsz,
    )


def pack_boot_img(img: BootImage) -> bytes:
    """Repack a parsed (or newly built) boot/vendor_boot image with page alignment."""
    hver = img.header_version
    if img.kind == "vendor_boot":
        return _pack_vendor_boot(img)

    if not 0 <= hver <= MAX_BOOT_HDR_VERSION:
        raise ValueError(f"Unsupported header version {hver} (expected 0..4)")
    if hver in (0, 1) and img.dtb:
        raise ValueError(f"boot.img v{hver} has no dtb field; use header version 2 or newer")
    if hver == 0 and img.recovery_dtbo:
        raise ValueError("boot.img v0 has no recovery_dtbo field; use header version 1 or newer")

    if hver in (3, 4):
        hsize = BOOT_HDR_V4 if hver == 4 else BOOT_HDR_V3
        hdr = bytearray(_align(hsize, V3_PAGE_SIZE))
        cmd_b = img.cmdline.encode("utf-8")
        if len(cmd_b) > CMDLINE_SIZE - 1:
            raise ValueError(f"cmdline is {len(cmd_b)} B; v3/v4 limit is {CMDLINE_SIZE - 1} B")
        struct.pack_into(
            "<8s9I1536s",
            hdr,
            0,
            BOOT_MAGIC,
            len(img.kernel),
            len(img.ramdisk),
            img.os_version,
            hsize,
            0,
            0,
            0,
            0,
            hver,
            cmd_b.ljust(CMDLINE_SIZE, b"\x00"),
        )
        if hver == 4 and img.signature:
            if len(img.signature) > V3_PAGE_SIZE:
                raise ValueError(f"boot v4 signature is {len(img.signature)} B; max is {V3_PAGE_SIZE} B")
            struct.pack_into("<I", hdr, BOOT_HDR_V3, len(img.signature))
        out = [
            bytes(hdr),
            img.kernel.ljust(_align(len(img.kernel), V3_PAGE_SIZE), b"\x00"),
            img.ramdisk.ljust(_align(len(img.ramdisk), V3_PAGE_SIZE), b"\x00"),
        ]
        if hver == 4 and img.signature:
            out.append(img.signature.ljust(_align(len(img.signature), V3_PAGE_SIZE), b"\x00"))
        return b"".join(out)

    page = _check_page(img.page_size or 4096)
    hsize = (BOOT_HDR_V0, BOOT_HDR_V1, BOOT_HDR_V2)[hver]
    if page < hsize:
        raise ValueError(f"page size {page} is smaller than the v{hver} header ({hsize} B)")

    cmd_full = img.cmdline.encode("utf-8")
    if len(cmd_full) > CMDLINE_SIZE:
        raise ValueError(f"cmdline is {len(cmd_full)} B; v0-v2 limit is {CMDLINE_SIZE} B")
    hdr = bytearray(page)
    struct.pack_into(
        "<8s10I16s512s32s1024s",
        hdr,
        0,
        BOOT_MAGIC,
        len(img.kernel), 0x00008000,
        len(img.ramdisk), 0x01000000,
        len(img.second), 0x00F00000,
        0x00000100, page, hver, img.os_version,
        img.name.encode("utf-8")[:15].ljust(16, b"\x00"),
        cmd_full[:ARG_SIZE].ljust(512, b"\x00"),
        _compute_id(img),
        cmd_full[ARG_SIZE:CMDLINE_SIZE].ljust(1024, b"\x00"),
    )
    if hver >= 1:
        struct.pack_into(
            "<IQI",
            hdr,
            BOOT_HDR_V0,
            len(img.recovery_dtbo),
            0,
            hsize,
        )
    if hver >= 2:
        struct.pack_into("<IQ", hdr, BOOT_HDR_V1 + 4, len(img.dtb), img.dtb_addr)

    out = [
        bytes(hdr),
        img.kernel.ljust(_align(len(img.kernel), page), b"\x00"),
        img.ramdisk.ljust(_align(len(img.ramdisk), page), b"\x00"),
    ]
    if img.second:
        out.append(img.second.ljust(_align(len(img.second), page), b"\x00"))
    if img.recovery_dtbo:
        out.append(img.recovery_dtbo.ljust(_align(len(img.recovery_dtbo), page), b"\x00"))
    if img.dtb:
        out.append(img.dtb.ljust(_align(len(img.dtb), page), b"\x00"))
    return b"".join(out)


def _pack_vendor_boot(img: BootImage) -> bytes:
    hver = img.header_version
    if hver not in (3, 4):
        raise ValueError(f"Unsupported vendor_boot header version {hver} (expected 3 or 4)")
    page = _check_page(img.page_size or 4096)
    hsize = VENDOR_HDR_V4 if hver == 4 else VENDOR_HDR_V3
    table = img.vendor_ramdisk_table or b""
    bootconfig = img.bootconfig or b""
    if hver == 3 and (table or bootconfig):
        raise ValueError("vendor_boot v3 has no ramdisk table or bootconfig; use header version 4")
    if hver == 4 and table and len(table) % 16:
        raise ValueError(f"vendor_ramdisk_table size {len(table)} is not a multiple of 16")

    hdr = bytearray(_align(hsize, page))
    cmd_b = img.cmdline.encode("utf-8")
    if len(cmd_b) > VENDOR_CMDLINE_SIZE - 1:
        raise ValueError(f"vendor cmdline is {len(cmd_b)} B; limit is {VENDOR_CMDLINE_SIZE - 1} B")
    struct.pack_into(
        "<8sIIIII2048sI16sIIQ",
        hdr,
        0,
        VENDOR_MAGIC,
        hver,
        page,
        0x00008000,
        0x01000000,
        len(img.ramdisk),
        cmd_b.ljust(VENDOR_CMDLINE_SIZE, b"\x00"),
        0x00000100,
        img.name.encode("utf-8")[:15].ljust(16, b"\x00"),
        hsize,
        len(img.dtb),
        img.dtb_addr,
    )
    if hver == 4:
        struct.pack_into(
            "<IIII",
            hdr,
            VENDOR_HDR_V3,
            len(table),
            len(table) // 16,
            16 if table else 0,
            len(bootconfig),
        )

    out = [
        bytes(hdr),
        img.ramdisk.ljust(_align(len(img.ramdisk), page), b"\x00"),
        img.dtb.ljust(_align(len(img.dtb), page), b"\x00"),
    ]
    if table:
        out.append(table.ljust(_align(len(table), page), b"\x00"))
    if bootconfig:
        out.append(bootconfig.ljust(_align(len(bootconfig), page), b"\x00"))
    return b"".join(out)


def verify_boot_img(data: bytes) -> Dict[str, object]:
    """Structurally verify a boot/vendor_boot image (magic, header, section bounds)."""
    img = unpack_boot_img(data)
    sections = {
        "kernel": len(img.kernel),
        "ramdisk": len(img.ramdisk),
        "second": len(img.second),
        "dtb": len(img.dtb),
        "recovery_dtbo": len(img.recovery_dtbo),
        "signature": len(img.signature),
        "vendor_ramdisk_table": len(img.vendor_ramdisk_table),
        "bootconfig": len(img.bootconfig),
    }
    if img.kind == "boot" and not img.kernel:
        raise ValueError("boot.img contains an empty kernel")
    if img.kind == "vendor_boot" and not img.ramdisk:
        raise ValueError("vendor_boot.img contains an empty vendor ramdisk")

    expected = _expected_size(img)
    trailing = len(data) - expected
    if trailing < 0:
        raise ValueError(f"Image is truncated: expected >= {expected} B, got {len(data)} B")

    id_matches = None
    if img.kind == "boot" and img.header_version <= 2:
        stored = data[0x240: 0x260]
        id_matches = stored == _compute_id(img)

    return {
        "kind": img.kind,
        "header_version": img.header_version,
        "page_size": img.page_size,
        "header_size": img.header_size,
        "cmdline": img.cmdline,
        "name": img.name,
        "os_version": f"{img.os_version >> 25}.{(img.os_version >> 18) & 0x7F}.{img.os_version & 0x7FFF}",
        "sections": sections,
        "signature_present": bool(img.signature),
        "id_matches": id_matches,
        "trailing_bytes": trailing,
        "total_bytes": len(data),
    }


def _expected_size(img: BootImage) -> int:
    """Size of the image up to the end of the last section (trailing data allowed)."""
    page = V3_PAGE_SIZE if img.header_version in (3, 4) else img.page_size
    size = _align(img.header_size or page, page)
    for part in (img.kernel, img.ramdisk, img.second, img.recovery_dtbo, img.dtb,
                 img.signature, img.vendor_ramdisk_table, img.bootconfig):
        if part:
            size += _align(len(part), page)
    return size


def inspect_boot_img(data: bytes) -> Dict[str, object]:
    return verify_boot_img(data)
