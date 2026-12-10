"""Offline tests for bootforge (boot.img v2/v3, sparse, super/liblp, AVB0)."""

from __future__ import annotations

import unittest

from bootforge.avb import build_hash_descriptor, build_vbmeta_image, parse_and_verify_vbmeta
from bootforge.bootimg import BootImage, pack_boot_img, unpack_boot_img
from bootforge.lpmeta import LpPartition, build_super_metadata, parse_super_metadata
from bootforge.sparse import raw_to_sparse, sparse_to_raw


class TestBootForge(unittest.TestCase):
    def test_boot_v2_and_v3_roundtrip(self):
        b2 = BootImage(2, 4096, cmdline="console=ttyS0", kernel=b"KRNL" * 100, ramdisk=b"RMDK" * 50, dtb=b"DTB!" * 20)
        raw2 = pack_boot_img(b2)
        u2 = unpack_boot_img(raw2)
        self.assertEqual(u2.cmdline, "console=ttyS0")
        self.assertEqual(u2.kernel, b2.kernel)
        self.assertEqual(u2.ramdisk, b2.ramdisk)
        self.assertEqual(u2.dtb, b2.dtb)

        b3 = BootImage(3, 4096, cmdline="androidboot.hardware=qcom", kernel=b"K3" * 200, ramdisk=b"R3" * 80)
        u3 = unpack_boot_img(pack_boot_img(b3))
        self.assertEqual(u3.header_version, 3)
        self.assertEqual(u3.kernel, b3.kernel)
        self.assertEqual(u3.ramdisk, b3.ramdisk)

    def test_sparse_and_lp_metadata_and_avb(self):
        raw = (b"\x00" * 8192) + (b"\xAB" * 4096) + (b"DATA" * 1024) + (b"\x00" * 4096)
        sp = raw_to_sparse(raw, include_crc=True)
        self.assertLess(len(sp), len(raw))
        self.assertEqual(sparse_to_raw(sp), raw)

        meta = build_super_metadata([LpPartition("system_a", 64 * 1024 * 1024), LpPartition("vendor_a", 16 * 1024 * 1024)])
        linfo = parse_super_metadata(meta)
        self.assertEqual(linfo["partitions"], ["system_a", "vendor_a"])

        boot_blob = b"BOOTIMG" * 100
        vb = build_vbmeta_image([build_hash_descriptor("boot", boot_blob)])
        vinfo = parse_and_verify_vbmeta(vb, {"boot": boot_blob})
        self.assertIn("boot", vinfo["descriptors"])
        with self.assertRaises(ValueError):
            parse_and_verify_vbmeta(vb, {"boot": b"TAMPERED" + boot_blob[8:]})


if __name__ == "__main__":
    unittest.main()
