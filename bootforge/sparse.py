"""
bootforge.sparse — Android Sparse Image (0xED26FF3A) Codec (img2simg / simg2img)
===============================================================================
Encodes/decodes ``CHUNK_TYPE_RAW``/``FILL``/``DONT_CARE``/``CRC32`` chunks with
strict bounds checks, plus streaming variants so multi-GB ``super.img`` files
never need to fit in RAM.
"""

from __future__ import annotations

import struct
import zlib
from typing import BinaryIO, Dict, List, Optional

SPARSE_MAGIC = 0xED26FF3A
SPARSE_HEADER_SIZE = 28
SPARSE_CHUNK_SIZE = 12

CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
CHUNK_CRC32 = 0xCAC4

CHUNK_NAMES = {
    CHUNK_RAW: "RAW",
    CHUNK_FILL: "FILL",
    CHUNK_DONT_CARE: "DONT_CARE",
    CHUNK_CRC32: "CRC32",
}

_READ_BLOCK_LIMIT = 4096  # cap raw runs buffered in memory (16 MiB at 4 KiB blocks)


def _valid_block_size(block_size: int) -> int:
    if block_size < 512 or block_size > 65536 or (block_size & (block_size - 1)) or block_size % 4:
        raise ValueError(f"Invalid sparse block size {block_size} (power of two, 512..65536, multiple of 4)")
    return block_size


def _sparse_header(
    block_size: int, total_blks: int, total_chunks: int, image_checksum: int = 0
) -> bytes:
    return struct.pack(
        "<IHHHHIIII",
        SPARSE_MAGIC, 1, 0, SPARSE_HEADER_SIZE, SPARSE_CHUNK_SIZE,
        block_size, total_blks, total_chunks, image_checksum,
    )


