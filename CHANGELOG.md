# Changelog

## 0.2.0

Correctness, safety and usability release: spec-exact AVB/vendor_boot offsets, streaming
sparse conversion, real `super.img` build/extract, verification everywhere, and a GUI.

### Fixed
- **`vendor_boot` header parsing (`bootforge.bootimg`)**: the header is now decoded with the correct field order (`header_version, page_size, kernel_addr, ramdisk_addr, vendor_ramdisk_size, cmdline[2048], tags_addr, name[16], header_size, dtb_size, dtb_addr`) — the previous code read the 6th dword as part of the header, shifting `cmdline`, `name` and `dtb` by 4 bytes. v4 `vendor_ramdisk_table` and `bootconfig` sections are parsed and preserved.
- **AVB0 header offsets (`bootforge.avb`)**: `descriptors_offset/size` are read/written at `0x60` (96) and `rollback_index/flags/rollback_index_location` at `0x70` (112). The old code used `84`/`116`, so real `avbtool` images were misparsed and generated images had corrupt header fields.
- **Boot image validity (`bootforge.bootimg`)**: page sizes are validated (power of two, ≥ header size), section sizes are bounds-checked so truncated images raise `ValueError` instead of returning short kernel/ramdisk data, `recovery_dtbo` is placed and re-skipped for v1/v2, `header_size` is written for v1/v2, v4 `signature_size`/signature section round-trips, and the SHA-1 image ID follows `mkbootimg` per header version.
- **cmdline split (`bootforge.bootimg`)**: v0–v2 `cmdline[512]` + `extra_cmdline[1024]` no longer drop byte 511; up to the full 1536 bytes round-trip.
- **Sparse decoding (`bootforge.sparse`)**: chunk headers, payload sizes, block totals, trailing bytes and CRC-32 are validated; truncated or unknown chunks raise clear errors instead of `struct.error`/silent short reads. `raw_to_sparse()` now reports an actionable error for an invalid block size.
- **liblp metadata (`bootforge.lpmeta`)**: partition/group names are validated (non-empty, unique, ≤ 36 bytes), partition payloads must fit `super_size`, geometry/header/table sizes and offsets are bounds-checked, partition→group indices, extent ranges and overlapping extents are validated, and both metadata slots are compared.
- **`lp-extract` extent addressing**: extents are read at `extent_table_offset + index * entry_size`; partitions were previously sliced from the wrong offset.

### Added
- `bootforge verify` / `bootforge inspect` for boot/vendor_boot, sparse, super and vbmeta images, with `--json`.
- `bootforge lp-build` (metadata + payloads → flashable `super.img`) and `bootforge lp-extract`.
- `bootforge raw-to-sparse` / `sparse-to-raw` now stream file-to-file (multi-GB `super.img` no longer needs to fit in RAM); `--block-size` and `--no-crc` options.
- `pack-boot` reads `boot.json` written by `unpack-boot` (header version, page size, name, os_version, dtb_addr), supports `--os-version` (`11.2.3` or packed integer), `--dtb-addr`, `--name`, `--vendor`, and errors on a missing kernel/ramdisk.
- `verify_boot_img()`, `verify_sparse()`, `verify_super_image()`, `describe_vbmeta()`, `build_super_image()`, `extract_super_partition()`, `raw_to_sparse_stream()` and `sparse_to_raw_stream()` library APIs.
- AVB descriptor reporting for property, hashtree, hash and chain partitions, plus signature/public-key presence.
- `bootforge/inspector.py`, `bootforge/gui.py` and the `bootforge gui` / `bootforge-gui` Tkinter multitool (Boot Image, Sparse, super.img, AVB tabs).
- Tests expanded from 2 to 14 (all header versions, vendor_boot v3/v4, streaming sparse, corruption detection, super build/extract/tamper, AVB offsets/hashtree, CLI end-to-end).

## 0.1.0

Initial public release.

### Added
- `ANDROID!` v0–v4 & `VNDRBOOT` (`vendor_boot`) unpack/pack implementation (`bootforge.bootimg`).
- Android Sparse (`0xED26FF3A`) compressor & CRC-32 checked decompressor (`bootforge.sparse`).
- `super.img` `liblp` geometry + metadata SHA-256 builder and parser (`bootforge.lpmeta`).
- `AVB0` vbmeta hash descriptor builder & partition digest verifier (`bootforge.avb`).
