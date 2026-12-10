"""
bootforge.sparse — Android Sparse Image (0xED26FF3A) Codec (img2simg / simg2img)
===============================================================================
"""

from __future__ import annotations

import struct
import zlib
from typing import List

SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
CHUNK_CRC32 = 0xCAC4


def raw_to_sparse(raw: bytes, block_size: int = 4096, include_crc: bool = True) -> bytes:
    """Convert raw partition bytes into an Android sparse image."""
    if len(raw) % block_size != 0:
        raw = raw + b"\x00" * ((-len(raw)) % block_size)
    total_blks = len(raw) // block_size
    chunks: List[bytes] = []

    i = 0
    while i < total_blks:
        blk = raw[i * block_size: (i + 1) * block_size]
        first4 = blk[:4]
        if first4 * (block_size // 4) == blk:
            fill_val = struct.unpack("<I", first4)[0]
            j = i + 1
            while j < total_blks and raw[j * block_size: (j + 1) * block_size] == blk:
                j += 1
            cnt = j - i
            if fill_val == 0:
                chunks.append(struct.pack("<HHII", CHUNK_DONT_CARE, 0, cnt, 12))
            else:
                chunks.append(struct.pack("<HHIII", CHUNK_FILL, 0, cnt, 16, fill_val))
            i = j
        else:
            j = i + 1
            while j < total_blks:
                nb = raw[j * block_size: (j + 1) * block_size]
                if nb[:4] * (block_size // 4) == nb:
                    break
                j += 1
            cnt = j - i
            payload = raw[i * block_size: j * block_size]
            chunks.append(struct.pack("<HHII", CHUNK_RAW, 0, cnt, 12 + len(payload)) + payload)
            i = j

    if include_crc:
        csum = zlib.crc32(raw) & 0xFFFFFFFF
        chunks.append(struct.pack("<HHIII", CHUNK_CRC32, 0, 0, 16, csum))

    hdr = struct.pack("<IHHHHIIII", SPARSE_MAGIC, 1, 0, 28, 12, block_size, total_blks, len(chunks), 0)
    return hdr + b"".join(chunks)


def sparse_to_raw(data: bytes) -> bytes:
    """Decode an Android sparse image back into raw bytes & check optional CRC32."""
    if len(data) < 28:
        raise ValueError("Truncated sparse image header")
    mag, maj, minv, fhsz, chsz, bsz, tot_blks, tot_chunks, _csum = struct.unpack_from("<IHHHHIIII", data, 0)
    if mag != SPARSE_MAGIC or maj != 1:
        raise ValueError(f"Invalid sparse magic/version: 0x{mag:08X} {maj}.{minv}")
    pos = fhsz
    out = bytearray()
    for _ in range(tot_chunks):
        ctype, _res, cblks, ctot = struct.unpack_from("<HHII", data, pos)
        payload = data[pos + chsz: pos + ctot]
        pos += ctot
        if ctype == CHUNK_RAW:
            out.extend(payload)
        elif ctype == CHUNK_FILL:
            pat = payload[:4]
            out.extend(pat * ((cblks * bsz) // 4))
        elif ctype == CHUNK_DONT_CARE:
            out.extend(b"\x00" * (cblks * bsz))
        elif ctype == CHUNK_CRC32:
            expected = struct.unpack_from("<I", payload, 0)[0]
            actual = zlib.crc32(out) & 0xFFFFFFFF
            if actual != expected:
                raise ValueError(f"Sparse CRC32 mismatch: expected 0x{expected:08X}, got 0x{actual:08X}")
        else:
            raise ValueError(f"Unknown sparse chunk type 0x{ctype:04X}")
    if len(out) != tot_blks * bsz:
        raise ValueError(f"Decoded size {len(out)} != expected {tot_blks * bsz}")
    return bytes(out)
