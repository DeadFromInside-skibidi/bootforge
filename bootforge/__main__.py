"""
bootforge.__main__ — Command-Line Interface
===========================================
    bootforge unpack-boot boot.img -o out_dir/
    bootforge pack-boot out_dir/ -o new_boot.img [--version 3] [--cmdline "..."]
    bootforge raw-to-sparse raw.img -o sparse.img
    bootforge sparse-to-raw sparse.img -o raw.img
    bootforge lp-inspect super_meta.img
    bootforge avb-verify vbmeta.img [--part boot=boot.img]
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Dict, List

from . import __version__
from .avb import parse_and_verify_vbmeta
from .bootimg import BootImage, pack_boot_img, unpack_boot_img
from .lpmeta import parse_super_metadata
from .sparse import raw_to_sparse, sparse_to_raw


def main(argv: List[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="bootforge", description="Pure-Python Android boot/vendor_boot/super/AVB toolkit")
    p.add_argument("--version", action="version", version=f"bootforge {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pu = sub.add_parser("unpack-boot", help="unpack boot.img or vendor_boot.img into kernel/ramdisk/dtb")
    pu.add_argument("image")
    pu.add_argument("-o", "--out-dir", required=True)

    pp = sub.add_parser("pack-boot", help="pack kernel/ramdisk/dtb into a boot.img")
    pp.add_argument("src_dir")
    pp.add_argument("-o", "--output", required=True)
    pp.add_argument("--header-version", type=int, default=2)
    pp.add_argument("--page-size", type=int, default=4096)
    pp.add_argument("--cmdline", default="")

    prs = sub.add_parser("raw-to-sparse", help="compress a raw image into Android sparse format")
    prs.add_argument("raw_img")
    prs.add_argument("-o", "--output", required=True)

    psr = sub.add_parser("sparse-to-raw", help="decompress an Android sparse image (with CRC check)")
    psr.add_argument("sparse_img")
    psr.add_argument("-o", "--output", required=True)

    pl = sub.add_parser("lp-inspect", help="inspect Android dynamic partition liblp metadata")
    pl.add_argument("super_img")

    pa = sub.add_parser("avb-verify", help="inspect & verify an AVB0 vbmeta image against partition payloads")
    pa.add_argument("vbmeta")
    pa.add_argument("--part", action="append", default=[], help="partition=file pair for SHA-256 verification")

    args = p.parse_args(argv)
    try:
        if args.cmd == "unpack-boot":
            with open(args.image, "rb") as fh:
                bi = unpack_boot_img(fh.read())
            os.makedirs(args.out_dir, exist_ok=True)
            for nm, blob in (("kernel", bi.kernel), ("ramdisk", bi.ramdisk), ("second", bi.second), ("dtb", bi.dtb)):
                if blob:
                    with open(os.path.join(args.out_dir, nm), "wb") as fh:
                        fh.write(blob)
            with open(os.path.join(args.out_dir, "cmdline.txt"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(bi.cmdline)
            print(f"Unpacked boot v{bi.header_version} (page={bi.page_size}) -> {args.out_dir}")
        elif args.cmd == "pack-boot":
            def rd(n: str) -> bytes:
                fp = os.path.join(args.src_dir, n)
                if not os.path.isfile(fp):
                    return b""
                with open(fp, "rb") as fh:
                    return fh.read()

            cmd_p = os.path.join(args.src_dir, "cmdline.txt")
            cmd = args.cmdline
            if not cmd and os.path.isfile(cmd_p):
                with open(cmd_p, "r", encoding="utf-8") as fh:
                    cmd = fh.read().strip()
            raw = pack_boot_img(BootImage(args.header_version, args.page_size, cmdline=cmd, kernel=rd("kernel"), ramdisk=rd("ramdisk"), second=rd("second"), dtb=rd("dtb")))
            with open(args.output, "wb") as fh:
                fh.write(raw)
            print(f"Packed boot v{args.header_version} -> {args.output} ({len(raw):,} B)")
        elif args.cmd == "raw-to-sparse":
            with open(args.raw_img, "rb") as fh:
                sp = raw_to_sparse(fh.read())
            with open(args.output, "wb") as fh:
                fh.write(sp)
            print(f"Compressed sparse image -> {args.output} ({len(sp):,} B)")
        elif args.cmd == "sparse-to-raw":
            with open(args.sparse_img, "rb") as fh:
                rw = sparse_to_raw(fh.read())
            with open(args.output, "wb") as fh:
                fh.write(rw)
            print(f"Decompressed raw image -> {args.output} ({len(rw):,} B)")
        elif args.cmd == "lp-inspect":
            with open(args.super_img, "rb") as fh:
                print(parse_super_metadata(fh.read()))
        elif args.cmd == "avb-verify":
            blobs: Dict[str, bytes] = {}
            for spec in args.part:
                pname, pfile = spec.split("=", 1)
                with open(pfile, "rb") as fh:
                    blobs[pname] = fh.read()
            with open(args.vbmeta, "rb") as fh:
                print(parse_and_verify_vbmeta(fh.read(), blobs))
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
