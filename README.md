<div align="center">

# 🤖 BootForge

### Pure-Python Android `boot.img`, Sparse (`simg2img`), `super.img` (`liblp`) & `AVB0` Toolkit

*Unpack/repack Android `boot.img` (v0–v4), convert sparse `.img` files, inspect/build dynamic `super.img` (`liblp`) metadata, and verify `AVB0` vbmeta SHA-256 descriptors cleanly on Windows — zero Cygwin/WSL required*

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://python.org)
[![Dependencies: Pure Stdlib](https://img.shields.io/badge/Dependencies-Pure%20Stdlib-2ea44f)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

</div>

---

## 💡 Features

- **Boot Image v0–v4 (`ANDROID!`) & `vendor_boot` (`VNDRBOOT`)**: extract/repack kernel, ramdisk, second-stage, DTB, cmdline, and SHA-1 ID digest.
- **Android Sparse (`0xED26FF3A`)**: bidirectional `raw-to-sparse` / `sparse-to-raw` (`RAW`, `FILL`, `DONT_CARE`, `CRC32`).
- **Dynamic Partitions (`liblp`)**: constructs & verifies `super.img` geometry + `LpMetadataHeader` tables (`SHA-256` checked).
- **Android Verified Boot (`AVB0`)**: inspects & verifies partition hash descriptors (`AvbHashDescriptor`) against repacked payloads.

## ⚡ Quick Start

```powershell
pip install -e .
bootforge unpack-boot boot.img -o boot_unpacked
bootforge pack-boot boot_unpacked -o boot_repacked.img --header-version 2
bootforge sparse-to-raw super.img -o super.raw.img
bootforge avb-verify vbmeta.img --part boot=boot_repacked.img
```

## 🧪 Testing

```powershell
python -m unittest discover -s tests -v
```

*(Note: Structural/cryptographic checks are validated offline via synthetic Android images using `bootforge`'s own parsers; device flashing should always be verified against unlocked hardware.)*
