"""
bootforge.avb — Android Verified Boot 2.0 (AVB0) vbmeta Parser & Hash Updater
============================================================================
Reads big-endian 256-byte ``AVB0`` headers and their auxiliary descriptors
(property / hashtree / hash / chain), verifies partition payloads against the
embedded salt + SHA-256 digests, and regenerates unsigned ``vbmeta`` images when
repacking ``boot.img``.
"""

from __future__ import annotations

import hashlib
import struct
from typing import Dict, List, Optional, Tuple

AVB_MAGIC = b"AVB0"
AVB_HDR_SIZE = 256
AVB_RELEASE_STR_SIZE = 48
AVB_REQUIRED_MAJOR = 1

AVB_TAG_PROPERTY = 0
AVB_TAG_HASHTREE = 1
AVB_TAG_HASH = 2
AVB_TAG_CHAIN = 4

TAG_NAMES = {
    AVB_TAG_PROPERTY: "property",
    AVB_TAG_HASHTREE: "hashtree",
    AVB_TAG_HASH: "hash",
    AVB_TAG_CHAIN: "chain",
}

HASHDESC_FIXED = 116  # 8 + 32 + 4*4 + 60
DEFAULT_SALT = b"\x01\x23\x45\x67"


def _align(size: int, boundary: int) -> int:
    return ((size + boundary - 1) // boundary) * boundary


def build_hash_descriptor(
    partition_name: str,
    payload: bytes,
    salt: bytes = DEFAULT_SALT,
    flags: int = 0,
) -> bytes:
    """Build an ``AvbHashDescriptor`` (tag 2) over ``payload``."""
    if not partition_name:
        raise ValueError("partition_name must not be empty")
    pname_b = partition_name.encode("utf-8")
    if len(pname_b) > 0xFFFF:
        raise ValueError("partition_name is too long for an AVB hash descriptor")
    digest = hashlib.sha256(salt + payload).digest()
    alg_b = b"sha256".ljust(32, b"\x00")
    fixed = struct.pack(">Q32sIIII60x", len(payload), alg_b, len(pname_b), len(salt), len(digest), flags)
    if len(fixed) != HASHDESC_FIXED:
        raise ValueError("internal AVB hash descriptor size mismatch")
    desc_body = fixed + pname_b + salt + digest
    desc_body += b"\x00" * ((-len(desc_body)) % 8)
    return struct.pack(">QQ", AVB_TAG_HASH, len(desc_body)) + desc_body


def build_vbmeta_image(
    descriptors: List[bytes],
    release_string: str = "bootforge 0.2.0",
    rollback_index: int = 0,
    flags: int = 0,
    rollback_index_location: int = 0,
    image_size: int = 4096,
) -> bytes:
    """Build an unsigned (algorithm NONE) ``vbmeta`` image with the given descriptors."""
    aux_descs = b"".join(descriptors)
    aux = aux_descs + b"\x00" * ((-len(aux_descs)) % 64)
    rel = release_string.encode("ascii", "replace")[: AVB_RELEASE_STR_SIZE - 1]
    total = max(image_size, AVB_HDR_SIZE + len(aux))
    hdr = bytearray(AVB_HDR_SIZE)
    struct.pack_into(">4sII", hdr, 0, AVB_MAGIC, AVB_REQUIRED_MAJOR, 0)
    struct.pack_into(">QQI", hdr, 12, 0, len(aux), 0)  # auth block size, aux block size, algorithm NONE
    struct.pack_into(">QQ", hdr, 96, 0, len(aux_descs))  # descriptors_offset, descriptors_size
    struct.pack_into(">QII", hdr, 112, rollback_index, flags, rollback_index_location)
    hdr[128: 128 + len(rel)] = rel
    return (bytes(hdr) + aux).ljust(total, b"\x00")


def _read_cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")


def describe_vbmeta(vbmeta: bytes) -> Dict[str, object]:
    """Parse an ``AVB0`` vbmeta image: header fields plus every auxiliary descriptor."""
    if len(vbmeta) < AVB_HDR_SIZE or vbmeta[:4] != AVB_MAGIC:
        raise ValueError("Invalid AVB0 vbmeta header (bad magic or truncated)")
    major, minor = struct.unpack_from(">II", vbmeta, 4)
    if major != AVB_REQUIRED_MAJOR:
        raise ValueError(f"Unsupported AVB major version {major} (expected {AVB_REQUIRED_MAJOR})")
    auth_sz, aux_sz, alg = struct.unpack_from(">QQI", vbmeta, 12)
    hash_off, hash_sz, sig_off, sig_sz, pk_off, pk_sz, pkmd_off, pkmd_sz = struct.unpack_from(
        ">8Q", vbmeta, 32
    )
    desc_off, desc_sz = struct.unpack_from(">QQ", vbmeta, 96)
    rollback_index, flags, rollback_loc = struct.unpack_from(">QII", vbmeta, 112)
    release = _read_cstr(vbmeta[128: 128 + AVB_RELEASE_STR_SIZE])

    aux_start = AVB_HDR_SIZE + auth_sz
    aux_end = aux_start + aux_sz
    if aux_end > len(vbmeta):
        raise ValueError(
            f"vbmeta auxiliary block ({aux_sz} B at {aux_start}) runs past end of file ({len(vbmeta)} B)"
        )
    if desc_off + desc_sz > aux_sz:
        raise ValueError("vbmeta descriptors extend past the auxiliary block")
    for name, off, sz in (
        ("hash", hash_off, hash_sz),
        ("signature", sig_off, sig_sz),
        ("public_key", pk_off, pk_sz),
        ("public_key_metadata", pkmd_off, pkmd_sz),
    ):
        if off + sz > auth_sz:
            raise ValueError(f"vbmeta {name} data ({sz} B at {off}) runs past the auth block ({auth_sz} B)")

    pos = aux_start + desc_off
    end = pos + desc_sz
    hashes: Dict[str, str] = {}
    descriptors: List[Dict[str, object]] = []
    while pos + 16 <= end:
        tag, nbf = struct.unpack_from(">QQ", vbmeta, pos)
        body_start = pos + 16
        if body_start + nbf > end:
            raise ValueError(f"vbmeta descriptor at {pos} declares {nbf} B past the descriptor block")
        body = vbmeta[body_start: body_start + nbf]
        pos = body_start + nbf
        entry: Dict[str, object] = {"tag": tag, "tag_name": TAG_NAMES.get(tag, f"0x{tag:X}"),
                                    "size": nbf, "offset": body_start - aux_start}

        if tag == AVB_TAG_HASH:
            if len(body) < HASHDESC_FIXED:
                raise ValueError("AVB hash descriptor is shorter than its 116-byte fixed part")
            img_sz, alg_b, plen, slen, dlen, dflags = struct.unpack_from(">Q32sIIII60x", body, 0)
            off = HASHDESC_FIXED
            if off + plen + slen + dlen > len(body):
                raise ValueError("AVB hash descriptor name/salt/digest run past the descriptor")
            pname = body[off: off + plen].decode("utf-8", "replace")
            salt = body[off + plen: off + plen + slen]
            digest = body[off + plen + slen: off + plen + slen + dlen]
            if alg_b.split(b"\x00", 1)[0] != b"sha256":
                raise ValueError(f"Unsupported AVB hash algorithm {alg_b.split(b'\x00', 1)[0]!r}")
            if dlen != 32:
                raise ValueError(f"AVB hash descriptor digest is {dlen} B, expected 32")
            hashes[pname] = digest.hex()
            entry.update({"partition": pname, "image_size": img_sz, "algorithm": "sha256",
                          "salt_len": slen, "flags": dflags})
        elif tag == AVB_TAG_HASHTREE:
            if len(body) < 116:
                raise ValueError("AVB hashtree descriptor is shorter than its fixed part")
            img_sz, alg_b, plen, slen, dlen, dflags = struct.unpack_from(">Q32sIIII60x", body, 0)
            off = 116
            if off + plen > len(body):
                raise ValueError("AVB hashtree descriptor partition name runs past the descriptor")
            pname = body[off: off + plen].decode("utf-8", "replace")
            entry.update({"partition": pname, "image_size": img_sz, "flags": dflags,
                          "salt_len": slen, "digest_len": dlen})
        elif tag == AVB_TAG_PROPERTY:
            if len(body) < 16:
                raise ValueError("AVB property descriptor is truncated")
            klen, vlen = struct.unpack_from(">QQ", body, 0)
            if 16 + klen + vlen > len(body):
                raise ValueError("AVB property descriptor key/value run past the descriptor")
            entry.update({
                "key": body[16: 16 + klen].decode("utf-8", "replace"),
                "value": body[16 + klen: 16 + klen + vlen].decode("utf-8", "replace"),
            })
        elif tag == AVB_TAG_CHAIN:
            if len(body) < 64:
                raise ValueError("AVB chain descriptor is truncated")
            rb_idx, cflags, plen = struct.unpack_from(">QII", body, 0)
            if 64 + plen > len(body):
                raise ValueError("AVB chain descriptor partition name runs past the descriptor")
            entry.update({
                "partition": body[64: 64 + plen].decode("utf-8", "replace"),
                "rollback_index": rb_idx, "flags": cflags,
            })
        descriptors.append(entry)

    if pos != end:
        raise ValueError(f"vbmeta descriptor block has {end - pos} trailing byte(s)")

    return {
        "version": f"{major}.{minor}",
        "required_libavb_version": f"{major}.{minor}",
        "algorithm_type": alg,
        "signed": sig_sz > 0,
        "signature_size": sig_sz,
        "public_key_size": pk_sz,
        "authentication_data_size": auth_sz,
        "auxiliary_data_size": aux_sz,
        "release": release,
        "rollback_index": rollback_index,
        "flags": flags,
        "rollback_index_location": rollback_loc,
        "descriptors": hashes,
        "descriptor_list": descriptors,
    }


def parse_and_verify_vbmeta(
    vbmeta: bytes, partition_blobs: Optional[Dict[str, bytes]] = None
) -> Dict[str, object]:
    """Parse a vbmeta image and verify supplied partition payloads against its hash descriptors."""
    info = describe_vbmeta(vbmeta)
    if not partition_blobs:
        info["verified_partitions"] = []
        return info
    # Re-walk the descriptors to recompute each digest with its stored salt.
    desc_off, desc_sz = struct.unpack_from(">QQ", vbmeta, 96)
    aux_start = AVB_HDR_SIZE + info["authentication_data_size"]
    pos = aux_start + desc_off
    end = pos + desc_sz
    checked: List[str] = []
    while pos + 16 <= end:
        tag, nbf = struct.unpack_from(">QQ", vbmeta, pos)
        body = vbmeta[pos + 16: pos + 16 + nbf]
        pos += 16 + nbf
        if tag != AVB_TAG_HASH:
            continue
        img_sz, _alg_b, plen, slen, dlen, _fl = struct.unpack_from(">Q32sIIII60x", body, 0)
        off = HASHDESC_FIXED
        pname = body[off: off + plen].decode("utf-8", "replace")
        if pname not in partition_blobs:
            continue
        salt = body[off + plen: off + plen + slen]
        digest = body[off + plen + slen: off + plen + slen + dlen]
        blob = partition_blobs[pname]
        if len(blob) != img_sz:
            raise ValueError(f"AVB size mismatch on {pname!r}: {len(blob)} != {img_sz}")
        if hashlib.sha256(salt + blob).digest() != digest:
            raise ValueError(f"AVB SHA-256 digest mismatch on {pname!r}")
        checked.append(pname)
    info["verified_partitions"] = checked
    info["unverified_partitions"] = [p for p in info["descriptors"] if p not in checked]
    return info


def verify_payload(vbmeta: bytes, partition_name: str, payload: bytes) -> bool:
    """Raise ``ValueError`` unless ``hashlib.sha256(salt + payload)`` matches the descriptor."""
    return bool(parse_and_verify_vbmeta(vbmeta, {partition_name: payload})["verified_partitions"])
