"""
bootforge.inspector — Unified Android Boot Image / Sparse / liblp / AVB Inspector
=================================================================================
Shared between ``bootforge inspect`` / ``bootforge verify`` and ``bootforge gui``.
"""

from __future__ import annotations

import struct
from typing import Any, Dict

from .avb import AVB_MAGIC, describe_vbmeta
from .bootimg import BOOT_MAGIC, VENDOR_MAGIC, verify_boot_img
from .lpmeta import LP_GEOM_MAGIC, LP_METADATA_OFFSET, verify_super_image
from .sparse import SPARSE_MAGIC, verify_sparse


def detect_kind(path: str, raw: bytes) -> str:
    if raw[:8] in (BOOT_MAGIC, VENDOR_MAGIC):
        return "boot"
    if len(raw) >= 4 and struct.unpack_from("<I", raw, 0)[0] == SPARSE_MAGIC:
        return "sparse"
    if raw[:4] == AVB_MAGIC:
        return "vbmeta"
    if len(raw) >= LP_METADATA_OFFSET + 4 and struct.unpack_from("<I", raw, 4096)[0] == LP_GEOM_MAGIC:
        return "super"
    raise ValueError(
        f"Unsupported file type: {path} (expected boot.img, vendor_boot, Android sparse, "
        "vbmeta (AVB0), or super.img)"
    )


def inspect_target(path: str) -> Dict[str, Any]:
    """Inspect and structurally verify an Android boot/sparse/lp/AVB image."""
    with open(path, "rb") as fh:
        raw = fh.read()
    kind = detect_kind(path, raw)
    if kind == "boot":
        info = verify_boot_img(raw)
        image_kind = info.pop("kind")
        return {"kind": "boot", "image_kind": image_kind, "path": path, "size": len(raw), **info}
    if kind == "sparse":
        return {"kind": "sparse", "path": path, "size": len(raw), **verify_sparse(raw)}
    if kind == "vbmeta":
        info = describe_vbmeta(raw)
        return {"kind": "vbmeta", "path": path, "size": len(raw), **info}
    info = verify_super_image(raw)
    return {"kind": "super", "path": path, "size": len(raw), **info}
