"""Offline tests for bootforge (boot.img v0-v4, vendor_boot, sparse, super/liblp, AVB0)."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import struct
import tempfile
import unittest

from bootforge.__main__ import _parse_os_version, main
from bootforge.avb import (
    build_hash_descriptor,
    build_vbmeta_image,
    describe_vbmeta,
    parse_and_verify_vbmeta,
)
from bootforge.bootimg import BootImage, pack_boot_img, unpack_boot_img, verify_boot_img
from bootforge.inspector import inspect_target
from bootforge.lpmeta import (
    LpPartition,
    build_super_image,
    build_super_metadata,
    extract_super_partition,
    parse_super_metadata,
    verify_super_image,
)
from bootforge.sparse import (
    CHUNK_CRC32,
    raw_to_sparse,
    raw_to_sparse_stream,
    sparse_to_raw,
    sparse_to_raw_stream,
    verify_sparse,
)


def _read(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def _hashtree_descriptor(name: str, image_size: int) -> bytes:
    pname = name.encode("utf-8")
    fixed = struct.pack(">Q32sIIII60x", image_size, b"sha256".ljust(32, b"\x00"), len(pname), 0, 0, 0)
    body = fixed + pname
    body += b"\x00" * ((-len(body)) % 8)
    return struct.pack(">QQ", 1, len(body)) + body


class TestBootForge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bootforge_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------ boot.img
    def test_boot_v0_v1_v2_roundtrip_and_id(self):
        long_cmd = "console=ttyS0 " * 46  # 598 chars, crosses the 512-byte cmdline split
        long_cmd = long_cmd[:598]
        b2 = BootImage(
            2, 4096, cmdline=long_cmd, kernel=b"KRNL" * 100, ramdisk=b"RMDK" * 50,
            dtb=b"DTB!" * 20, recovery_dtbo=b"DTBO" * 10,
        )
        raw2 = pack_boot_img(b2)
        u2 = unpack_boot_img(raw2)
        self.assertEqual(u2.header_version, 2)
        self.assertEqual(u2.cmdline, long_cmd)
        self.assertEqual(u2.kernel, b2.kernel)
        self.assertEqual(u2.ramdisk, b2.ramdisk)
        self.assertEqual(u2.dtb, b2.dtb)
        self.assertEqual(u2.recovery_dtbo, b2.recovery_dtbo)
        info = verify_boot_img(raw2)
        self.assertTrue(info["id_matches"])
        self.assertEqual(info["trailing_bytes"], 0)

        b1 = BootImage(1, 4096, cmdline="a=b", kernel=b"K1" * 30, ramdisk=b"R1" * 20, recovery_dtbo=b"REC" * 7)
        u1 = unpack_boot_img(pack_boot_img(b1))
        self.assertEqual((u1.header_version, u1.recovery_dtbo), (1, b1.recovery_dtbo))
        self.assertTrue(verify_boot_img(pack_boot_img(b1))["id_matches"])

        b0 = BootImage(0, 4096, cmdline="v0", kernel=b"K0" * 10, ramdisk=b"R0" * 10)
        u0 = unpack_boot_img(pack_boot_img(b0))
        self.assertEqual(u0.header_version, 0)
        self.assertEqual(u0.kernel, b0.kernel)

    def test_boot_v3_v4_and_v4_signature(self):
        b3 = BootImage(3, 4096, cmdline="androidboot.hardware=qcom", kernel=b"K3" * 200, ramdisk=b"R3" * 80)
        u3 = unpack_boot_img(pack_boot_img(b3))
        self.assertEqual(u3.header_version, 3)
        self.assertEqual(u3.kernel, b3.kernel)
        self.assertEqual(u3.ramdisk, b3.ramdisk)
        self.assertEqual(u3.cmdline, b3.cmdline)

        sig = b"\xAA" * 512
        b4 = BootImage(4, 4096, cmdline="x", kernel=b"K4" * 50, ramdisk=b"R4" * 20, signature=sig)
        raw4 = pack_boot_img(b4)
        u4 = unpack_boot_img(raw4)
        self.assertEqual(u4.header_version, 4)
        self.assertEqual(u4.signature, sig)
        self.assertTrue(verify_boot_img(raw4)["signature_present"])

    def test_vendor_boot_v3_v4_roundtrip(self):
        v3 = BootImage(3, 4096, cmdline="androidboot.vendor=1", name="vendor", ramdisk=b"VR" * 300,
                       dtb=b"VDT" * 40, kind="vendor_boot")
        u3 = unpack_boot_img(pack_boot_img(v3))
        self.assertEqual(u3.kind, "vendor_boot")
        self.assertEqual(u3.cmdline, v3.cmdline)
        self.assertEqual(u3.name, "vendor")
        self.assertEqual(u3.ramdisk, v3.ramdisk)
        self.assertEqual(u3.dtb, v3.dtb)

        table = b"".join(struct.pack("<IIII", i, 0, 0, 1) for i in range(3))  # 3 * 16 B
        v4 = BootImage(4, 4096, cmdline="vendor=2", ramdisk=b"VR4" * 100, dtb=b"VDT4" * 10,
                       vendor_ramdisk_table=table, bootconfig=b"androidboot.foo=bar\n",
                       kind="vendor_boot")
        raw4 = pack_boot_img(v4)
        u4 = unpack_boot_img(raw4)
        self.assertEqual(u4.header_version, 4)
        self.assertEqual(u4.ramdisk, v4.ramdisk)
        self.assertEqual(u4.dtb, v4.dtb)
        self.assertEqual(u4.vendor_ramdisk_table, table)
        self.assertEqual(u4.bootconfig, v4.bootconfig)
        self.assertEqual(verify_boot_img(raw4)["sections"]["vendor_ramdisk_table"], len(table))

    def test_boot_validation_errors(self):
        with self.assertRaisesRegex(ValueError, "page size"):
            pack_boot_img(BootImage(2, 1024, kernel=b"K"))
        with self.assertRaisesRegex(ValueError, "no dtb"):
            pack_boot_img(BootImage(1, 4096, kernel=b"K", dtb=b"D"))
        with self.assertRaisesRegex(ValueError, "empty kernel"):
            verify_boot_img(pack_boot_img(BootImage(0, 4096, kernel=b"", ramdisk=b"R")))
        raw = pack_boot_img(BootImage(2, 4096, kernel=b"K" * 5000, ramdisk=b"R" * 100))
        with self.assertRaisesRegex(ValueError, "runs past end"):
            unpack_boot_img(raw[:-6000])
        with self.assertRaisesRegex(ValueError, "truncated|magic"):
            unpack_boot_img(b"NOTABOOT" + b"\x00" * 3000)

    # -------------------------------------------------------------- sparse
    def test_sparse_roundtrip_and_streaming(self):
        raw = (b"\x00" * 8192) + (b"\xAB" * 4096) + (b"DATA" * 1024) + (b"\x00" * 4096) + bytes(range(256)) * 16
        sp = raw_to_sparse(raw, include_crc=True)
        self.assertLess(len(sp), len(raw))
        self.assertEqual(sparse_to_raw(sp), raw)
        info = verify_sparse(sp)
        self.assertEqual(info["raw_size"], len(raw))
        self.assertIn("DONT_CARE", info["chunk_blocks"])
        self.assertIn("FILL", info["chunk_blocks"])

        src_p = os.path.join(self.tmp, "raw.img")
        sp_p = os.path.join(self.tmp, "raw.sparse")
        out_p = os.path.join(self.tmp, "back.raw")
        with open(src_p, "wb") as fh:
            fh.write(raw)
        with open(src_p, "rb") as src, open(sp_p, "wb") as dst:
            sinfo = raw_to_sparse_stream(src, dst)
        self.assertEqual(sinfo["total_blks"], len(raw) // 4096)
        with open(sp_p, "rb") as src, open(out_p, "wb") as dst:
            sparse_to_raw_stream(src, dst)
        with open(out_p, "rb") as fh:
            self.assertEqual(fh.read(), raw)

        # Raw runs longer than the streaming buffer must still decode correctly.
        big = os.urandom(4096 * 3000)
        with open(src_p, "wb") as fh:
            fh.write(big)
        with open(src_p, "rb") as src, open(sp_p, "wb") as dst:
            raw_to_sparse_stream(src, dst, max_raw_blocks=64)
        with open(sp_p, "rb") as src, open(out_p, "wb") as dst:
            sparse_to_raw_stream(src, dst)
        with open(out_p, "rb") as fh:
            self.assertEqual(fh.read(), big)

    def test_sparse_corruption_detected(self):
        raw = b"Z" * 16384
        sp = bytearray(raw_to_sparse(raw))
        sp[-1] ^= 0xFF  # corrupt the CRC32 chunk payload
        with self.assertRaisesRegex(ValueError, "CRC32"):
            sparse_to_raw(bytes(sp))

        sp2 = bytearray(raw_to_sparse(raw))
        with self.assertRaises(ValueError):
            sparse_to_raw(bytes(sp2[:-10]))  # truncated chunk

        bad = bytearray(raw_to_sparse(raw))
        struct.pack_into("<H", bad, 28, 0x9999)  # unknown first chunk type
        with self.assertRaisesRegex(ValueError, "Unknown sparse chunk"):
            sparse_to_raw(bytes(bad))

    # ------------------------------------------------------------ super.img
    def test_super_metadata_and_build_extract(self):
        meta = build_super_metadata([LpPartition("system_a", 64 * 1024 * 1024),
                                     LpPartition("vendor_a", 16 * 1024 * 1024)])
        linfo = parse_super_metadata(meta)
        self.assertEqual(linfo["partitions"], ["system_a", "vendor_a"])
        self.assertEqual(linfo["slots"], 2)
        self.assertTrue(linfo["backup_slot_ok"])

        system = bytes(range(256)) * 512  # 128 KiB
        vendor = b"VENDOR" * 1000
        img = build_super_image([("system_a", system), ("vendor_a", vendor)])
        vinfo = verify_super_image(img)
        self.assertEqual(vinfo["partitions"], ["system_a", "vendor_a"])
        self.assertGreaterEqual(vinfo["total_bytes"], vinfo["data_end_bytes"])
        got_sys = extract_super_partition(img, "system_a")
        self.assertEqual(len(got_sys), ((len(system) + 4095) // 4096) * 4096)
        self.assertEqual(got_sys[: len(system)], system)
        self.assertEqual(extract_super_partition(img, "vendor_a")[: len(vendor)], vendor)
        with self.assertRaisesRegex(ValueError, "not found"):
            extract_super_partition(img, "nope")

    def test_super_validation_errors(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            build_super_metadata([LpPartition("a", 4096), LpPartition("a", 4096)])
        with self.assertRaisesRegex(ValueError, "super_size"):
            build_super_metadata([LpPartition("a", 512 * 1024 * 1024)], super_size=1024 * 1024)
        with self.assertRaisesRegex(ValueError, "longer than"):
            build_super_metadata([LpPartition("p" * 40, 4096)])

        img = bytearray(build_super_image([("a", b"A" * 8192)]))
        img[12288 + 128] ^= 0xFF  # first byte of the partition table
        with self.assertRaisesRegex(ValueError, "tables SHA-256"):
            parse_super_metadata(bytes(img))

        small = bytearray(build_super_image([("a", b"A" * 8192)]))
        with self.assertRaisesRegex(ValueError, "smaller|too small"):
            verify_super_image(bytes(small[: 12288 + 64]))

    # ----------------------------------------------------------------- AVB
    def test_avb_header_offsets_and_verification(self):
        boot_blob = b"BOOTIMG" * 100
        vb = build_vbmeta_image(
            [build_hash_descriptor("boot", boot_blob)],
            release_string="test-release",
            rollback_index=42,
            flags=3,
            rollback_index_location=7,
        )
        info = describe_vbmeta(vb)
        self.assertEqual(info["release"], "test-release")
        self.assertEqual(info["rollback_index"], 42)
        self.assertEqual(info["flags"], 3)
        self.assertEqual(info["rollback_index_location"], 7)
        self.assertEqual(info["version"], "1.0")
        self.assertFalse(info["signed"])

        vinfo = parse_and_verify_vbmeta(vb, {"boot": boot_blob})
        self.assertIn("boot", vinfo["descriptors"])
        self.assertEqual(vinfo["verified_partitions"], ["boot"])
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            parse_and_verify_vbmeta(vb, {"boot": b"TAMPERED" + boot_blob[8:]})
        with self.assertRaisesRegex(ValueError, "size mismatch"):
            parse_and_verify_vbmeta(vb, {"boot": boot_blob + b"x"})

    def test_avb_hashtree_and_property_descriptors(self):
        prop_body = struct.pack(">QQ", 3, 5) + b"abc" + b"value"
        prop_body += b"\x00" * ((-len(prop_body)) % 8)
        prop = struct.pack(">QQ", 0, len(prop_body)) + prop_body
        vb = build_vbmeta_image([_hashtree_descriptor("system", 4096 * 100), prop])
        info = describe_vbmeta(vb)
        tags = [d["tag_name"] for d in info["descriptor_list"]]
        self.assertEqual(tags, ["hashtree", "property"])
        self.assertEqual(info["descriptor_list"][0]["partition"], "system")
        self.assertEqual(info["descriptor_list"][1]["key"], "abc")
        self.assertEqual(info["descriptor_list"][1]["value"], "value")

    # ---------------------------------------------------------- inspector
    def test_inspect_target_kinds(self):
        cases = {
            "boot.img": pack_boot_img(BootImage(2, 4096, kernel=b"K" * 1000, ramdisk=b"R" * 100)),
            "sparse.img": raw_to_sparse(b"\x00" * 8192 + b"Q" * 4096),
            "vbmeta.img": build_vbmeta_image([build_hash_descriptor("boot", b"B" * 64)]),
            "super.img": build_super_image([("system_a", b"S" * 8192)]),
        }
        expected = {"boot.img": "boot", "sparse.img": "sparse", "vbmeta.img": "vbmeta", "super.img": "super"}
        for name, blob in cases.items():
            path = os.path.join(self.tmp, name)
            with open(path, "wb") as fh:
                fh.write(blob)
            self.assertEqual(inspect_target(path)["kind"], expected[name], name)

    # ----------------------------------------------------------------- CLI
    def test_cli_unpack_pack_sparse_and_super(self):
        boot_dir = os.path.join(self.tmp, "boot_src")
        src = os.path.join(self.tmp, "boot.img")
        with open(src, "wb") as fh:
            fh.write(pack_boot_img(BootImage(2, 4096, cmdline="console=tty0",
                                             kernel=b"K" * 500, ramdisk=b"R" * 200, dtb=b"D" * 50)))
        with contextlib.redirect_stdout(io.StringIO()):
            main(["unpack-boot", src, "-o", boot_dir])
        self.assertTrue(os.path.isfile(os.path.join(boot_dir, "kernel")))
        repacked = os.path.join(self.tmp, "boot.repacked")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["pack-boot", boot_dir, "-o", repacked, "--os-version", "11.2.3"])
        info = verify_boot_img(_read(repacked))
        self.assertEqual(info["header_version"], 2)
        self.assertEqual(info["sections"]["dtb"], 50)

        raw_p = os.path.join(self.tmp, "system.raw")
        with open(raw_p, "wb") as fh:
            fh.write(b"\x00" * 8192 + b"S" * 4096)
        sp_p = os.path.join(self.tmp, "system.sparse")
        back_p = os.path.join(self.tmp, "system.back")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["raw-to-sparse", raw_p, "-o", sp_p])
            main(["sparse-to-raw", sp_p, "-o", back_p])
            main(["inspect", sp_p, "--json"])
            main(["verify", sp_p])
        self.assertEqual(_read(back_p), _read(raw_p))

        payload_p = os.path.join(self.tmp, "system_payload")
        with open(payload_p, "wb") as fh:
            fh.write(b"P" * 20000)
        super_p = os.path.join(self.tmp, "super.img")
        out_p = os.path.join(self.tmp, "system_a.out")
        with contextlib.redirect_stdout(io.StringIO()):
            main(["lp-build", "-o", super_p, "--partition", f"system_a={payload_p}"])
            main(["lp-inspect", super_p, "--json"])
            main(["lp-extract", super_p, "--partition", "system_a", "-o", out_p])
        self.assertEqual(_read(out_p)[:20000], b"P" * 20000)

    def test_cli_avb_and_errors(self):
        blob = b"B" * 128
        vb_p = os.path.join(self.tmp, "vbmeta.img")
        part_p = os.path.join(self.tmp, "boot")
        with open(vb_p, "wb") as fh:
            fh.write(build_vbmeta_image([build_hash_descriptor("boot", blob)]))
        with open(part_p, "wb") as fh:
            fh.write(blob)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(["avb-verify", vb_p, "--part", f"boot={part_p}", "--json"])
        self.assertIn('"boot"', out.getvalue())

        with self.assertRaises(SystemExit) as ctx:
            main(["inspect", os.path.join(self.tmp, "missing.img")])
        self.assertEqual(ctx.exception.code, 1)
        with self.assertRaises(SystemExit) as ctx2:
            main(["lp-build", "-o", os.path.join(self.tmp, "x.img"), "--partition", "bad"])
        self.assertEqual(ctx2.exception.code, 1)

    def test_cli_os_version_parsing(self):
        self.assertEqual(_parse_os_version("11.0.0"), (11 << 25))
        self.assertEqual(_parse_os_version("11.2.3"), (11 << 25) | (2 << 18) | 3)
        self.assertEqual(_parse_os_version("0x1000"), 0x1000)
        with self.assertRaises(ValueError):
            _parse_os_version("a.b.c")


if __name__ == "__main__":
    unittest.main()
