# Contributing to BootForge

Thanks for helping improve **BootForge**! Keep boot header repacking, sparse compression, `liblp`, and `AVB0` checks strictly deterministic and stdlib-only.

## Setup

```powershell
git clone https://github.com/DeadFromInside-skibidi/bootforge
cd bootforge
pip install -e .
python -m unittest discover -s tests -v
```

## Codebase Map

| Module | Role |
|---|---|
| `bootforge/bootimg.py` | `ANDROID!` (v0–v4) & `VNDRBOOT` parser & repacker |
| `bootforge/sparse.py` | Sparse `0xED26FF3A` encoder & CRC-checked decoder |
| `bootforge/lpmeta.py` | Dynamic partitions `liblp` geometry & tables builder/verifier |
| `bootforge/avb.py` | Big-endian `AVB0` vbmeta & hash descriptor verifier |
| `bootforge/__main__.py` | `bootforge` CLI entrypoint |
