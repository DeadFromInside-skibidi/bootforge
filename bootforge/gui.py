"""
bootforge.gui — Lightweight Desktop Tkinter Multitool
=====================================================
Provides a clean, Windows-10-style tabbed dialog UI (``ttk``) for:
1. Unpacking & repacking ``boot.img`` / ``vendor_boot.img``
2. Raw ⇄ Android sparse conversion
3. Inspecting/building ``super.img`` (liblp) metadata
4. Verifying ``AVB0`` vbmeta hash descriptors
"""

from __future__ import annotations

import json
import os
import sys
import traceback

from . import __version__
from .avb import describe_vbmeta, parse_and_verify_vbmeta
from .bootimg import BootImage, pack_boot_img, unpack_boot_img
from .inspector import inspect_target
from .lpmeta import build_super_image, parse_super_metadata
from .sparse import raw_to_sparse_stream, sparse_to_raw_stream

_UNPACK_FILES = (
    "kernel",
    "ramdisk",
    "second",
    "recovery_dtbo",
    "dtb",
    "signature",
    "vendor_ramdisk_table",
    "bootconfig",
)


def launch_gui() -> None:
    """Launch the Tkinter desktop GUI for BootForge."""
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "Tkinter is not available in this Python installation; use the CLI commands instead."
        ) from exc

    root = tk.Tk()
    root.title(f"BootForge {__version__} — Android boot / sparse / super / AVB Tool")
    root.geometry("900x640")
    root.minsize(780, 560)

    style = ttk.Style(root)
    for theme in ("vista", "xpnative", "clam"):
        if theme in style.theme_names():
            style.theme_use(theme)
            break

    status_var = tk.StringVar(value="Ready")
    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=10, pady=(10, 4))

    def make_log(parent, height=12):
        frame = ttk.Frame(parent)
        box = tk.Text(frame, height=height, wrap="word", state="disabled", font=("Consolas", 9))
        vsb = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
        box.configure(yscrollcommand=vsb.set)
        box.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        return frame, box

    def log_to(box, msg):
        box.configure(state="normal")
        box.insert("end", msg + "\n")
        box.see("end")
        box.configure(state="disabled")

    # ------------------------------------------------------------------ #
    # Tab 1: boot.img / vendor_boot
    # ------------------------------------------------------------------ #
    tab_boot = ttk.Frame(nb, padding=10)
    nb.add(tab_boot, text="Boot Image")

    boot_var = tk.StringVar()
    brow = ttk.Frame(tab_boot)
    brow.pack(fill="x", pady=(0, 8))
    ttk.Label(brow, text="Boot image:").pack(side="left", padx=(0, 6))
    ttk.Entry(brow, textvariable=boot_var).pack(side="left", fill="x", expand=True, padx=(0, 6))

    boot_log_frame, boot_log = make_log(tab_boot, height=9)
    boot_log_frame.pack(fill="both", expand=True, pady=(0, 8))

    unpack_box = ttk.LabelFrame(tab_boot, text="Unpack", padding=10)
    unpack_box.pack(fill="x", pady=(0, 8))
    out_dir_var = tk.StringVar(value="boot_unpacked")
    ttk.Label(unpack_box, text="Output folder:").pack(side="left", padx=(0, 6))
    ttk.Entry(unpack_box, textvariable=out_dir_var).pack(side="left", fill="x", expand=True, padx=(0, 6))

    def _show_boot(path=None):
        if path == "":
            return
        target = (boot_var.get() if path is None else path).strip()
        if not target:
            return
        boot_var.set(target)
        try:
            info = inspect_target(target)
            boot_log.configure(state="normal")
            boot_log.delete("1.0", "end")
            boot_log.configure(state="disabled")
            log_to(boot_log, f"File: {target} ({info['size']:,} B)")
            log_to(
                boot_log,
                f"{info.get('image_kind', info['kind'])} v{info['header_version']} | "
                f"page={info['page_size']} | header={info['header_size']} B | name={info['name']!r}",
            )
            log_to(boot_log, f"OS version: {info['os_version']}  cmdline: {info['cmdline']!r}")
            for name, size in info["sections"].items():
                if size:
                    log_to(boot_log, f"  {name:<22}{size:>12,} B")
            if info.get("id_matches") is not None:
                log_to(boot_log, f"SHA-1 image ID matches header: {info['id_matches']}")
            if info["trailing_bytes"]:
                log_to(boot_log, f"Trailing bytes after last section: {info['trailing_bytes']:,}")
            status_var.set(f"Inspected {os.path.basename(target)}")
        except Exception as exc:
            messagebox.showerror("Boot Image Error", str(exc), parent=root)
            status_var.set("Boot inspection failed")

    def _unpack():
        target = boot_var.get().strip()
        if not target:
            messagebox.showwarning("Missing Image", "Select a boot.img or vendor_boot.img first.", parent=root)
            return
        try:
            with open(target, "rb") as fh:
                img = unpack_boot_img(fh.read())
            out = out_dir_var.get().strip() or "boot_unpacked"
            os.makedirs(out, exist_ok=True)
            for name in _UNPACK_FILES:
                blob = getattr(img, name)
                if blob:
                    with open(os.path.join(out, name), "wb") as fh:
                        fh.write(blob)
            with open(os.path.join(out, "cmdline.txt"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(img.cmdline + "\n")
            with open(os.path.join(out, "boot.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "kind": img.kind,
                        "header_version": img.header_version,
                        "page_size": img.page_size,
                        "name": img.name,
                        "os_version": img.os_version,
                        "dtb_addr": img.dtb_addr,
                    },
                    fh,
                    indent=2,
                )
            log_to(boot_log, f"Unpacked {img.kind} v{img.header_version} -> {out}")
            status_var.set("Unpacked boot image")
        except Exception as exc:
            log_to(boot_log, f"[ERROR] {exc}\n{traceback.format_exc(limit=2)}")
            status_var.set("Unpack failed")
            messagebox.showerror("Unpack Failed", str(exc), parent=root)

    def _repack():
        src = out_dir_var.get().strip()
        if not src or not os.path.isdir(src):
            messagebox.showwarning("Missing Folder", "Unpack a boot image first (or pick an unpacked folder).", parent=root)
            return
        try:
            meta = {}
            meta_path = os.path.join(src, "boot.json")
            if os.path.isfile(meta_path):
                with open(meta_path, "r", encoding="utf-8-sig") as fh:
                    meta = json.load(fh)

            def rd(name):
                fp = os.path.join(src, name)
                if not os.path.isfile(fp):
                    return b""
                with open(fp, "rb") as fh:
                    return fh.read()

            cmd = ""
            cmd_path = os.path.join(src, "cmdline.txt")
            if os.path.isfile(cmd_path):
                with open(cmd_path, "r", encoding="utf-8-sig") as fh:
                    cmd = fh.read().strip()
            vendor = meta.get("kind") == "vendor_boot"
            img = BootImage(
                header_version=int(meta.get("header_version") or (3 if vendor else 2)),
                page_size=int(meta.get("page_size") or 4096),
                cmdline=cmd,
                name=str(meta.get("name") or ""),
                os_version=int(meta.get("os_version") or 0),
                kernel=rd("kernel"),
                ramdisk=rd("ramdisk"),
                second=rd("second"),
                dtb=rd("dtb"),
                recovery_dtbo=rd("recovery_dtbo"),
                signature=rd("signature"),
                vendor_ramdisk_table=rd("vendor_ramdisk_table"),
                bootconfig=rd("bootconfig"),
                dtb_addr=int(meta.get("dtb_addr") or 0x01F00000),
                kind="vendor_boot" if vendor else "boot",
            )
            out = filedialog.asksaveasfilename(parent=root, title="Save repacked image", initialfile="boot.img")
            if not out:
                return
            raw = pack_boot_img(img)
            with open(out, "wb") as fh:
                fh.write(raw)
            log_to(boot_log, f"Packed {img.kind} v{img.header_version} -> {out} ({len(raw):,} B)")
            _show_boot(out)
        except Exception as exc:
            status_var.set("Repack failed")
            messagebox.showerror("Repack Failed", str(exc), parent=root)

    bbtns = ttk.Frame(tab_boot)
    bbtns.pack(fill="x")
    ttk.Button(
        bbtns,
        text="Open Image...",
        command=lambda: _show_boot(
            filedialog.askopenfilename(
                parent=root,
                title="Select boot.img / vendor_boot.img",
                filetypes=[("Android boot images", "*.img"), ("All files", "*.*")],
            )
        ),
    ).pack(side="left", padx=(0, 6))
    ttk.Button(bbtns, text="Inspect", command=_show_boot).pack(side="left", padx=(0, 6))
    ttk.Button(bbtns, text="Unpack", command=_unpack).pack(side="left", padx=(0, 6))
    ttk.Button(bbtns, text="Repack As...", command=_repack).pack(side="left")

    # ------------------------------------------------------------------ #
    # Tab 2: sparse
    # ------------------------------------------------------------------ #
    tab_sp = ttk.Frame(nb, padding=10)
    nb.add(tab_sp, text="Sparse")

    sp_var = tk.StringVar()
    sp_top = ttk.Frame(tab_sp)
    sp_top.pack(fill="x", pady=(0, 8))
    ttk.Label(sp_top, text="Image:").pack(side="left", padx=(0, 6))
    ttk.Entry(sp_top, textvariable=sp_var).pack(side="left", fill="x", expand=True, padx=(0, 6))
    block_var = tk.StringVar(value="4096")
    ttk.Label(sp_top, text="Block:").pack(side="left", padx=(0, 6))
    ttk.Entry(sp_top, textvariable=block_var, width=8).pack(side="left")

    sp_log_frame, sp_log = make_log(tab_sp)
    sp_log_frame.pack(fill="both", expand=True, pady=(0, 8))

    def _sparse_to_raw():
        target = sp_var.get().strip()
        if not target:
            return
        out = filedialog.asksaveasfilename(parent=root, title="Save raw image", initialfile="raw.img")
        if not out:
            return
        try:
            with open(target, "rb") as src, open(out, "wb") as dst:
                info = sparse_to_raw_stream(src, dst)
            log_to(sp_log, f"Decoded {target} -> {out} ({info['bytes']:,} B, {info['chunks']} chunks)")
            status_var.set("Sparse decoded")
        except Exception as exc:
            status_var.set("Sparse decode failed")
            messagebox.showerror("Sparse Error", str(exc), parent=root)

    def _raw_to_sparse():
        target = sp_var.get().strip()
        if not target:
            return
        out = filedialog.asksaveasfilename(parent=root, title="Save sparse image", initialfile="sparse.img")
        if not out:
            return
        try:
            block = int(block_var.get())
            with open(target, "rb") as src, open(out, "wb") as dst:
                info = raw_to_sparse_stream(src, dst, block)
                size = dst.tell()
            log_to(sp_log, f"Encoded {target} -> {out} ({size:,} B, {info['chunks']} chunks)")
            status_var.set("Sparse encoded")
        except Exception as exc:
            status_var.set("Sparse encode failed")
            messagebox.showerror("Sparse Error", str(exc), parent=root)

    sbtns = ttk.Frame(tab_sp)
    sbtns.pack(fill="x")
    ttk.Button(
        sbtns,
        text="Open Image...",
        command=lambda: sp_var.set(
            filedialog.askopenfilename(
                parent=root,
                title="Select raw or sparse image",
                filetypes=[("Android images", "*.img *.raw"), ("All files", "*.*")],
            )
            or sp_var.get()
        ),
    ).pack(side="left", padx=(0, 6))
    ttk.Button(sbtns, text="Raw → Sparse", command=_raw_to_sparse).pack(side="left", padx=(0, 6))
    ttk.Button(sbtns, text="Sparse → Raw", command=_sparse_to_raw).pack(side="left")

    # ------------------------------------------------------------------ #
    # Tab 3: super.img
    # ------------------------------------------------------------------ #
    tab_sup = ttk.Frame(nb, padding=10)
    nb.add(tab_sup, text="super.img")

    sup_var = tk.StringVar()
    sup_top = ttk.Frame(tab_sup)
    sup_top.pack(fill="x", pady=(0, 8))
    ttk.Label(sup_top, text="super.img:").pack(side="left", padx=(0, 6))
    ttk.Entry(sup_top, textvariable=sup_var).pack(side="left", fill="x", expand=True, padx=(0, 6))

    sup_log_frame, sup_log = make_log(tab_sup, height=8)
    sup_log_frame.pack(fill="x", pady=(0, 8))

    lp_box = ttk.LabelFrame(tab_sup, text="Build super.img from partition files", padding=10)
    lp_box.pack(fill="both", expand=True)
    part_var = tk.StringVar(value="system_a")
    file_var = tk.StringVar()
    group_var = tk.StringVar(value="default")
    parts: list = []

    ttk.Label(lp_box, text="Partition name:").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=3)
    ttk.Entry(lp_box, textvariable=part_var, width=22).grid(row=0, column=1, sticky="w", pady=3)
    ttk.Label(lp_box, text="Payload:").grid(row=0, column=2, sticky="w", padx=(0, 6), pady=3)
    ttk.Entry(lp_box, textvariable=file_var).grid(row=0, column=3, sticky="ew", pady=3)
    ttk.Button(
        lp_box,
        text="Browse...",
        command=lambda: file_var.set(
            filedialog.askopenfilename(parent=root, title="Select partition payload") or file_var.get()
        ),
    ).grid(row=0, column=4, sticky="w", padx=(6, 0))
    ttk.Label(lp_box, text="Group:").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=3)
    ttk.Entry(lp_box, textvariable=group_var, width=22).grid(row=1, column=1, sticky="w", pady=3)
    lp_box.columnconfigure(3, weight=1)

    part_list = tk.Listbox(lp_box, height=5)
    part_list.grid(row=2, column=0, columnspan=5, sticky="ew", pady=(6, 6))

    def _add_part():
        name = part_var.get().strip()
        path = file_var.get().strip()
        if not name or not path or not os.path.isfile(path):
            messagebox.showwarning("Missing Input", "Enter a partition name and pick an existing file.", parent=root)
            return
        parts.append((name, path))
        part_list.insert("end", f"{name}  <-  {path} ({os.path.getsize(path):,} B)")
        status_var.set(f"Added {name}")

    def _remove_part():
        sel = part_list.curselection()
        if not sel:
            return
        idx = sel[0]
        part_list.delete(idx)
        removed = parts.pop(idx)
        status_var.set(f"Removed {removed[0]}")

    def _clear_parts():
        parts.clear()
        part_list.delete(0, "end")
        status_var.set("Cleared partition list")

    def _build_super():
        if not parts:
            messagebox.showwarning("No Partitions", "Add at least one partition payload.", parent=root)
            return
        out = filedialog.asksaveasfilename(parent=root, title="Save super.img", initialfile="super.img")
        if not out:
            return
        try:
            payloads = []
            for name, path in parts:
                with open(path, "rb") as fh:
                    payloads.append((name, fh.read()))
            raw = build_super_image(payloads, group=group_var.get().strip() or "default")
            with open(out, "wb") as fh:
                fh.write(raw)
            info = parse_super_metadata(raw)
            log_to(sup_log, f"Built {out} ({len(raw):,} B)")
            for name in info["partitions"]:
                log_to(sup_log, f"  {name}")
            status_var.set("super.img built")
        except Exception as exc:
            status_var.set("super.img build failed")
            messagebox.showerror("Build Failed", str(exc), parent=root)

    def _inspect_super(path=None):
        if path == "":
            return
        target = (sup_var.get() if path is None else path).strip()
        if not target:
            return
        sup_var.set(target)
        try:
            with open(target, "rb") as fh:
                info = parse_super_metadata(fh.read())
            sup_log.configure(state="normal")
            sup_log.delete("1.0", "end")
            sup_log.configure(state="disabled")
            log_to(
                sup_log,
                f"liblp {info['version']} | block={info['block_size']} | slots={info['slots']} | "
                f"backup={info['backup_slot_ok']}",
            )
            for name in info["partitions"]:
                log_to(sup_log, f"  {name}")
            status_var.set(f"Inspected {os.path.basename(target)}")
        except Exception as exc:
            status_var.set("super.img inspection failed")
            messagebox.showerror("super.img Error", str(exc), parent=root)

    lbtns = ttk.Frame(lp_box)
    lbtns.grid(row=3, column=0, columnspan=5, sticky="ew")
    ttk.Button(lbtns, text="Add Partition", command=_add_part).pack(side="left", padx=(0, 6))
    ttk.Button(lbtns, text="Remove Selected", command=_remove_part).pack(side="left", padx=(0, 6))
    ttk.Button(lbtns, text="Clear", command=_clear_parts).pack(side="left", padx=(0, 12))
    ttk.Button(lbtns, text="Build super.img...", command=_build_super).pack(side="left", padx=(0, 6))
    ttk.Button(
        lbtns,
        text="Inspect super.img...",
        command=lambda: _inspect_super(
            filedialog.askopenfilename(parent=root, title="Select super.img", filetypes=[("Android images", "*.img"), ("All files", "*.*")])
        ),
    ).pack(side="left")

    # ------------------------------------------------------------------ #
    # Tab 4: AVB
    # ------------------------------------------------------------------ #
    tab_avb = ttk.Frame(nb, padding=10)
    nb.add(tab_avb, text="AVB / vbmeta")

    vb_var = tk.StringVar()
    avb_top = ttk.Frame(tab_avb)
    avb_top.pack(fill="x", pady=(0, 8))
    ttk.Label(avb_top, text="vbmeta:").pack(side="left", padx=(0, 6))
    ttk.Entry(avb_top, textvariable=vb_var).pack(side="left", fill="x", expand=True, padx=(0, 6))

    part_spec_var = tk.StringVar(value="boot")
    part_file_var = tk.StringVar()
    avb_log_frame, avb_log = make_log(tab_avb, height=10)
    avb_log_frame.pack(fill="both", expand=True, pady=(0, 8))

    pbox = ttk.Frame(tab_avb)
    pbox.pack(fill="x")
    ttk.Label(pbox, text="Partition:").pack(side="left", padx=(0, 6))
    ttk.Entry(pbox, textvariable=part_spec_var, width=16).pack(side="left", padx=(0, 6))
    ttk.Entry(pbox, textvariable=part_file_var).pack(side="left", fill="x", expand=True, padx=(0, 6))
    ttk.Button(
        pbox,
        text="Browse...",
        command=lambda: part_file_var.set(
            filedialog.askopenfilename(parent=root, title="Select partition payload") or part_file_var.get()
        ),
    ).pack(side="left")

    def _avb_verify():
        target = vb_var.get().strip()
        if not target:
            return
        try:
            with open(target, "rb") as fh:
                vb = fh.read()
            parts = {}
            if part_spec_var.get().strip() and part_file_var.get().strip():
                name = part_spec_var.get().strip()
                with open(part_file_var.get().strip(), "rb") as fh:
                    parts[name] = fh.read()
            info = parse_and_verify_vbmeta(vb, parts) if parts else describe_vbmeta(vb)
            avb_log.configure(state="normal")
            avb_log.delete("1.0", "end")
            avb_log.configure(state="disabled")
            log_to(
                avb_log,
                f"AVB0 {info['version']} | algorithm={info['algorithm_type']} | "
                f"release={info['release']!r} | signed={info['signed']}",
            )
            for desc in info["descriptor_list"]:
                label = desc.get("partition") or desc.get("key") or ""
                log_to(avb_log, f"  {desc['tag_name']:<8} {label} ({desc['size']} B)")
            if parts:
                log_to(avb_log, f"Verified: {', '.join(info['verified_partitions']) or 'none'}")
            status_var.set("vbmeta verified")
        except Exception as exc:
            messagebox.showerror("AVB Error", str(exc), parent=root)
            status_var.set("vbmeta verification failed")

    abtns = ttk.Frame(tab_avb)
    abtns.pack(fill="x")
    ttk.Button(
        abtns,
        text="Open vbmeta...",
        command=lambda: vb_var.set(
            filedialog.askopenfilename(parent=root, title="Select vbmeta image", filetypes=[("Android images", "*.img"), ("All files", "*.*")])
            or vb_var.get()
        ),
    ).pack(side="left", padx=(0, 6))
    ttk.Button(abtns, text="Verify", command=_avb_verify).pack(side="left")

    status_bar = ttk.Label(root, textvariable=status_var, relief="sunken", anchor="w", padding=(8, 3))
    status_bar.pack(fill="x", side="bottom")

    root.mainloop()


if __name__ == "__main__":  # pragma: no cover
    try:
        launch_gui()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
