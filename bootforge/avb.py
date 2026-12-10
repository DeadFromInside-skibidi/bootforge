"""
bootforge.avb — Android Verified Boot 2.0 (AVB0) vbmeta Parser & Hash Updater
===========================================================================
Reads big-endian 256-byte ``AVB0`` headers and ``AvbHashDescriptor`` records,
verifies partition payloads against embedded salt + SHA-256 digests, and
regenerates updated ``vbmeta`` headers when repacking ``boot.img``.
"""

from __future__ import annotations

import hashlib
import struct
from typing import Dict, List, Tuple

AVB_MAGIC = b"AVB0"
AVB_HDR_SIZE = 256
AVB_TAG_HASH = 2


def build_hash_descriptor(partition_name: str, payload: bytes, salt: bytes = b"\x01\x23\x45\x67") -> bytes:
    digest = hashlib.sha256(salt + payload).digest()
    pname_b = partition_name.encode("utf-8")
    alg_b = b"sha256".ljust(32, b"\x00")
    fixed = struct.pack(">Q32sIIII60x", len(payload), alg_b, len(pname_b), len(salt), len(digest), 0)
    tail = pname_b + salt + digest
    unpadded = fixed + tail
    pad = b"\x00" * ((-len(unpadded)) % 8)
    desc_body = unpadded + pad
    return struct.pack(">QQ", AVB_TAG_HASH, len(desc_body)) + desc_body


def build_vbmeta_image(descriptors: List[bytes], release_string: str = "bootforge 0.1.0", rollback_index: int = 0) -> bytes:
    aux_descs = b"".join(descriptors)
    aux_pad = b"\x00" * ((-len(aux_descs)) % 64)
    aux = aux_descs + aux_pad
    hdr = bytearray(AVB_HDR_SIZE)
    struct.pack_into(">4sII", hdr, 0, AVB_MAGIC, 1, 0)
    struct.pack_into(">QQI", hdr, 12, 0, len(aux), 0)
    struct.pack_into(">QQ", hdr, 84, 0, len(aux_descs))  # descriptors_offset, descriptors_size
    struct.pack_into(">QII", hdr, 116, rollback_index, 0, 0)
    hdr[128:176] = release_string.encode("ascii")[:47].ljust(48, b"\x00")
    return (bytes(hdr) + aux).ljust(4096, b"\x00")


def parse_and_verify_vbmeta(vbmeta: bytes, partition_blobs: Dict[str, bytes] | None = None) -> Dict[str, object]:
    if len(vbmeta) < AVB_HDR_SIZE or vbmeta[:4] != AVB_MAGIC:
        raise ValueError("Invalid AVB0 vbmeta header")
    auth_sz, aux_sz, alg = struct.unpack_from(">QQI", vbmeta, 12)
    desc_off, desc_sz = struct.unpack_from(">QQ", vbmeta, 84)
    rel = vbmeta[128:176].split(b"\x00", 1)[0].decode("ascii", "replace")
    aux_start = AVB_HDR_SIZE + auth_sz
    pos = aux_start + desc_off
    end = pos + desc_sz
    hashes: Dict[str, str] = {}
    while pos + 16 <= end:
        tag, nbf = struct.unpack_from(">QQ", vbmeta, pos)
        body = vbmeta[pos + 16: pos + 16 + nbf]
        pos += 16 + nbf
        if tag == AVB_TAG_HASH:
            img_sz, alg_b, plen, slen, dlen, _fl = struct.unpack_from(">Q32sIIII60x", body, 0)
            off = 116  # Wait: 8+32+4+4+4+4+60 = 116 bytes! Check exact length!
            pname = body[off: off + plen].decode("utf-8")
            salt = body[off + plen: off + plen + slen]
            digest = body[off + plen + slen: off + plen + slen + dlen]
            hashes[pname] = digest.hex()
            if partition_blobs and pname in partition_blobs:
                blob = partition_blobs[pname]
                if len(blob) != img_sz:
                    raise ValueError(f"AVB size mismatch on {pname!r}: {len(blob)} != {img_sz}")
                got = hashlib.sha256(salt + blob).digest()
                if got != digest:
                    raise ValueError(f"AVB SHA-256 digest mismatch on {pname!r}")
    return {"algorithm": alg, "release": rel, "descriptors": hashes}
