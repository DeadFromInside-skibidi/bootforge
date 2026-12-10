<div align="center">

# 🤖 BootForge

### Pure-Userspace Android `boot.img`, Sparse (`simg2img`), `super.img` (`liblp`) & `AVB0` Toolkit

*Unpack and repack Android `boot.img` (v0–v4) & `vendor_boot`, convert sparse `.img` files (`0xED26FF3A`), build/inspect dynamic `super.img` (`liblp`) metadata, and verify `AVB0` `vbmeta` SHA-256 descriptors natively on Windows, Linux, or macOS*

[![CI](https://github.com/DeadFromInside-skibidi/bootforge/actions/workflows/ci.yml/badge.svg)](https://github.com/DeadFromInside-skibidi/bootforge/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://python.org)
[![Android Internals](https://img.shields.io/badge/Domain-Android%20Boot%20%2F%20AVB-3DDC84?logo=android&logoColor=black)](#)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Pure%20Stdlib-2ea44f)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[Plain-English Guide](#-plain-english-guide) · [Why BootForge?](#-why-bootforge) · [Architecture](#-architecture-explained) · [Core Logic](#-core-logic-explained) · [How to Use](#-how-to-use) · [CLI Reference](#-cli-reference) · [CI Recipe](#-github-actions-ci-recipe) · [FAQ](#-troubleshooting--faq)

</div>

---

## 🌍 Plain-English Guide

When custom-ROM builders, kernel developers, or embedded Android tinkerers want to swap a Linux kernel, Device Tree Blob (`dtb`), or ramdisk script inside a phone's firmware image (`boot.img` / `vendor_boot.img`), Windows forces them into brittle Cygwin shells or stale Python 2 scripts (`mkbootimg`, `simg2img`, `lpmake`, `avbtool`). Meanwhile, flashing compressed sparse `super.img` partitions or checking whether a modified `boot.img` still matches `vbmeta` (`AVB0`) requires juggling four separate native C++ tools.

**BootForge** bundles those core Android partition formats into one pure-Python CLI and library. It reads page-aligned boot headers cleanly, compresses/decompresses sparse images (`img2simg`/`simg2img`) with CRC-32 checks, serializes `liblp` geometry + metadata tables, and verifies `AVB0` SHA-256 descriptors before anything touches fastboot.

---

## 💡 Why BootForge?

| Scattered AOSP C++ Binaries | BootForge |
|---|---|
| Requires compiling/juggling `mkbootimg`, `simg2img`, `lpmake`, & `avbtool` on Windows/WSL | One `pip install` pure-Python stdlib package across Windows, Linux, and macOS |
| Silent padding/alignment corruption when repacking v2 vs v3/v4 boot images | Preserves header version (`0..4`), page boundaries, `cmdline`, `dtb`, and SHA-1 image IDs automatically |
| Flashing tampered `boot.img` fails device verification at boot | Verifies `AVB0` salt + SHA-256 hash descriptors against payload blobs before flashing |

---

## 🏗️ Architecture Explained

```mermaid
flowchart LR
    BIMG["boot.img (v0..v4)<br/>or vendor_boot"] -->|unpack-boot / pack-boot| BI["bootforge.bootimg<br/>Header + Kernel/Ramdisk/DTB<br/>+ Page Alignment"]
    RAW["Raw Partition (.img)"] <-->|raw-to-sparse / sparse-to-raw| SP["bootforge.sparse<br/>0xED26FF3A RAW/FILL/<br/>DONT_CARE + CRC32"]
    PARTS["Dynamic Partitions"] -->|lp-inspect / build| LP["bootforge.lpmeta<br/>liblp Geometry (0x616C4467)<br/>+ Metadata (0x414C5030)"]
    VB["vbmeta.img (AVB0)"] -->|avb-verify| AVB["bootforge.avb<br/>AvbHashDescriptor<br/>Salt + SHA-256 Check"]
```

| Module | Responsibility |
|---|---|
| `bootforge/bootimg.py` | Android `ANDROID!` (v0–v4) & `VNDRBOOT` (`vendor_boot`) parser and page-aligned repacker |
| `bootforge/sparse.py` | Pure-Python Android sparse (`0xED26FF3A`) encoder/decoder (`RAW`, `FILL`, `DONT_CARE`, `CRC32`) |
| `bootforge/lpmeta.py` | Dynamic partition `liblp` geometry & `LpMetadataHeader` builder/verifier (`SHA-256` checked) |
| `bootforge/avb.py` | Big-endian `AVB0` `vbmeta` parser, hash descriptor generator, and partition SHA-256 verifier |
| `bootforge/__main__.py` | CLI entrypoint (`unpack-boot`, `pack-boot`, `raw-to-sparse`, `sparse-to-raw`, `lp-inspect`, `avb-verify`) |

---

## ⚙️ Core Logic Explained

1. **Boot Image Version Detection (`bootforge.bootimg`)**: Distinguishes v0–v2 layouts from v3/v4 cleanly by checking offset `40` (`header_version` 3 or 4) and `header_size` (`1580`/`1584`), extracting kernel, ramdisk, second stage, and DTB at multiples of `page_size` (`4096`), and recalculating the SHA-1 image digest ID on repack.
2. **Block-Level Sparse RLE Compression (`bootforge.sparse`)**: Scans 4 KiB blocks for all-zero spans (emitting zero-payload `CHUNK_DONT_CARE` `0xCAC3`) or constant 32-bit fills (`CHUNK_FILL` `0xCAC2`), keeps non-uniform spans as `CHUNK_RAW` `0xCAC1`, and appends `CHUNK_CRC32` `0xCAC4` so `sparse_to_raw()` detects silent bitrot.
3. **SHA-256 Verified `liblp` & `AVB0` Descriptors (`bootforge.lpmeta`, `bootforge.avb`)**: `liblp` checks both the 52-byte geometry SHA-256 and header/tables SHA-256s; `AVB0` walks auxiliary hash descriptors (`tag = 2`) and validates `SHA-256(salt + payload_bytes)` against supplied partition images.

> [!NOTE]
> `bootforge.avb` computes and verifies `AVBHashDescriptor` digests cleanly; production locked-bootloader RSA signatures (`avbtool make_vbmeta_image --key ...`) require the device vendor/OEM private key.

---

## 🚀 How to Use

```powershell
pip install git+https://github.com/DeadFromInside-skibidi/bootforge

# 1. Unpack & repack boot.img cleanly
bootforge unpack-boot boot.img -o boot_unpacked
bootforge pack-boot boot_unpacked -o boot_repacked.img --header-version 2 --cmdline "console=tty0"

# 2. Compress raw image to Android sparse (or decompress back with CRC check)
bootforge raw-to-sparse system.raw.img -o system.sparse.img
bootforge sparse-to-raw super.img -o super.raw.img

# 3. Verify liblp metadata & AVB0 vbmeta descriptors
bootforge lp-inspect super.raw.img
bootforge avb-verify vbmeta.img --part boot=boot_repacked.img
```

<details>
<summary>📋 Sample Output (<code>bootforge pack-boot</code> &amp; <code>raw-to-sparse</code>)</summary>

```text
Packed boot v2 -> boot.img (12,288 B)
Unpacked boot v2 (page=4096) -> out
Compressed sparse image -> boot.sparse.img (4,164 B)
```

</details>

---

## 📖 CLI Reference

| Command | Options | Purpose |
|---|---|---|
| `bootforge unpack-boot <img.img>` | `-o <dir>` *(req)* | Extract `kernel`, `ramdisk`, `second`, `dtb`, and `cmdline.txt` |
| `bootforge pack-boot <dir>` | `-o <out.img>` *(req)*, `--header-version`, `--page-size`, `--cmdline` | Assemble page-aligned `boot.img` from unpacked components |
| `bootforge raw-to-sparse <raw>` | `-o <out.img>` *(req)* | Encode raw image into Android `0xED26FF3A` sparse format + CRC-32 |
| `bootforge sparse-to-raw <sparse>` | `-o <out.img>` *(req)* | Decompress sparse image back to raw with CRC-32 check |
| `bootforge lp-inspect <super.img>` | — | Verify `liblp` geometry/tables SHA-256 and list dynamic partitions |
| `bootforge avb-verify <vbmeta.img>` | `--part <name=path>` | Verify `AVB0` `AvbHashDescriptor` SHA-256 digests against partition files |

---

## 🤖 GitHub Actions CI Recipe

```yaml
- name: Repack & verify custom Android boot image
  run: |
    pip install git+https://github.com/DeadFromInside-skibidi/bootforge
    bootforge pack-boot boot_dir -o dist/boot.img --header-version 3
    bootforge raw-to-sparse dist/boot.img -o dist/boot.sparse.img
```

---

## 🛠️ Troubleshooting & FAQ

<details>
<summary><strong>Verification Scope</strong></summary>

Tested offline via synthetic v2/v3 boot images, multi-block zero/fill/raw sparse round-trips, `liblp` metadata verification, and `AVB0` tamper tests (`test_bootforge.py`); test device-specific partitions against unlocked hardware before flashing permanently.

</details>

---

## 🧪 Development & Testing

```powershell
git clone https://github.com/DeadFromInside-skibidi/bootforge
cd bootforge
pip install -e .
python -m unittest discover -s tests -v
```

## 📄 License

[MIT](LICENSE)
