<div align="center">

# 🤖 BootForge

### Pure-Userspace Android `boot.img` / `vendor_boot`, Sparse (`simg2img`), `super.img` (`liblp`) & `AVB0` Toolkit

*Unpack and repack Android `boot.img` (v0–v4) & `vendor_boot`, convert sparse `.img` files (`0xED26FF3A`) without loading multi-GB images into RAM, build/extract dynamic `super.img` (`liblp`) partitions, and verify `AVB0` `vbmeta` SHA-256 descriptors natively on Windows, Linux, or macOS*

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

**BootForge** bundles those core Android partition formats into one pure-Python CLI and library. It reads page-aligned boot headers cleanly, compresses/decompresses sparse images (`img2simg`/`simg2img`) with CRC-32 checks, builds and extracts `liblp` dynamic partitions, and verifies `AVB0` SHA-256 descriptors before anything touches fastboot.

---

## 💡 Why BootForge?

| Scattered AOSP C++ Binaries | BootForge |
|---|---|
| Requires compiling/juggling `mkbootimg`, `simg2img`, `lpmake`, & `avbtool` on Windows/WSL | One `pip install` pure-Python stdlib package across Windows, Linux, and macOS |
| Silent padding/alignment corruption when repacking v2 vs v3/v4 boot images | Preserves header version (`0..4`), page boundaries, `cmdline`, `recovery_dtbo`, `dtb`, v4 signature, and SHA-1 image IDs automatically |
| `simg2img` on a 4 GiB `super.img` needs gigabytes of RAM | Streaming sparse codec keeps memory flat (bounded raw-run buffer) |
| Building a `super.img` by hand means computing `liblp` extents and SHA-256 tables | `lp-build` lays out extents, groups and metadata; `lp-extract` pulls one partition back out |
| Flashing tampered `boot.img` fails device verification at boot | Verifies `AVB0` salt + SHA-256 hash descriptors against payload blobs before flashing |

---

## 🏗️ Architecture Explained

```mermaid
flowchart LR
    BIMG["boot.img (v0..v4)<br/>or vendor_boot"] -->|unpack-boot / pack-boot| BI["bootforge.bootimg<br/>Header + Kernel/Ramdisk/DTB<br/>+ Page Alignment"]
    RAW["Raw Partition (.img)"] <-->|raw-to-sparse / sparse-to-raw| SP["bootforge.sparse<br/>0xED26FF3A RAW/FILL/<br/>DONT_CARE + CRC32"]
    PARTS["Dynamic Partitions"] -->|lp-build / lp-inspect / lp-extract| LP["bootforge.lpmeta<br/>liblp Geometry (0x616C4467)<br/>+ Metadata (0x414C5030)"]
    VB["vbmeta.img (AVB0)"] -->|avb-verify| AVB["bootforge.avb<br/>AvbHashDescriptor<br/>Salt + SHA-256 Check"]
```

| Module | Responsibility |
|---|---|
| `bootforge/bootimg.py` | Android `ANDROID!` (v0–v4) & `VNDRBOOT` (`vendor_boot` v3/v4) parser and page-aligned repacker, plus structural verifier |
| `bootforge/sparse.py` | Android sparse (`0xED26FF3A`) encoder/decoder (`RAW`, `FILL`, `DONT_CARE`, `CRC32`) with streaming file APIs and strict bounds checks |
| `bootforge/lpmeta.py` | `liblp` geometry & `LpMetadataHeader` builder/verifier, full `super.img` builder and per-partition extractor |
| `bootforge/avb.py` | Big-endian `AVB0` `vbmeta` parser (property/hashtree/hash/chain descriptors), hash descriptor generator, partition SHA-256 verifier |
| `bootforge/inspector.py` | Unified boot/sparse/super/vbmeta detection and verification |
| `bootforge/gui.py` | Desktop Tkinter (`ttk`) GUI multitool (`bootforge gui` / `bootforge-gui`) |
| `bootforge/__main__.py` | CLI entrypoint (`unpack-boot`, `pack-boot`, `raw-to-sparse`, `sparse-to-raw`, `lp-inspect`, `lp-build`, `lp-extract`, `avb-verify`, `inspect`, `verify`, `gui`) |