def _fill_value(blk: bytes) -> Optional[int]:
    if not blk:
        return None
    word = blk[:4]
    if word * (len(blk) // 4) == blk[: len(blk) // 4 * 4]:
        return struct.unpack("<I", word)[0]
    return None


def raw_to_sparse(raw: bytes, block_size: int = 4096, include_crc: bool = True) -> bytes:
    """Convert raw partition bytes into an Android sparse image."""
    block_size = _valid_block_size(block_size)
    if len(raw) % block_size:
        raw = raw + b"\x00" * ((-len(raw)) % block_size)
    total_blks = len(raw) // block_size
    chunks: List[bytes] = []

    i = 0
    while i < total_blks:
        blk = raw[i * block_size: (i + 1) * block_size]
        fill = _fill_value(blk)
        if fill is not None:
            j = i + 1
            while j < total_blks and raw[j * block_size: (j + 1) * block_size] == blk:
                j += 1
            count = j - i
            if fill == 0:
                chunks.append(struct.pack("<HHII", CHUNK_DONT_CARE, 0, count, SPARSE_CHUNK_SIZE))
            else:
                chunks.append(struct.pack("<HHIII", CHUNK_FILL, 0, count, 16, fill))
            i = j
        else:
            j = i + 1
            while j < total_blks:
                nb = raw[j * block_size: (j + 1) * block_size]
                if _fill_value(nb) is not None:
                    break
                j += 1
            count = j - i
            payload = raw[i * block_size: j * block_size]
            chunks.append(struct.pack("<HHII", CHUNK_RAW, 0, count, SPARSE_CHUNK_SIZE + len(payload)) + payload)
            i = j

    if include_crc:
        chunks.append(
            struct.pack("<HHIII", CHUNK_CRC32, 0, 0, 16, zlib.crc32(raw) & 0xFFFFFFFF)
        )
    return _sparse_header(block_size, total_blks, len(chunks)) + b"".join(chunks)


def raw_to_sparse_stream(
    src: BinaryIO,
    dst: BinaryIO,
    block_size: int = 4096,
    include_crc: bool = True,
    max_raw_blocks: int = _READ_BLOCK_LIMIT,
) -> Dict[str, int]:
    """Stream-encode a raw image file into sparse format (bounded memory)."""
    block_size = _valid_block_size(block_size)
    if max_raw_blocks < 1:
        raise ValueError("max_raw_blocks must be >= 1")
    src.seek(0, 2)
    size = src.tell()
    src.seek(0)
    total_blks = (size + block_size - 1) // block_size

    # Header is rewritten at the end once the chunk count is known.
    dst.write(b"\x00" * SPARSE_HEADER_SIZE)
    chunks = 0
    written_blks = 0
    crc = 0

    def emit(chunk: bytes) -> None:
        nonlocal chunks
        dst.write(chunk)
        chunks += 1

    def take() -> bytes:
        nonlocal written_blks, crc
        blk = src.read(block_size)
        written_blks += 1
        if len(blk) < block_size:
            blk = blk + b"\x00" * (block_size - len(blk))
        crc = zlib.crc32(blk, crc)
        return blk

    raw_run: List[bytes] = []

    def flush_raw() -> None:
        nonlocal raw_run
        if not raw_run:
            return
        payload = b"".join(raw_run)
        emit(struct.pack("<HHII", CHUNK_RAW, 0, len(raw_run), SPARSE_CHUNK_SIZE + len(payload)) + payload)
        raw_run = []

    blk = take() if total_blks else b""
    while blk:
        fill = _fill_value(blk)
        if fill is None:
            raw_run.append(blk)
            if len(raw_run) >= max_raw_blocks:
                flush_raw()
            blk = take() if written_blks < total_blks else b""
            continue

        flush_raw()
        run_blk = blk
        count = 1
        blk = take() if written_blks < total_blks else b""
        while blk and blk == run_blk:
            count += 1
            blk = take() if written_blks < total_blks else b""
        if fill == 0:
            emit(struct.pack("<HHII", CHUNK_DONT_CARE, 0, count, SPARSE_CHUNK_SIZE))
        else:
            emit(struct.pack("<HHIII", CHUNK_FILL, 0, count, 16, fill))
    flush_raw()

    if include_crc:
        emit(struct.pack("<HHIII", CHUNK_CRC32, 0, 0, 16, crc & 0xFFFFFFFF))

    end = dst.tell()
    dst.seek(0)
    dst.write(_sparse_header(block_size, total_blks, chunks, crc & 0xFFFFFFFF))
    dst.seek(end)
    return {
        "total_blks": total_blks,
        "chunks": chunks,
        "bytes": end,
        "padded_bytes": total_blks * block_size - size,
    }


def sparse_to_raw(data: bytes) -> bytes:
    """Decode an Android sparse image back into raw bytes & check optional CRC32."""
    if len(data) < SPARSE_HEADER_SIZE:
        raise ValueError("Truncated sparse image header")
    mag, maj, _minv, fhsz, chsz, bsz, tot_blks, tot_chunks, img_csum = struct.unpack_from(
        "<IHHHHIIII", data, 0
    )
    if mag != SPARSE_MAGIC:
        raise ValueError(f"Invalid sparse magic 0x{mag:08X}")
    if maj != 1:
        raise ValueError(f"Unsupported sparse major version {maj}")
    _valid_block_size(bsz)
    if fhsz < SPARSE_HEADER_SIZE or chsz < SPARSE_CHUNK_SIZE:
        raise ValueError(f"Invalid sparse header/chunk sizes {fhsz}/{chsz}")

    pos = fhsz
    out = bytearray()
    blocks_seen = 0
    crc_checked = False
    for idx in range(tot_chunks):
        if pos + chsz > len(data):
            raise ValueError(f"Sparse chunk {idx} header runs past end of file")
        ctype, _res, cblks, ctot = struct.unpack_from("<HHII", data, pos)
        if ctot < chsz or pos + ctot > len(data):
            raise ValueError(f"Sparse chunk {idx} declares size {ctot} outside the file")
        payload = data[pos + chsz: pos + ctot]
        pos += ctot
        if ctype == CHUNK_RAW:
            if len(payload) != cblks * bsz:
                raise ValueError(
                    f"Sparse RAW chunk {idx} payload is {len(payload)} B, expected {cblks * bsz} B"
                )
            out.extend(payload)
            blocks_seen += cblks
        elif ctype == CHUNK_FILL:
            if len(payload) < 4:
                raise ValueError(f"Sparse FILL chunk {idx} is missing its 4-byte fill value")
            out.extend(payload[:4] * ((cblks * bsz) // 4))
            blocks_seen += cblks
        elif ctype == CHUNK_DONT_CARE:
            out.extend(b"\x00" * (cblks * bsz))
            blocks_seen += cblks
        elif ctype == CHUNK_CRC32:
            if len(payload) < 4:
                raise ValueError(f"Sparse CRC32 chunk {idx} is missing its checksum")
            expected = struct.unpack_from("<I", payload, 0)[0]
            actual = zlib.crc32(out) & 0xFFFFFFFF
            if actual != expected:
                raise ValueError(f"Sparse CRC32 mismatch: expected 0x{expected:08X}, got 0x{actual:08X}")
            crc_checked = True
        else:
            raise ValueError(f"Unknown sparse chunk type 0x{ctype:04X}")
    if pos != len(data):
        raise ValueError(f"Sparse image has {len(data) - pos} trailing byte(s) after the last chunk")
    if blocks_seen != tot_blks:
        raise ValueError(f"Sparse chunks cover {blocks_seen} block(s), header declares {tot_blks}")
    if len(out) != tot_blks * bsz:
        raise ValueError(f"Decoded size {len(out)} != expected {tot_blks * bsz}")
    if img_csum and zlib.crc32(out) & 0xFFFFFFFF != img_csum:
        raise ValueError("Sparse header image checksum does not match the decoded data")
    if not crc_checked and img_csum:
        raise ValueError("Sparse image has no CRC32 chunk")
    return bytes(out)


def sparse_to_raw_stream(src: BinaryIO, dst: BinaryIO) -> Dict[str, int]:
    """Stream-decode a sparse image into raw bytes, validating chunk sizes and CRC32."""
    hdr = src.read(SPARSE_HEADER_SIZE)
    if len(hdr) < SPARSE_HEADER_SIZE:
        raise ValueError("Truncated sparse image header")
    mag, maj, _minv, fhsz, chsz, bsz, tot_blks, tot_chunks, img_csum = struct.unpack_from("<IHHHHIIII", hdr, 0)
    if mag != SPARSE_MAGIC or maj != 1:
        raise ValueError(f"Invalid sparse magic/version 0x{mag:08X} {maj}")
    _valid_block_size(bsz)
    if fhsz < SPARSE_HEADER_SIZE or chsz < SPARSE_CHUNK_SIZE:
        raise ValueError(f"Invalid sparse header/chunk sizes {fhsz}/{chsz}")
    if fhsz > SPARSE_HEADER_SIZE:
        src.read(fhsz - SPARSE_HEADER_SIZE)

    crc = 0
    blocks_seen = 0
    written = 0
    for idx in range(tot_chunks):
        head = src.read(chsz)
        if len(head) < chsz:
            raise ValueError(f"Sparse chunk {idx} header is truncated")
        ctype, _res, cblks, ctot = struct.unpack_from("<HHII", head, 0)
        if ctot < chsz:
            raise ValueError(f"Sparse chunk {idx} declares size {ctot} < chunk header {chsz}")
        payload_len = ctot - chsz
        if ctype == CHUNK_RAW:
            if payload_len != cblks * bsz:
                raise ValueError(
                    f"Sparse RAW chunk {idx} payload is {payload_len} B, expected {cblks * bsz} B"
                )
            remaining = payload_len
            while remaining:
                buf = src.read(min(1024 * 1024, remaining))
                if not buf:
                    raise ValueError(f"Sparse RAW chunk {idx} is truncated")
                remaining -= len(buf)
                dst.write(buf)
                crc = zlib.crc32(buf, crc)
                written += len(buf)
            blocks_seen += cblks
        elif ctype == CHUNK_FILL:
            if payload_len < 4:
                raise ValueError(f"Sparse FILL chunk {idx} is missing its fill value")
            fill = src.read(4)
            if len(fill) < 4:
                raise ValueError(f"Sparse FILL chunk {idx} is truncated")
            if payload_len > 4:
                src.read(payload_len - 4)
            pat = fill * ((cblks * bsz) // 4)
            dst.write(pat)
            crc = zlib.crc32(pat, crc)
            written += len(pat)
            blocks_seen += cblks
        elif ctype == CHUNK_DONT_CARE:
            if payload_len:
                src.read(payload_len)
            zeros = b"\x00" * (cblks * bsz)
            dst.write(zeros)
            crc = zlib.crc32(zeros, crc)
            written += len(zeros)
            blocks_seen += cblks
        elif ctype == CHUNK_CRC32:
            csum = src.read(4)
            if len(csum) < 4:
                raise ValueError(f"Sparse CRC32 chunk {idx} is truncated")
            expected = struct.unpack("<I", csum)[0]
            if payload_len > 4:
                src.read(payload_len - 4)
            actual = crc & 0xFFFFFFFF
            if actual != expected:
                raise ValueError(f"Sparse CRC32 mismatch: expected 0x{expected:08X}, got 0x{actual:08X}")
        else:
            raise ValueError(f"Unknown sparse chunk type 0x{ctype:04X}")

    if blocks_seen != tot_blks:
        raise ValueError(f"Sparse chunks cover {blocks_seen} block(s), header declares {tot_blks}")
    if written != tot_blks * bsz:
        raise ValueError(f"Decoded size {written} != expected {tot_blks * bsz}")
    if img_csum and crc & 0xFFFFFFFF != img_csum:
        raise ValueError("Sparse header image checksum does not match the decoded data")
    return {"block_size": bsz, "total_blks": tot_blks, "chunks": tot_chunks, "bytes": written}


def verify_sparse(data: bytes) -> Dict[str, object]:
    """Verify an Android sparse image: header, chunk bounds, block totals and CRC-32."""
    if len(data) < SPARSE_HEADER_SIZE:
        raise ValueError("Truncated sparse image header")
    mag, maj, minv, fhsz, chsz, bsz, tot_blks, tot_chunks, csum = struct.unpack_from("<IHHHHIIII", data, 0)
    if mag != SPARSE_MAGIC:
        raise ValueError(f"Invalid sparse magic 0x{mag:08X}")
    _valid_block_size(bsz)
    counts: Dict[str, int] = {}
    pos = fhsz
    for idx in range(tot_chunks):
        if pos + chsz > len(data):
            raise ValueError(f"Sparse chunk {idx} header runs past end of file")
        ctype, _res, cblks, ctot = struct.unpack_from("<HHII", data, pos)
        if ctot < chsz or pos + ctot > len(data):
            raise ValueError(f"Sparse chunk {idx} declares size {ctot} outside the file")
        counts[CHUNK_NAMES.get(ctype, f"0x{ctype:04X}")] = counts.get(
            CHUNK_NAMES.get(ctype, f"0x{ctype:04X}"), 0
        ) + cblks
        pos += ctot
    sparse_to_raw(data)
    return {
        "version": f"{maj}.{minv}",
        "block_size": bsz,
        "total_blks": tot_blks,
        "total_chunks": tot_chunks,
        "chunk_blocks": counts,
        "raw_size": tot_blks * bsz,
        "image_checksum": f"{csum:08X}",
    }
