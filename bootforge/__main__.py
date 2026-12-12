"""
bootforge.__main__ — Command-Line Interface
===========================================
    bootforge unpack-boot boot.img -o out_dir/
    bootforge pack-boot out_dir/ -o new_boot.img [--header-version 3]
    bootforge raw-to-sparse raw.img -o sparse.img [--block-size 4096] [--no-crc]
    bootforge sparse-to-raw sparse.img -o raw.img
    bootforge lp-inspect super.img [--json]
    bootforge lp-build -o super.img --partition system_a=system.img --partition vendor_a=vendor.img
    bootforge lp-extract super.img --partition system_a -o system.img
    bootforge avb-verify vbmeta.img [--part boot=boot.img] [--json]
    bootforge inspect FILE [--json]
    bootforge verify FILE... [--part name=file] [--json]
    bootforge gui
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
from typing import Any, Dict, List, Tuple

from . import __version__
from .avb import parse_and_verify_vbmeta
from .bootimg import BootImage, pack_boot_img, unpack_boot_img
from .inspector import inspect_target
from .lpmeta import (
    build_super_image,
    extract_super_partition,
    parse_super_metadata,
    verify_super_image,
)
from .sparse import raw_to_sparse_stream, sparse_to_raw_stream

UNPACK_FILES = (
    "kernel",
    "ramdisk",
    "second",
    "recovery_dtbo",
    "dtb",
    "signature",
    "vendor_ramdisk_table",
    "bootconfig",
)
META_NAME = "boot.json"


def _dump(obj: Any) -> str:
    def default(value: Any) -> Any:
        if isinstance(value, (bytes, bytearray)):
            return value.hex()
        return str(value)

    return json.dumps(obj, indent=2, default=default)


def _parse_pairs(specs: List[str], what: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for spec in specs:
        if "=" not in spec:
            raise ValueError(f"{what} must look like name=path, got {spec!r}")
        name, path = spec.split("=", 1)
        if not name or not path:
            raise ValueError(f"{what} must look like name=path, got {spec!r}")
        if not os.path.isfile(path):
            raise FileNotFoundError(f"{what} file not found: {path}")
        out.append((name, path))
    return out


def _parse_kv_bytes(specs: List[str], what: str) -> Dict[str, bytes]:
    blobs: Dict[str, bytes] = {}
    for name, path in _parse_pairs(specs, what):
        with open(path, "rb") as fh:
            blobs[name] = fh.read()
    return blobs


def _parse_os_version(raw: str) -> int:
    text = raw.strip()
    if not text:
        return 0
    if "." in text:
        parts = text.split(".")
        if len(parts) > 3 or not all(p.isdigit() for p in parts):
            raise ValueError(f"--os-version must be 'major[.minor[.patch]]' or an integer, got {raw!r}")
        nums = [int(p) for p in parts] + [0] * (3 - len(parts))
        major, minor, patch = nums
        if major > 127 or minor > 127 or patch > 32767:
            raise ValueError("--os-version component out of range")
        return (major << 25) | (minor << 18) | patch
    return int(text, 0)


def _read(path: str, what: str) -> bytes:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"{what} not found: {path}")
    with open(path, "rb") as fh:
        return fh.read()


def _summary(info: dict) -> str:
    kind = info["kind"]
    if kind == "boot":
        secs = ", ".join(f"{k}={v:,}B" for k, v in info["sections"].items() if v)
        label = str(info.get("image_kind", "boot")).upper()
        return (
            f"{label} OK: v{info['header_version']} page={info['page_size']} ({secs})"
        )
    if kind == "sparse":
        return (
            f"SPARSE OK: {info['total_blks']} block(s) of {info['block_size']} B, "
            f"{info['total_chunks']} chunk(s), raw={info['raw_size']:,} B"
        )
    if kind == "vbmeta":
        return (
            f"AVB0 OK: version {info['version']}, algorithm={info['algorithm_type']}, "
            f"{len(info['descriptor_list'])} descriptor(s), signed={info['signed']}"
        )
    if kind == "super":
        return (
            f"SUPER OK: {len(info['partitions'])} partition(s) "
            f"({', '.join(info['partitions'])}), slots={info['slots']}, {info['total_bytes']:,} B"
        )
    return f"{kind.upper()} OK"


def main(argv: List[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        prog="bootforge", description="Pure-Python Android boot/vendor_boot/super/AVB toolkit"
    )
    p.add_argument("--version", action="version", version=f"bootforge {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pu = sub.add_parser("unpack-boot", help="unpack boot.img or vendor_boot.img into kernel/ramdisk/dtb")
    pu.add_argument("image")
    pu.add_argument("-o", "--out-dir", required=True)

    pp = sub.add_parser("pack-boot", help="pack kernel/ramdisk/dtb into a boot.img or vendor_boot.img")
    pp.add_argument("src_dir")
    pp.add_argument("-o", "--output", required=True)
    pp.add_argument("--header-version", type=int, help="0-4 for boot.img, 3-4 with --vendor")
    pp.add_argument("--page-size", type=int, help="page size in bytes (default 4096, or boot.json)")
    pp.add_argument("--cmdline", default="", help="kernel cmdline (overrides cmdline.txt)")
    pp.add_argument("--name", default="", help="board name (16 bytes)")
    pp.add_argument("--os-version", default="", help="'11.0.0' or a packed integer")
    pp.add_argument("--dtb-addr", default="", help="dtb load address (hex or decimal)")
    pp.add_argument("--vendor", action="store_true", help="build a vendor_boot.img (v3/v4)")

    prs = sub.add_parser("raw-to-sparse", help="compress a raw image into Android sparse format")
    prs.add_argument("raw_img")
    prs.add_argument("-o", "--output", required=True)
    prs.add_argument("--block-size", type=int, default=4096)
    prs.add_argument("--no-crc", action="store_true", help="omit the trailing CRC32 chunk")

    psr = sub.add_parser("sparse-to-raw", help="decompress an Android sparse image (with CRC check)")
    psr.add_argument("sparse_img")
    psr.add_argument("-o", "--output", required=True)

    pl = sub.add_parser("lp-inspect", help="inspect Android dynamic partition liblp metadata")
    pl.add_argument("super_img")
    pl.add_argument("--json", action="store_true")

    plb = sub.add_parser("lp-build", help="build a flashable super.img from partition payloads")
    plb.add_argument("-o", "--output", required=True)
    plb.add_argument("--partition", action="append", default=[], required=True, metavar="NAME=FILE")
    plb.add_argument("--group", default="default")
    plb.add_argument("--block-size", type=int, default=4096)
    plb.add_argument("--super-size", type=int, default=0, help="minimum super.img size in bytes")
    plb.add_argument("--json", action="store_true")

    ple = sub.add_parser("lp-extract", help="extract one partition from a super.img")
    ple.add_argument("super_img")
    ple.add_argument("--partition", required=True)
    ple.add_argument("-o", "--output", required=True)

    pa = sub.add_parser("avb-verify", help="inspect & verify an AVB0 vbmeta image against partition payloads")
    pa.add_argument("vbmeta")
    pa.add_argument("--part", action="append", default=[], metavar="NAME=FILE",
                    help="partition payload to verify against its AvbHashDescriptor")
    pa.add_argument("--json", action="store_true")

    pin = sub.add_parser("inspect", help="inspect boot/vendor_boot, sparse, super, or vbmeta")
    pin.add_argument("target")
    pin.add_argument("--json", action="store_true")

    pv = sub.add_parser("verify", help="verify boot/vendor_boot, sparse, super, or vbmeta images")
    pv.add_argument("targets", nargs="+")
    pv.add_argument("--part", action="append", default=[], metavar="NAME=FILE",
                    help="partition payload for vbmeta verification")
    pv.add_argument("--json", action="store_true")

    sub.add_parser("gui", help="launch the desktop Tkinter GUI multitool")

    args = p.parse_args(argv)
    try:
        if args.cmd == "unpack-boot":
            img = unpack_boot_img(_read(args.image, "boot image"))
            os.makedirs(args.out_dir, exist_ok=True)
            written: List[str] = []
            for nm in UNPACK_FILES:
                blob = getattr(img, nm)
                if blob:
                    path = os.path.join(args.out_dir, nm)
                    with open(path, "wb") as fh:
                        fh.write(blob)
                    written.append(f"{nm} ({len(blob):,} B)")
            with open(os.path.join(args.out_dir, "cmdline.txt"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(img.cmdline + "\n")
            meta = {
                "kind": img.kind,
                "header_version": img.header_version,
                "page_size": img.page_size,
                "name": img.name,
                "os_version": img.os_version,
                "dtb_addr": img.dtb_addr,
            }
            with open(os.path.join(args.out_dir, META_NAME), "w", encoding="utf-8") as fh:
                json.dump(meta, fh, indent=2)
                fh.write("\n")
            print(
                f"Unpacked {img.kind} v{img.header_version} (page={img.page_size}) -> {args.out_dir}: "
                + (", ".join(written) if written else "no sections")
            )
        elif args.cmd == "pack-boot":
            meta: Dict[str, Any] = {}
            meta_path = os.path.join(args.src_dir, META_NAME)
            if os.path.isfile(meta_path):
                with open(meta_path, "r", encoding="utf-8") as fh:
                    meta = json.load(fh)

            def rd(n: str) -> bytes:
                fp = os.path.join(args.src_dir, n)
                if not os.path.isfile(fp):
                    return b""
                with open(fp, "rb") as fh:
                    return fh.read()

            vendor = bool(args.vendor or meta.get("kind") == "vendor_boot")
            hver = args.header_version
            if hver is None:
                hver = int(meta.get("header_version") or (3 if vendor else 2))
            page = args.page_size or int(meta.get("page_size") or 4096)
            cmd = args.cmdline
            if not cmd:
                cmd_path = os.path.join(args.src_dir, "cmdline.txt")
                if os.path.isfile(cmd_path):
                    with open(cmd_path, "r", encoding="utf-8") as fh:
                        cmd = fh.read().strip()
            dtb_addr = meta.get("dtb_addr", 0x01F00000)
            if args.dtb_addr:
                dtb_addr = int(args.dtb_addr, 0)
            img = BootImage(
                header_version=hver,
                page_size=page,
                cmdline=cmd,
                name=args.name or str(meta.get("name") or ""),
                os_version=_parse_os_version(args.os_version) if args.os_version else int(meta.get("os_version") or 0),
                kernel=rd("kernel"),
                ramdisk=rd("ramdisk"),
                second=rd("second"),
                dtb=rd("dtb"),
                recovery_dtbo=rd("recovery_dtbo"),
                signature=rd("signature"),
                vendor_ramdisk_table=rd("vendor_ramdisk_table"),
                bootconfig=rd("bootconfig"),
                dtb_addr=dtb_addr,
                kind="vendor_boot" if vendor else "boot",
            )
            if vendor and not img.ramdisk:
                raise ValueError(f"{args.src_dir} has no 'ramdisk' file; vendor_boot needs a vendor ramdisk")
            if not vendor and not img.kernel:
                raise ValueError(f"{args.src_dir} has no 'kernel' file; boot.img needs a kernel")
            raw = pack_boot_img(img)
            parent = os.path.dirname(os.path.abspath(args.output))
            os.makedirs(parent or ".", exist_ok=True)
            with open(args.output, "wb") as fh:
                fh.write(raw)
            print(f"Packed {img.kind} v{hver} -> {args.output} ({len(raw):,} B)")
        elif args.cmd == "raw-to-sparse":
            with open(args.raw_img, "rb") as src, open(args.output, "wb") as dst:
                info = raw_to_sparse_stream(src, dst, args.block_size, include_crc=not args.no_crc)
                dst_size = dst.tell()
            print(
                f"Compressed {args.raw_img} -> {args.output} ({dst_size:,} B, "
                f"{info['chunks']} chunk(s), {info['total_blks']} block(s))"
            )
            if info["padded_bytes"]:
                print(
                    f"NOTE: padded the last block with {info['padded_bytes']:,} zero byte(s) "
                    "to a whole sparse block",
                    file=sys.stderr,
                )
        elif args.cmd == "sparse-to-raw":
            with open(args.sparse_img, "rb") as src, open(args.output, "wb") as dst:
                info = sparse_to_raw_stream(src, dst)
            print(f"Decompressed {args.sparse_img} -> {args.output} ({info['bytes']:,} B)")
        elif args.cmd == "lp-inspect":
            info = parse_super_metadata(_read(args.super_img, "super image"))
            if args.json:
                print(_dump(info))
            else:
                print(
                    f"liblp {info['version']}: block_size={info['block_size']}, "
                    f"slots={info['slots']}, backup={info['backup_slot_ok']}"
                )
                for part in info["partitions"]:
                    print(f"  {part}")
                for grp in info["groups"]:
                    print(f"  group {grp['name']} (max {grp['maximum_size']:,} B)")
        elif args.cmd == "lp-build":
            pairs = _parse_pairs(args.partition, "--partition")
            payloads = [(name, _read(path, "partition payload")) for name, path in pairs]
            raw = build_super_image(
                payloads,
                block_size=args.block_size,
                group=args.group,
                super_size=args.super_size or None,
            )
            parent = os.path.dirname(os.path.abspath(args.output))
            os.makedirs(parent or ".", exist_ok=True)
            with open(args.output, "wb") as fh:
                fh.write(raw)
            info = verify_super_image(raw)
            if args.json:
                print(_dump({"path": args.output, "size": len(raw), **info}))
            else:
                print(f"Built super.img -> {args.output} ({len(raw):,} B)")
                print(
                    f"liblp {info['version']}: {', '.join(info['partitions'])} "
                    f"(slots={info['slots']}, backup={info['backup_slot_ok']})"
                )
        elif args.cmd == "lp-extract":
            data = _read(args.super_img, "super image")
            blob = extract_super_partition(data, args.partition)
            parent = os.path.dirname(os.path.abspath(args.output))
            os.makedirs(parent or ".", exist_ok=True)
            with open(args.output, "wb") as fh:
                fh.write(blob)
            print(f"Extracted {args.partition} -> {args.output} ({len(blob):,} B)")
        elif args.cmd == "avb-verify":
            parts = _parse_kv_bytes(args.part, "--part")
            info = parse_and_verify_vbmeta(_read(args.vbmeta, "vbmeta image"), parts)
            if args.json:
                print(_dump(info))
            else:
                print(_summary({"kind": "vbmeta", **info}))
                for desc in info["descriptor_list"]:
                    label = desc.get("partition") or desc.get("key") or ""
                    print(f"  {desc['tag_name']:<8} {label} ({desc['size']} B)")
                if parts:
                    print(
                        f"  verified: {', '.join(info['verified_partitions']) or 'none'}"
                        + (
                            f"; missing: {', '.join(info['unverified_partitions'])}"
                            if info["unverified_partitions"]
                            else ""
                        )
                    )
        elif args.cmd == "inspect":
            info = inspect_target(args.target)
            if args.json:
                print(_dump(info))
            else:
                print(_summary(info))
                if info["kind"] == "boot":
                    print(f"  image kind: {info.get('image_kind', 'boot')}")
                    for name, size in info["sections"].items():
                        if size:
                            print(f"  {name:<22}{size:>12,} B")
                elif info["kind"] == "super":
                    for name in info["partitions"]:
                        print(f"  {name}")
                elif info["kind"] == "vbmeta":
                    for desc in info["descriptor_list"]:
                        print(f"  {desc['tag_name']:<8} {desc.get('partition') or desc.get('key') or ''}")
        elif args.cmd == "verify":
            parts = _parse_kv_bytes(args.part, "--part")
            results = []
            for target in args.targets:
                info = inspect_target(target)
                if info["kind"] == "vbmeta" and parts:
                    info = parse_and_verify_vbmeta(_read(target, "vbmeta image"), parts)
                    info = {"kind": "vbmeta", "path": target, **info}
                results.append(info)
            if args.json:
                print(_dump({"ok": True, "results": results}))
            else:
                for info in results:
                    print(_summary(info))
                    if info.get("kind") == "vbmeta" and parts:
                        print(f"  verified: {', '.join(info.get('verified_partitions', [])) or 'none'}")
        elif args.cmd == "gui":
            from .gui import launch_gui

            launch_gui()
    except (OSError, ValueError, struct.error, IndexError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