---

## ⚙️ Core Logic Explained

1. **Boot & Vendor Boot Version Detection (`bootforge.bootimg`)**: Distinguishes v0–v2 (header 1632/1648/1660 B) from v3/v4 (1580/1584 B) using `header_version` at `0x28` plus `header_size` at `0x14`, and parses `vendor_boot` v3/v4 (2112/2128 B) with its `vendor_ramdisk_table` and `bootconfig` sections. Section sizes are bounds-checked, page sizes validated, and the SHA-1 image ID is recomputed exactly as `mkbootimg` does for the header version in use.
2. **Streaming Sparse Codec (`bootforge.sparse`)**: Scans blocks for constant 32-bit fills (`CHUNK_FILL`), all-zero spans (`CHUNK_DONT_CARE`) and non-uniform data (`CHUNK_RAW`), batching raw runs into bounded chunks, and appends a `CHUNK_CRC32` so decode detects bitrot. Both `*_stream()` variants read/write files chunk by chunk, so multi-GB images stay memory-flat.
3. **liblp Layout Math (`bootforge.lpmeta`)**: Emits geometry checksums, header checksums, per-table offsets, group/block-device records, and linear extents starting at LBA 2048. `build_super_image()` places payloads at the exact extent offsets, `lp-extract` slices them back out, and verification covers both metadata slots, extent overlap and image bounds.
4. **AVB Descriptor Walk (`bootforge.avb`)**: Uses the spec-correct header offsets (`descriptors_offset` at `0x60`, `rollback_index` at `0x70`) and walks auxiliary descriptors, validating each length against the auxiliary block and recomputing `SHA-256(salt || payload)` for verified partitions.

> [!NOTE]
> `bootforge.avb` computes and verifies `AVBHashDescriptor` digests cleanly. Production locked-bootloader RSA signatures (`avbtool make_vbmeta_image --key ...`) require the device vendor/OEM private key; unsigned `vbmeta` images are reported as `signed=False`.

---

## 🚀 How to Use

```powershell
pip install git+https://github.com/DeadFromInside-skibidi/bootforge

# 1. Unpack & repack boot.img / vendor_boot.img (header metadata is kept in boot.json)
bootforge unpack-boot boot.img -o boot_unpacked
bootforge pack-boot boot_unpacked -o boot_repacked.img --cmdline "console=tty0" --os-version 11.0.0
bootforge inspect boot_repacked.img

# 2. Compress/decompress sparse images (streaming, CRC-32 checked)
bootforge raw-to-sparse system.raw.img -o system.sparse.img --block-size 4096
bootforge sparse-to-raw super.img -o super.raw.img

# 3. Build, inspect and extract dynamic super.img partitions
bootforge lp-build -o super.img --partition system_a=system.img --partition vendor_a=vendor.img
bootforge lp-inspect super.img
bootforge lp-extract super.img --partition system_a -o system.extracted.img

# 4. Verify AVB0 vbmeta descriptors against partition payloads
bootforge avb-verify vbmeta.img --part boot=boot_repacked.img

# 5. One-shot verification, JSON for CI, or the desktop GUI
bootforge verify boot_repacked.img super.img vbmeta.img --json
bootforge gui
```

<details>
<summary>📋 Sample Output (<code>bootforge inspect</code> &amp; <code>lp-inspect</code>)</summary>

```text
BOOT OK: v2 page=4096 (kernel=2,048B, ramdisk=4,096B, dtb=1,024B)
liblp 10.2: block_size=4096, slots=2, backup=True
  system_a
  vendor_a
```

</details>

---

