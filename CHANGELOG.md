# Changelog

## 0.1.0

Initial public release.

### Added
- `ANDROID!` v0–v4 & `VNDRBOOT` (`vendor_boot`) unpack/pack implementation (`bootforge.bootimg`).
- Android Sparse (`0xED26FF3A`) compressor & CRC-32 checked decompressor (`bootforge.sparse`).
- `super.img` `liblp` geometry + metadata SHA-256 builder and parser (`bootforge.lpmeta`).
- `AVB0` vbmeta hash descriptor builder & partition digest verifier (`bootforge.avb`).
