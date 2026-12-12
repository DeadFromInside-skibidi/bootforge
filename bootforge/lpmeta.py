"""
bootforge.lpmeta — Android super.img liblp Metadata Builder & Verifier
======================================================================
Reads and writes Android Dynamic Partitions ``liblp`` geometry (``0x616C4467``)
and metadata headers/tables (``0x414C5030``) with SHA-256 table & header hashes,
builds a complete ``super.img`` from partition payloads, and extracts partitions
from an existing super image.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from typing import Dict, List, Tuple

LP_GEOM_MAGIC = 0x616C4467
LP_HDR_MAGIC = 0x414C5030
LP_META_MAX_SIZE = 65536
LP_METADATA_MAJOR = 10
LP_METADATA_MINOR = 2
LP_HEADER_SIZE = 128
LP_PART_ENTRY = 52
LP_EXTENT_ENTRY = 24
LP_GROUP_ENTRY = 48
LP_BDEV_ENTRY = 64
LP_GEOM_OFFSET = 4096
LP_METADATA_OFFSET = 12288
LP_FIRST_LOGICAL_SECTOR = 2048
LP_METADATA_SLOTS = 2
LP_ALIGNMENT = 1024 * 1024

EXTENT_TYPE_LINEAR = 0
EXTENT_TYPE_ZERO = 1


@dataclass
class LpPartition:
    name: str
    size_bytes: int
    group: str = "default"
    attributes: int = 1  # readonly


def _check_name(value: str, what: str) -> bytes:
    raw = value.encode("utf-8")
    if not raw:
        raise ValueError(f"{what} name must not be empty")
    if len(raw) > 35:
        raise ValueError(f"{what} name {value!r} is longer than the 36-byte liblp limit")
    if b"\x00" in raw:
        raise ValueError(f"{what} name {value!r} contains a NUL byte")
    return raw.ljust(36, b"\x00")


def build_super_metadata(
    partitions: List[LpPartition],
    *,
    super_size: int = 128 * 1024 * 1024,
    block_size: int = 4096,
    slot_count: int = 2,
) -> bytes:
    """Build Android dynamic partition ``liblp`` primary geometry + metadata zone."""
    if block_size < 512 or block_size > 1048576 or (block_size & (block_size - 1)):
        raise ValueError(f"Invalid liblp block_size {block_size}")
    if slot_count not in (2, 3):
        raise ValueError(f"liblp slot_count must be 2 or 3, got {slot_count}")
    if super_size <= 0 or super_size % 512:
        raise ValueError(f"super_size must be a positive multiple of 512, got {super_size}")
    if not partitions:
        raise ValueError("super metadata needs at least one partition")

    seen = set()
    for p in partitions:
        if not p.name or p.name in seen:
            raise ValueError(f"Duplicate or empty partition name {p.name!r}")
        seen.add(p.name)
        if p.size_bytes <= 0:
            raise ValueError(f"Partition {p.name!r} has a non-positive size")
        _check_name(p.name, "Partition")
        _check_name(p.group, "Group")

    # Geometry (52B struct, stored twice at 4096 and 8192)
    geom = bytearray(52)
    struct.pack_into(
        "<II32sIII", geom, 0, LP_GEOM_MAGIC, 52, b"\x00" * 32, LP_META_MAX_SIZE, slot_count, block_size
    )
    geom[8:40] = hashlib.sha256(bytes(geom)).digest()
    geom_blk = bytes(geom).ljust(4096, b"\x00")

    # LpMetadataBlockDevice (64B)
    bdev_name = b"super".ljust(36, b"\x00")
    bdev_tbl = struct.pack("<QIIQ36sI", LP_FIRST_LOGICAL_SECTOR, LP_ALIGNMENT, 0, super_size, bdev_name, 0)
    assert len(bdev_tbl) == LP_BDEV_ENTRY

    # Groups table (48B each)
    group_names = sorted({p.group for p in partitions})
    group_idx = {g: i for i, g in enumerate(group_names)}
    grp_tbl = bytearray()
    for g in group_names:
        grp_tbl.extend(struct.pack("<36sIQ", g.encode("utf-8")[:35].ljust(36, b"\x00"), 0, super_size))

    # Partitions (52B) & Extents (24B)
    part_tbl = bytearray()
    ext_tbl = bytearray()
    cur_sector = LP_FIRST_LOGICAL_SECTOR
    for idx, p in enumerate(partitions):
        nsecs = (p.size_bytes + 511) // 512
        part_tbl.extend(
            struct.pack(
                "<36sIIII",
                p.name.encode("utf-8")[:35].ljust(36, b"\x00"),
                p.attributes,
                idx,
                1,
                group_idx[p.group],
            )
        )
        ext_tbl.extend(struct.pack("<QIQI", nsecs, EXTENT_TYPE_LINEAR, cur_sector, 0))
        cur_sector += nsecs
    data_end = cur_sector * 512
    if data_end > super_size:
        raise ValueError(
            f"Partitions need {data_end:,} B but super_size is only {super_size:,} B"
        )

    tables = bytes(part_tbl) + bytes(ext_tbl) + bytes(grp_tbl) + bdev_tbl
    t_hash = hashlib.sha256(tables).digest()

    off_part = 0
    off_ext = len(part_tbl)
    off_grp = off_ext + len(ext_tbl)
    off_bdev = off_grp + len(grp_tbl)

    hdr = bytearray(
        struct.pack(
            "<IHHI32sI32s12I",
            LP_HDR_MAGIC, LP_METADATA_MAJOR, LP_METADATA_MINOR, LP_HEADER_SIZE,
            b"\x00" * 32, len(tables), t_hash,
            off_part, len(partitions), LP_PART_ENTRY,
            off_ext, len(partitions), LP_EXTENT_ENTRY,
            off_grp, len(group_names), LP_GROUP_ENTRY,
            off_bdev, 1, LP_BDEV_ENTRY,
        )
    )
    assert len(hdr) == LP_HEADER_SIZE
    hdr[12:44] = hashlib.sha256(bytes(hdr)).digest()

    slot = (bytes(hdr) + tables).ljust(LP_META_MAX_SIZE, b"\x00")
    return (b"\x00" * LP_GEOM_OFFSET) + geom_blk + geom_blk + (slot * slot_count)


def build_super_image(
    partitions: List[Tuple[str, bytes]],
    *,
    block_size: int = 4096,
    group: str = "default",
    slot_count: int = 2,
    super_size: int | None = None,
) -> bytes:
    """Build a complete flashable ``super.img`` (metadata + payloads)."""
    if not partitions:
        raise ValueError("super.img needs at least one partition")
    aligned: List[Tuple[str, bytes, int]] = []
    for name, blob in partitions:
        if not blob:
            raise ValueError(f"Partition {name!r} has an empty payload")
        size = ((len(blob) + block_size - 1) // block_size) * block_size
        aligned.append((name, blob, size))
    data_end = LP_FIRST_LOGICAL_SECTOR * 512 + sum(size for _, _, size in aligned)
    meta_end = LP_METADATA_OFFSET + LP_META_MAX_SIZE * slot_count
    total = max(super_size or 0, data_end, meta_end)
    total = ((total + LP_ALIGNMENT - 1) // LP_ALIGNMENT) * LP_ALIGNMENT

    parts = [LpPartition(name, size, group=group) for name, _, size in aligned]
    meta = build_super_metadata(parts, super_size=total, block_size=block_size, slot_count=slot_count)
    img = bytearray(total)
    img[: len(meta)] = meta
    pos = LP_FIRST_LOGICAL_SECTOR * 512
    for _name, blob, size in aligned:
        img[pos: pos + len(blob)] = blob
        pos += size
    return bytes(img)


def _parse_metadata_slot(data: bytes, offset: int, *, slot: int) -> Dict[str, object]:
    if offset + LP_HEADER_SIZE > len(data):
        raise ValueError(f"Metadata slot {slot} header runs past end of image")
    fields = struct.unpack_from("<IHHI32sI32s12I", data, offset)
    (magic, maj, minv, hsz, hhash, tsz, thash,
     po, pc, psz, eo, ec, esz, go, gc, gsz, bo, bc, bdev_esz) = fields
    if magic != LP_HDR_MAGIC:
        raise ValueError(f"Invalid liblp metadata magic 0x{magic:08X} in slot {slot}")
    if not 128 <= hsz <= 4096:
        raise ValueError(f"Invalid liblp header_size {hsz} in slot {slot}")
    if offset + hsz > len(data):
        raise ValueError(f"Metadata slot {slot} header_size runs past end of image")
    hdr_raw = bytearray(data[offset: offset + hsz])
    hdr_raw[12:44] = b"\x00" * 32
    if hashlib.sha256(bytes(hdr_raw)).digest() != hhash:
        raise ValueError(f"LP metadata header SHA-256 mismatch in slot {slot}")
    tables_start = offset + hsz
    if tables_start + tsz > len(data):
        raise ValueError(f"Metadata slot {slot} tables run past end of image")
    tables = data[tables_start: tables_start + tsz]
    if hashlib.sha256(tables).digest() != thash:
        raise ValueError(f"LP metadata tables SHA-256 mismatch in slot {slot}")

    def table(off: int, count: int, entry: int, what: str) -> bytes:
        if count and (entry == 0 or off + count * entry > len(tables)):
            raise ValueError(f"liblp {what} table (off={off}, count={count}, entry={entry}) overruns metadata")
        return tables[off: off + count * entry]

    group_raw = table(go, gc, gsz, "group")
    groups = []
    for i in range(gc):
        gname, gflags, gmax = struct.unpack_from("<36sIQ", group_raw, i * gsz)
        groups.append(
            {"name": gname.split(b"\x00", 1)[0].decode("utf-8", "replace"),
             "flags": gflags, "maximum_size": gmax}
        )

    part_raw = table(po, pc, psz, "partition")
    ext_raw = table(eo, ec, esz, "extent")
    bdev_raw = table(bo, bc, bdev_esz, "block device")

    parts = []
    used: List[Tuple[int, int, str]] = []
    for i in range(pc):
        pname, pattr, first_ext, nexts, grp = struct.unpack_from("<36sIIII", part_raw, i * psz)
        name = pname.split(b"\x00", 1)[0].decode("utf-8", "replace")
        if grp >= len(groups):
            raise ValueError(f"Partition {name!r} references missing group index {grp}")
        if nexts and first_ext + nexts > ec:
            raise ValueError(f"Partition {name!r} extents run past the extent table")
        sectors = 0
        for e in range(nexts):
            nsecs, etype, target, _source = struct.unpack_from("<QIQI", ext_raw, (first_ext + e) * esz)
            if etype == EXTENT_TYPE_ZERO:
                sectors += nsecs
                continue
            if etype != EXTENT_TYPE_LINEAR:
                raise ValueError(f"Partition {name!r} uses unsupported extent type {etype}")
            used.append((target, nsecs, name))
            sectors += nsecs
        parts.append(
            {
                "name": name,
                "size_bytes": sectors * 512,
                "group": groups[grp]["name"] if groups else "",
                "attributes": pattr,
                "readonly": bool(pattr & 1),
                "first_extent_index": first_ext,
                "num_extents": nexts,
            }
        )

    used.sort()
    for (s1, n1, p1), (s2, _n2, p2) in zip(used, used[1:]):
        if s1 + n1 > s2:
            raise ValueError(f"Partition extents overlap: {p1!r} and {p2!r}")

    devices = []
    for i in range(bc):
        dname, align, align_off, dsize, part_name_b, dflags = struct.unpack_from(
            "<QIIQ36sI", bdev_raw, i * bdev_esz
        )
        devices.append(
            {"name": part_name_b.split(b"\x00", 1)[0].decode("utf-8", "replace"),
             "first_logical_sector": dname, "size_bytes": dsize,
             "alignment": align, "alignment_offset": align_off, "flags": dflags}
        )
        if used:
            max_end = max(s + n for s, n, _ in used)
            if max_end * 512 > dsize:
                raise ValueError(
                    f"Partition extents end at {max_end * 512:,} B but block device {devices[-1]['name']!r} "
                    f"is only {dsize:,} B"
                )

    return {
        "version": f"{maj}.{minv}",
        "slot": slot,
        "partitions": parts,
        "groups": groups,
        "block_devices": devices,
        "extents": [{"start_sector": s, "num_sectors": n, "partition": p} for s, n, p in used],
    }


def parse_super_metadata(data: bytes) -> Dict[str, object]:
    """Parse and verify the liblp geometry + metadata (slot 0, and slot 1 when present)."""
    if len(data) < LP_GEOM_OFFSET + 52:
        raise ValueError("Super image is too small to hold liblp geometry")
    for off in (LP_GEOM_OFFSET, LP_GEOM_OFFSET + 4096):
        geom = bytearray(data[off: off + 52])
        if len(geom) < 52:
            raise ValueError(f"Truncated liblp geometry block at 0x{off:X}")
        magic, gsz, ghash, g_mmax, g_slots, g_bsz = struct.unpack_from("<II32sIII", geom, 0)
        if magic != LP_GEOM_MAGIC:
            raise ValueError(f"Invalid liblp geometry magic 0x{magic:08X} at 0x{off:X}")
        if gsz != 52:
            raise ValueError(f"Unexpected liblp geometry struct_size {gsz}")
        geom[8:40] = b"\x00" * 32
        if hashlib.sha256(bytes(geom)).digest() != ghash:
            raise ValueError(f"liblp geometry SHA-256 mismatch at 0x{off:X}")
        if g_mmax != LP_META_MAX_SIZE:
            raise ValueError(f"Unexpected liblp metadata_max_size {g_mmax}")
        if g_slots not in (2, 3):
            raise ValueError(f"Unexpected liblp metadata_slot_count {g_slots}")

    info = _parse_metadata_slot(data, LP_METADATA_OFFSET, slot=0)
    backup_info = None
    backup_off = LP_METADATA_OFFSET + LP_META_MAX_SIZE
    if backup_off + LP_HEADER_SIZE <= len(data):
        backup_info = _parse_metadata_slot(data, backup_off, slot=1)
        if backup_info["partitions"] != info["partitions"]:
            raise ValueError("liblp backup metadata slot differs from slot 0")
    info["slots"] = g_slots
    info["block_size"] = g_bsz
    info["metadata_max_size"] = g_mmax
    info["backup_slot_ok"] = backup_info is not None
    info["partitions"] = [p["name"] for p in info["partitions"]]
    return info


def verify_super_image(data: bytes, *, require_backup: bool = True) -> Dict[str, object]:
    """Verify a full super image: geometry, both metadata slots, extents and payload bounds."""
    if len(data) < LP_METADATA_OFFSET + LP_HEADER_SIZE:
        raise ValueError("Super image is too small to hold liblp metadata")
    info = parse_super_metadata(data)
    if require_backup and not info["backup_slot_ok"]:
        raise ValueError("super image has no backup liblp metadata slot")
    max_end = 0
    if info["extents"]:
        max_end = max(e["start_sector"] + e["num_sectors"] for e in info["extents"])
    if max_end * 512 > len(data):
        raise ValueError(
            f"Partition extents end at {max_end * 512:,} B but the image is only {len(data):,} B"
        )
    return {
        "version": info["version"],
        "slots": info["slots"],
        "block_size": info["block_size"],
        "partitions": info["partitions"],
        "groups": [g["name"] for g in info["groups"]],
        "block_devices": info["block_devices"],
        "total_bytes": len(data),
        "data_end_bytes": max_end * 512,
        "backup_slot_ok": info["backup_slot_ok"],
    }


def extract_super_partition(data: bytes, name: str) -> bytes:
    """Extract one partition's bytes from a full super image."""
    info = _parse_metadata_slot(data, LP_METADATA_OFFSET, slot=0)
    match = [p for p in info["partitions"] if p["name"] == name]
    if not match:
        available = ", ".join(p["name"] for p in info["partitions"])
        raise ValueError(f"Partition {name!r} not found (available: {available})")
    part = match[0]
    first_ext = part["first_extent_index"]
    # Extent table bytes were validated by the slot parser; re-read them for slicing.
    fields = struct.unpack_from("<IHHI32sI32s12I", data, LP_METADATA_OFFSET)
    hsz, tsz = fields[3], fields[5]
    eo, ec, esz = fields[10], fields[11], fields[12]
    tables = data[LP_METADATA_OFFSET + hsz: LP_METADATA_OFFSET + hsz + tsz]
    if first_ext + part["num_extents"] > ec:
        raise ValueError(f"Partition {name!r} extents are out of range")
    out = bytearray()
    for e in range(part["num_extents"]):
        nsecs, etype, target, _src = struct.unpack_from("<QIQI", tables, eo + (first_ext + e) * esz)
        if etype == EXTENT_TYPE_ZERO:
            out.extend(b"\x00" * (nsecs * 512))
            continue
        start = target * 512
        if start + nsecs * 512 > len(data):
            raise ValueError(f"Extent for {name!r} runs past end of super image")
        out.extend(data[start: start + nsecs * 512])
    return bytes(out)