## 📖 CLI Reference

| Command | Options | Purpose |
|---|---|---|
| `bootforge unpack-boot <img>` | `-o <dir>` *(req)* | Extract `kernel`, `ramdisk`, `second`, `recovery_dtbo`, `dtb`, `signature`, `vendor_ramdisk_table`, `bootconfig`, `cmdline.txt` and `boot.json` |
| `bootforge pack-boot <dir>` | `-o <out.img>` *(req)*, `--header-version`, `--page-size`, `--cmdline`, `--name`, `--os-version`, `--dtb-addr`, `--vendor` | Assemble a page-aligned `boot.img` or `vendor_boot.img` from unpacked components |
| `bootforge raw-to-sparse <raw>` | `-o <out.img>` *(req)*, `--block-size`, `--no-crc` | Stream-encode raw image into Android `0xED26FF3A` sparse format + CRC-32 |
| `bootforge sparse-to-raw <sparse>` | `-o <out.img>` *(req)* | Stream-decode sparse image back to raw with CRC-32 and bounds checks |
| `bootforge lp-inspect <super>` | `--json` | Verify `liblp` geometry/tables SHA-256 and list partitions/groups |
| `bootforge lp-build` | `-o <super.img>` *(req)*, `--partition NAME=FILE` *(req, repeatable)*, `--group`, `--block-size`, `--super-size`, `--json` | Build a flashable `super.img` with metadata + payloads |
| `bootforge lp-extract <super>` | `--partition <name>` *(req)*, `-o <out>` *(req)* | Extract one partition from a `super.img` |
| `bootforge avb-verify <vbmeta>` | `--part NAME=FILE` (repeatable), `--json` | Inspect `AVB0` descriptors and verify `SHA-256(salt + payload)` |
| `bootforge inspect <file>` | `--json` | Detect and verify boot/vendor_boot, sparse, super, or vbmeta |
| `bootforge verify <files...>` | `--part NAME=FILE`, `--json` | Verify one or more images (and vbmeta descriptors when `--part` is given) |
| `bootforge gui` | — | Launch the Windows/macOS/Linux Tkinter GUI multitool |

---

## 🤖 GitHub Actions CI Recipe

```yaml
- name: Repack & verify custom Android boot image
  run: |
    pip install git+https://github.com/DeadFromInside-skibidi/bootforge
    bootforge pack-boot boot_dir -o dist/boot.img --header-version 3
    bootforge raw-to-sparse dist/boot.img -o dist/boot.sparse.img
    bootforge verify dist/boot.img dist/boot.sparse.img --json
```

---

## 🛠️ Troubleshooting & FAQ

<details>
<summary><strong>Verification Scope</strong></summary>

Tested offline via synthetic boot images (v0–v4), vendor_boot v3/v4 with ramdisk table + bootconfig, multi-block zero/fill/raw sparse round-trips (including streaming), `liblp` build/inspect/extract, and `AVB0` hash/hashtree/property descriptor tests; test device-specific partitions against unlocked hardware before flashing permanently.

</details>

<details>
<summary><strong>Is my vbmeta signature checked?</strong></summary>

BootForge verifies the *hash descriptors* (the partition digests that AVB checks at boot) and reports whether a signature/public key is present. It does not chain to a vendor RSA key, so a locked bootloader will still reject modified images unless you sign them with the OEM key.

</details>

<details>
<summary><strong>Why is my repacked boot.img a different size?</strong></summary>

Section sizes are page-aligned exactly like `mkbootimg`. If the source had trailing bytes (for example an AVB footer), `inspect` reports them as `trailing_bytes` and they are not copied into the repack.

</details>

---

## 🧪 Development & Testing

```powershell
git clone https://github.com/DeadFromInside-skibidi/bootforge
cd bootforge
pip install -e .
python -m unittest discover -s tests -v
bootforge gui
```

## 📄 License

[MIT](LICENSE)
