# Contributing to BootForge

Thanks for helping improve **BootForge**! Keep boot header repacking, sparse compression, `liblp`, and `AVB0` checks strictly deterministic and stdlib-only.

## Setup

```powershell
git clone https://github.com/DeadFromInside-skibidi/bootforge
cd bootforge
pip install -e .
python -m unittest discover -s tests -v
bootforge gui
```

## Codebase Map

| Module | Role |
|---|---|
| `bootforge/bootimg.py` | `ANDROID!` (v0–v4) & `VNDRBOOT` (v3/v4) parser, repacker and verifier |
| `bootforge/sparse.py` | Sparse `0xED26FF3A` encoder/decoder (bytes + streaming) with CRC-32 |
| `bootforge/lpmeta.py` | `liblp` geometry/tables builder, verifier, `super.img` build/extract |
| `bootforge/avb.py` | Big-endian `AVB0` vbmeta parser, descriptors and hash verification |
| `bootforge/inspector.py` | Unified image detection and verification |
| `bootforge/gui.py` | Tkinter (`ttk`) desktop multitool |
| `bootforge/__main__.py` | `bootforge` CLI entrypoint |

## Guidelines

- **No new dependencies**: Python standard library only.
- **Use the AOSP field offsets**: when adding a header field, read `bootimg.h`/`avbtool.py`/`liblp` definitions and note the byte offset in a comment; never infer offsets from an earlier struct.
- **Bounds-check before slicing**: raise `ValueError` with the section name, offset and size. No `struct.error`, `IndexError` or silently short reads.
- **Stream large data**: anything that can be a multi-GB `super.img` must work with `*_stream()` file APIs; keep memory bounded.
- **Verify what you write**: `verify_*()` helpers must parse the produced image back (including CRC/SHA-256) and be covered by a test that tampers with one byte.
- **Keep CLI, GUI, README and CHANGELOG in sync** for every user-visible change.
