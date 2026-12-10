"""
bootforge.lpmeta — Android super.img liblp Metadata Builder & Verifier
======================================================================
Reads and writes Android Dynamic Partitions ``liblp`` geometry (``0x616C4467``)
and metadata headers/tables (``0x414C5030``) with SHA-256 table & header hashes.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from typing import Dict, List, Tuple

LP_GEOM_MAGIC = 0x616C4467
LP_HDR_MAGIC = 0x414C5030
LP_META_MAX_SIZE = 65536


@dataclass
class LpPartition:
    name: str
    size_bytes: int
    group: str = "default"
    attributes: int = 1  # readonly


def build_super_metadata(
    partitions: List[LpPartition],
    *,
    super_size: int = 128 * 1024 * 1024,
    block_size: int = 4096,
    slot_count: int = 2,
) -> bytes:
    """Build Android dynamic partition ``liblp`` primary geometry + metadata zone."""
    # Geometry (52B struct inside 4096B block, stored twice at LBA 8..9 / offset 4096)
    geom = bytearray(52)
    struct.pack_into("<II32sIII", geom, 0, LP_GEOM_MAGIC, 52, b"\x00" * 32, LP_META_MAX_SIZE, slot_count, block_size)
    ghash = hashlib.sha256(bytes(geom)).digest()
    geom[8:40] = ghash
    geom_blk = bytes(geom).ljust(4096, b"\x00")

    # Exact AOSP LpMetadataBlockDevice (64B)
    bdev_name = b"super".ljust(36, b"\x00")
    bdev_tbl = struct.pack("<QIIQ36sI", 2048, 1024 * 1024, 0, super_size, bdev_name, 0)
    assert len(bdev_tbl) == 64

    # Groups table (48B each: char[36] name, u32 flags, u64 max_size)
    group_names = sorted({p.group for p in partitions} or {"default"})
    group_idx = {g: i for i, g in enumerate(group_names)}
    grp_tbl = bytearray()
    for g in group_names:
        grp_tbl.extend(struct.pack("<36sIQ", g.encode("utf-8")[:35].ljust(36, b"\x00"), 0, super_size))

    # Partitions (52B each) & Extents (24B each: u64 num_sectors, u32 target_type, u64 target_data, u32 target_source)
    part_tbl = bytearray()
    ext_tbl = bytearray()
    cur_sector = 2048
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
        ext_tbl.extend(struct.pack("<QIQI", nsecs, 0, cur_sector, 0))
        cur_sector += nsecs

    tables = bytes(part_tbl) + bytes(ext_tbl) + bytes(grp_tbl) + bdev_tbl
    t_hash = hashlib.sha256(tables).digest()

    # Exact AOSP LpMetadataHeader (128B base + 12B flags = 128B in v10.2: let's keep exact offsets!)
    # Offsets: magic(I), maj(H), min(H), hsz(I=128), hhash(32s), tsz(I), thash(32s),
    # part(off,cnt,esz), ext(off,cnt,esz), grp(off,cnt,esz), bdev(off,cnt,esz) = 128 bytes!
    # Check bytes: 4+2+2+4+32+4+32 + 4*(4+4+4) = 80 + 48 = 128 bytes!
    off_part = 0
    off_ext = len(part_tbl)
    off_grp = off_ext + len(ext_tbl)
    off_bdev = off_grp + len(grp_tbl)

    hdr = bytearray(
        struct.pack(
            "<IHHI32sI32s12I",
            LP_HDR_MAGIC, 10, 2, 128, b"\x00" * 32, len(tables), t_hash,
            off_part, len(partitions), 52,
            off_ext, len(partitions), 24,
            off_grp, len(group_names), 48,
            off_bdev, 1, 64,
        )
    )
    assert len(hdr) == 128
    h_hash = hashlib.sha256(bytes(hdr)).digest()
    hdr[12:44] = h_hash

    slot = (bytes(hdr) + tables).ljust(LP_META_MAX_SIZE, b"\x00")
    return (b"\x00" * 4096) + geom_blk + geom_blk + (slot * slot_count)


def parse_super_metadata(data: bytes) -> Dict[str, object]:
    if len(data) < 4096 * 3 + 128:
        raise ValueError("Super metadata zone too small")
    geom = bytearray(data[4096: 4096 + 52])
    magic, gsz, ghash, mmax, nslots, bsz = struct.unpack_from("<II32sIII", geom, 0)
    if magic != LP_GEOM_MAGIC:
        raise ValueError(f"Invalid LP geometry magic 0x{magic:08X}")
    geom[8:40] = b"\x00" * 32
    if hashlib.sha256(bytes(geom)).digest() != ghash:
        raise ValueError("LP geometry SHA-256 mismatch")

    hdr_off = 4096 * 3
    hdr_raw = bytearray(data[hdr_off: hdr_off + 128])
    hm, maj, minv, hsz, hhash, tsz, thash, po, pc, ps, eo, ec, es, go, gc, gs, bo, bc, bs = struct.unpack_from(
        "<IHHI32sI32s12I", hdr_raw, 0
    )
    if hm != LP_HDR_MAGIC:
        raise ValueError(f"Invalid LP metadata magic 0x{hm:08X}")
    hdr_raw[12:44] = b"\x00" * 32
    if hashlib.sha256(bytes(hdr_raw)).digest() != hhash:
        raise ValueError("LP metadata header SHA-256 mismatch")
    tables = data[hdr_off + hsz: hdr_off + hsz + tsz]
    if hashlib.sha256(tables).digest() != thash:
        raise ValueError("LP metadata tables SHA-256 mismatch")

    parts = []
    for i in range(pc):
        pnm, pattr, fext, nexts, grp = struct.unpack_from("<36sIIII", tables, po + i * ps)
        parts.append(pnm.split(b"\x00", 1)[0].decode("utf-8", "replace"))
    return {"version": f"{maj}.{minv}", "slots": nslots, "block_size": bsz, "partitions": parts}
