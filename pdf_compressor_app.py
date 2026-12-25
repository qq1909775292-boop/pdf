#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PDF 轻压（Tkinter 超轻量纯离线版 · 内网 Win10/11 全兼容）
=========================================================
特性：
- 100% 纯离线运行，零联网 / 零 CDN / 零 PyQt6 依赖（兼容 Win10 1809 LTSC）
- 基于 PyMuPDF (fitz) + Pillow + Python 自带 tkinter
- 支持批量添加 PDF 文件、多线程后台压缩（界面不卡顿）
- 支持两种压缩模式：
  1. 图像重采样（强力瘦身）：极度/推荐/轻度预设、自定义 DPI/JPEG 质量、黑白灰度
  2. 无损结构优化（保留可选文字）：garbage=4 + deflate 清理冗余对象与元数据
- 支持自定义输出后缀，一键打开输出文件夹

运行方式：
    pip install PyMuPDF Pillow
    python pdf_compressor_app.py
"""

import io
import os
import sys
import subprocess
import threading
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    import windnd
except Exception:
    windnd = None

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    kb = size / 1024.0
    if kb < 1024:
        return f"{kb:.0f} KB" if kb >= 100 else f"{kb:.1f} KB"
    return f"{kb / 1024.0:.2f} MB"


class PdfCompressorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("PDF 轻压 · 内网纯离线版")
        self.root.geometry("960x620")
        self.root.minsize(780, 500)
        self.root.configure(bg="#F8FAFC")

        self.files = []  # list of dict: {path, size, out_path, out_size, iid}
        self.running = False

        # 状态变量
        self.mode_var = tk.StringVar(value="raster")
        self.quality_var = tk.IntVar(value=65)
        self.dpi_var = tk.IntVar(value=120)
        self.gray_var = tk.BooleanVar(value=False)
        self.meta_var = tk.BooleanVar(value=True)
        self.suffix_var = tk.StringVar(value="_compressed")
        self.output_dir_var = tk.StringVar(value="")

        self.setup_style()
        self.build_ui()
        self.setup_drag_drop()

    def setup_style(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Treeview", rowheight=28, font=("Microsoft YaHei", 9), background="#FFFFFF", fieldbackground="#FFFFFF")
        style.configure("Treeview.Heading", font=("Microsoft YaHei", 9, "bold"), background="#F1F5F9", foreground="#334155")
        style.configure("Horizontal.TProgressbar", thickness=10, background="#2563EB", troughcolor="#E2E8F0")

    def build_ui(self):
        # 顶部标题栏
        header = tk.Frame(self.root, bg="#FFFFFF", bd=0, highlightthickness=1, highlightbackground="#E2E8F0")
        header.pack(fill=tk.X)

        h_in = tk.Frame(header, bg="#FFFFFF")
        h_in.pack(fill=tk.X, padx=20, pady=12)

        left_h = tk.Frame(h_in, bg="#FFFFFF")
        left_h.pack(side=tk.LEFT)
        tk.Label(left_h, text="PDF 轻压 · 内网纯离线版", font=("Microsoft YaHei", 15, "bold"), bg="#FFFFFF", fg="#0F172A").pack(anchor="w")
        tk.Label(left_h, text="100% 本地离线运算 · 无需联网 · 无需安装 Python", font=("Microsoft YaHei", 9), bg="#FFFFFF", fg="#64748B").pack(anchor="w")

        tk.Label(
            h_in, text="● 离线就绪", font=("Microsoft YaHei", 9, "bold"),
            bg="#ECFDF5", fg="#047857", padx=12, pady=5,
            highlightthickness=1, highlightbackground="#A7F3D0"
        ).pack(side=tk.RIGHT)

        # 主体分栏
        body = tk.Frame(self.root, bg="#F8FAFC")
        body.pack(fill=tk.BOTH, expand=True, padx=18, pady=16)

        # 左侧列表区
        left = tk.Frame(body, bg="#F8FAFC")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 14))

        bar = tk.Frame(left, bg="#F8FAFC")
        bar.pack(fill=tk.X, pady=(0, 10))

        self.btn_add = tk.Button(
            bar, text="＋ 添加 PDF 文件", font=("Microsoft YaHei", 9, "bold"),
            bg="#2563EB", fg="#FFFFFF", activebackground="#1D4ED8", activeforeground="#FFFFFF",
            relief="flat", padx=14, pady=7, command=self.choose_files, cursor="hand2"
        )
        self.btn_add.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_clear = tk.Button(
            bar, text="清空列表", font=("Microsoft YaHei", 9),
            bg="#FFFFFF", fg="#334155", relief="solid", bd=1,
            padx=12, pady=6, command=self.clear_files, cursor="hand2"
        )
        self.btn_clear.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_open_dir = tk.Button(
            bar, text="打开输出文件夹", font=("Microsoft YaHei", 9),
            bg="#FFFFFF", fg="#334155", relief="solid", bd=1,
            padx=12, pady=6, command=self.open_last_folder, state="disabled", cursor="hand2"
        )
        self.btn_open_dir.pack(side=tk.LEFT)

        # 表格
        tbl_frame = tk.Frame(left, bg="#FFFFFF", highlightthickness=1, highlightbackground="#E2E8F0")
        tbl_frame.pack(fill=tk.BOTH, expand=True)

        cols = ("name", "orig", "comp", "ratio", "status")
        self.tree = ttk.Treeview(tbl_frame, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("name", text="文件名")
        self.tree.heading("orig", text="原始大小")
        self.tree.heading("comp", text="压缩后")
        self.tree.heading("ratio", text="体积变化")
        self.tree.heading("status", text="状态")
        self.tree.column("name", width=260, anchor="w")
        self.tree.column("orig", width=85, anchor="center")
        self.tree.column("comp", width=85, anchor="center")
        self.tree.column("ratio", width=80, anchor="center")
        self.tree.column("status", width=130, anchor="center")

        sb = ttk.Scrollbar(tbl_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<Double-1>", self.on_row_double_click)
        self.tree.bind("<Button-3>", self.on_row_right_click)

        # 底部按钮与进度条
        foot = tk.Frame(left, bg="#F8FAFC")
        foot.pack(fill=tk.X, pady=(10, 4))

        self.summary_lbl = tk.Label(
            foot, text="可直接将 PDF 文件拖入窗口，或点击左上角「添加 PDF 文件」。",
            font=("Microsoft YaHei", 9), bg="#F8FAFC", fg="#475569"
        )
        self.summary_lbl.pack(side=tk.LEFT)

        self.btn_start = tk.Button(
            foot, text="开始压缩全部", font=("Microsoft YaHei", 10, "bold"),
            bg="#059669", fg="#FFFFFF", activebackground="#047857", activeforeground="#FFFFFF",
            relief="flat", padx=20, pady=7, command=self.start_compress, cursor="hand2"
        )
        self.btn_start.pack(side=tk.RIGHT)

        self.progress = ttk.Progressbar(left, mode="determinate", maximum=100, style="Horizontal.TProgressbar")
        self.progress.pack(fill=tk.X, pady=(4, 0))

        # 右侧设置栏
        panel = tk.Frame(body, bg="#FFFFFF", width=275, highlightthickness=1, highlightbackground="#E2E8F0")
        panel.pack(side=tk.RIGHT, fill=tk.Y)
        panel.pack_propagate(False)

        p_in = tk.Frame(panel, bg="#FFFFFF")
        p_in.pack(fill=tk.BOTH, expand=True, padx=16, pady=16)

        tk.Label(p_in, text="压缩设置", font=("Microsoft YaHei", 11, "bold"), bg="#FFFFFF", fg="#0F172A").pack(anchor="w", pady=(0, 10))

        tk.Radiobutton(
            p_in, text="图像重采样（强力瘦身）", variable=self.mode_var, value="raster",
            bg="#FFFFFF", font=("Microsoft YaHei", 9), command=self.update_mode_ui, anchor="w"
        ).pack(fill=tk.X)
        tk.Radiobutton(
            p_in, text="智能压缩（保文字+压内嵌大图）", variable=self.mode_var, value="hybrid",
            bg="#FFFFFF", font=("Microsoft YaHei", 9), command=self.update_mode_ui, anchor="w"
        ).pack(fill=tk.X)
        tk.Radiobutton(
            p_in, text="无损优化（纯结构清理）", variable=self.mode_var, value="structure",
            bg="#FFFFFF", font=("Microsoft YaHei", 9), command=self.update_mode_ui, anchor="w"
        ).pack(fill=tk.X, pady=(0, 8))

        self.raster_box = tk.Frame(p_in, bg="#FFFFFF")
        self.raster_box.pack(fill=tk.X)

        tk.Label(self.raster_box, text="预设压缩等级：", font=("Microsoft YaHei", 9, "bold"), bg="#FFFFFF", fg="#334155").pack(anchor="w", pady=(4, 6))
        p_row = tk.Frame(self.raster_box, bg="#FFFFFF")
        p_row.pack(fill=tk.X, pady=(0, 12))
        for txt, q, d in [("极度", 40, 72), ("推荐", 65, 120), ("轻度", 85, 168)]:
            tk.Button(
                p_row, text=txt, font=("Microsoft YaHei", 9),
                bg="#EFF6FF" if txt == "推荐" else "#F8FAFC",
                fg="#1D4ED8" if txt == "推荐" else "#334155",
                relief="solid", bd=1, pady=5,
                command=lambda qv=q, dv=d: (self.quality_var.set(qv), self.dpi_var.set(dv), self.sync_labels())
            ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

        q_head = tk.Frame(self.raster_box, bg="#FFFFFF")
        q_head.pack(fill=tk.X)
        tk.Label(q_head, text="JPEG 图像质量", font=("Microsoft YaHei", 9), bg="#FFFFFF", fg="#334155").pack(side=tk.LEFT)
        self.lbl_q = tk.Label(q_head, text="65%", font=("Microsoft YaHei", 9, "bold"), bg="#FFFFFF", fg="#2563EB")
        self.lbl_q.pack(side=tk.RIGHT)
        tk.Scale(
            self.raster_box, from_=25, to=95, orient=tk.HORIZONTAL, variable=self.quality_var,
            showvalue=False, bg="#FFFFFF", highlightthickness=0, troughcolor="#E2E8F0",
            command=lambda _: self.sync_labels()
        ).pack(fill=tk.X, pady=(0, 8))

        d_head = tk.Frame(self.raster_box, bg="#FFFFFF")
        d_head.pack(fill=tk.X)
        tk.Label(d_head, text="渲染分辨率 (DPI)", font=("Microsoft YaHei", 9), bg="#FFFFFF", fg="#334155").pack(side=tk.LEFT)
        self.lbl_d = tk.Label(d_head, text="120 DPI", font=("Microsoft YaHei", 9, "bold"), bg="#FFFFFF", fg="#2563EB")
        self.lbl_d.pack(side=tk.RIGHT)
        tk.Scale(
            self.raster_box, from_=72, to=200, orient=tk.HORIZONTAL, variable=self.dpi_var,
            showvalue=False, bg="#FFFFFF", highlightthickness=0, troughcolor="#E2E8F0",
            command=lambda _: self.sync_labels()
        ).pack(fill=tk.X, pady=(0, 8))

        tk.Checkbutton(
            self.raster_box, text="转为黑白灰度（体积再降）", variable=self.gray_var,
            bg="#FFFFFF", font=("Microsoft YaHei", 9), anchor="w"
        ).pack(fill=tk.X, pady=(2, 4))

        tk.Checkbutton(
            p_in, text="移除文档元数据（作者/标题）", variable=self.meta_var,
            bg="#FFFFFF", font=("Microsoft YaHei", 9), anchor="w"
        ).pack(fill=tk.X, pady=(0, 10))

        self.mode_hint = tk.Label(
            p_in, text="重采样模式适合扫描件与图片型 PDF，大幅减小体积，但文字将转为图片。",
            font=("Microsoft YaHei", 8), bg="#FFFBEB", fg="#92400E",
            wraplength=205, justify="left", padx=8, pady=8,
            highlightthickness=1, highlightbackground="#FDE68A"
        )
        self.mode_hint.pack(fill=tk.X, pady=(0, 12))

        tk.Label(p_in, text="输出文件名后缀：", font=("Microsoft YaHei", 9, "bold"), bg="#FFFFFF", fg="#334155").pack(anchor="w", pady=(0, 4))
        tk.Entry(p_in, textvariable=self.suffix_var, font=("Microsoft YaHei", 9), relief="solid", bd=1).pack(fill=tk.X, ipady=3)

        tk.Label(p_in, text="输出文件夹：", font=("Microsoft YaHei", 9, "bold"), bg="#FFFFFF", fg="#334155").pack(anchor="w", pady=(10, 4))
        out_row = tk.Frame(p_in, bg="#FFFFFF")
        out_row.pack(fill=tk.X)
        self.lbl_outdir = tk.Entry(out_row, textvariable=self.output_dir_var, font=("Microsoft YaHei", 8), relief="solid", bd=1, fg="#334155")
        self.lbl_outdir.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=3, padx=(0, 4))
        tk.Button(
            out_row, text="选择", font=("Microsoft YaHei", 8),
            bg="#EFF6FF", fg="#1D4ED8", relief="solid", bd=1, padx=6, pady=2,
            command=self.choose_output_dir
        ).pack(side=tk.RIGHT)
        tk.Label(p_in, text="留空则默认保存到原文件同目录", font=("Microsoft YaHei", 8), bg="#FFFFFF", fg="#94A3B8").pack(anchor="w", pady=(2, 0))

    def sync_labels(self):
        self.lbl_q.config(text=f"{self.quality_var.get()}%")
        self.lbl_d.config(text=f"{self.dpi_var.get()} DPI")

    def update_mode_ui(self):
        m = self.mode_var.get()
        if m == "raster":
            self.raster_box.pack(fill=tk.X)
            self.mode_hint.config(
                text="重采样模式适合扫描件与图片型 PDF，大幅减小体积，但文字将转为图片。",
                bg="#FFFBEB", fg="#92400E", highlightbackground="#FDE68A"
            )
        elif m == "hybrid":
            self.raster_box.pack(fill=tk.X)
            self.mode_hint.config(
                text="保留全部可选中文字与矢量线条，仅压缩 PDF 内嵌的大图（适合含印章/照片的合同与标书）。",
                bg="#ECFDF5", fg="#047857", highlightbackground="#A7F3D0"
            )
        else:
            self.raster_box.pack_forget()
            self.mode_hint.config(
                text="无损优化保留矢量清晰度与可选中文字；纯文字小文件本身已很紧凑，压缩空间通常不大。",
                bg="#EFF6FF", fg="#1E40AF", highlightbackground="#BFDBFE"
            )

    def setup_drag_drop(self):
        if windnd is not None and sys.platform == "win32":
            try:
                windnd.hook_dropfiles(self.root, func=self.on_drop_files, force_unicode=True)
            except Exception:
                try:
                    windnd.hook_dropfiles(self.root, func=self.on_drop_files)
                except Exception:
                    pass

    def on_drop_files(self, dropped):
        paths = []
        for item in dropped:
            if isinstance(item, bytes):
                for enc in ("gbk", "utf-8", "mbcs"):
                    try:
                        paths.append(item.decode(enc))
                        break
                    except Exception:
                        continue
            else:
                paths.append(str(item))
        pdfs = [p for p in paths if os.path.isfile(p) and p.lower().endswith(".pdf")]
        if pdfs:
            self.root.after(0, lambda: self.add_paths(pdfs))
        else:
            self.root.after(0, lambda: messagebox.showinfo("提示", "请拖入 .pdf 格式的文件。"))

    def choose_output_dir(self):
        folder = filedialog.askdirectory(title="选择压缩后文件的保存目录")
        if folder:
            self.output_dir_var.set(os.path.normpath(folder))

    def choose_files(self):
        paths = filedialog.askopenfilenames(
            title="选择需要压缩的 PDF 文件",
            filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")]
        )
        if paths:
            self.add_paths(paths)

    def add_paths(self, paths):
        existing = {f["path"] for f in self.files}
        added = 0
        for p in paths:
            norm = os.path.normpath(p)
            if norm in existing or not os.path.isfile(norm):
                continue
            size = os.path.getsize(norm)
            iid = self.tree.insert("", tk.END, values=(os.path.basename(norm), format_bytes(size), "--", "--", "待压缩"))
            self.files.append({"path": norm, "size": size, "out_path": None, "out_size": None, "iid": iid})
            existing.add(norm)
            added += 1
        if added:
            self.summary_lbl.config(text=f"当前共 {len(self.files)} 个文件，点击右侧「开始压缩全部」。")

    def clear_files(self):
        if self.running:
            return
        self.files.clear()
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self.progress["value"] = 0
        self.summary_lbl.config(text="已清空列表。")
        self.btn_open_dir.config(state="disabled")

    def start_compress(self):
        if self.running:
            return
        if not self.files:
            messagebox.showinfo("提示", "请先点击「添加 PDF 文件」选择至少一个文件。")
            return

        self.running = True
        self.btn_start.config(state="disabled")
        self.btn_add.config(state="disabled")
        self.btn_clear.config(state="disabled")
        self.progress["value"] = 0

        opts = {
            "mode": self.mode_var.get(),
            "dpi": self.dpi_var.get(),
            "quality": self.quality_var.get(),
            "grayscale": self.gray_var.get(),
            "strip_meta": self.meta_var.get(),
            "suffix": self.suffix_var.get().strip() or "_compressed",
            "output_dir": self.output_dir_var.get().strip(),
        }
        t = threading.Thread(target=self._worker_run, args=(opts,), daemon=True)
        t.start()

    def _worker_run(self, opts):
        import fitz
        from PIL import Image

        ok_count = 0
        fail_count = 0
        total_files = len(self.files)

        for idx, item in enumerate(self.files):
            iid = item["iid"]
            src_path = Path(item["path"])
            try:
                out_dir = Path(opts["output_dir"]) if opts.get("output_dir") else src_path.parent
                out_dir.mkdir(parents=True, exist_ok=True)
                out_path = out_dir / f"{src_path.stem}{opts['suffix']}.pdf"
                if out_path.resolve() == src_path.resolve():
                    out_path = out_dir / f"{src_path.stem}_out.pdf"

                self._ui_update(iid, item["size"], None, None, "正在打开...", idx, 8, total_files)
                src_doc = fitz.open(str(src_path))

                if opts["mode"] == "structure":
                    self._ui_update(iid, item["size"], None, None, "无损优化中...", idx, 50, total_files)
                    if opts["strip_meta"]:
                        src_doc.set_metadata({})
                    src_doc.save(
                        str(out_path),
                        garbage=4, deflate=True, clean=True,
                        deflate_images=True, deflate_fonts=True
                    )
                    src_doc.close()
                elif opts["mode"] == "hybrid":
                    self._ui_update(iid, item["size"], None, None, "压缩内嵌图片...", idx, 25, total_files)
                    seen_xrefs = set()
                    total_p = max(1, len(src_doc))
                    max_side = int(opts["dpi"] * 11.7)
                    for pi, page in enumerate(src_doc):
                        pct = int(20 + (pi / total_p) * 70)
                        self._ui_update(iid, item["size"], None, None, f"智能第 {pi+1}/{total_p} 页", idx, pct, total_files)
                        for img_info in page.get_images(full=True):
                            xref = img_info[0]
                            if xref in seen_xrefs:
                                continue
                            seen_xrefs.add(xref)
                            try:
                                base = src_doc.extract_image(xref)
                                raw = base.get("image")
                                if not raw or len(raw) < 12000:
                                    continue
                                pil = Image.open(io.BytesIO(raw))
                                if pil.mode in ("RGBA", "LA", "P"):
                                    pil = pil.convert("RGB")
                                elif pil.mode != "RGB" and pil.mode != "L":
                                    pil = pil.convert("RGB")
                                if opts["grayscale"]:
                                    pil = pil.convert("L")
                                w, h = pil.size
                                if max(w, h) > max_side:
                                    ratio = max_side / float(max(w, h))
                                    pil = pil.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), Image.LANCZOS)
                                buf = io.BytesIO()
                                pil.save(buf, format="JPEG", quality=opts["quality"], optimize=True)
                                new_bytes = buf.getvalue()
                                if len(new_bytes) < len(raw):
                                    page.replace_image(xref, stream=new_bytes)
                            except Exception:
                                continue
                    if opts["strip_meta"]:
                        src_doc.set_metadata({})
                    self._ui_update(iid, item["size"], None, None, "保存中...", idx, 95, total_files)
                    src_doc.save(
                        str(out_path),
                        garbage=4, deflate=True, clean=True,
                        deflate_images=True, deflate_fonts=True
                    )
                    src_doc.close()
                else:
                    total_p = max(1, len(src_doc))
                    out_doc = fitz.open()
                    zoom = opts["dpi"] / 72.0
                    mat = fitz.Matrix(zoom, zoom)

                    for pi, page in enumerate(src_doc):
                        pct = int(10 + (pi / total_p) * 82)
                        self._ui_update(iid, item["size"], None, None, f"第 {pi+1}/{total_p} 页", idx, pct, total_files)
                        pix = page.get_pixmap(matrix=mat, alpha=False)
                        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                        if opts["grayscale"]:
                            img = img.convert("L")
                        buf = io.BytesIO()
                        img.save(buf, format="JPEG", quality=opts["quality"], optimize=True)
                        rect = page.rect
                        new_page = out_doc.new_page(width=rect.width, height=rect.height)
                        new_page.insert_image(rect, stream=buf.getvalue())

                    if opts["strip_meta"]:
                        out_doc.set_metadata({})
                    self._ui_update(iid, item["size"], None, None, "保存中...", idx, 95, total_files)
                    out_doc.save(str(out_path), garbage=4, deflate=True)
                    out_doc.close()
                    src_doc.close()

                out_size = out_path.stat().st_size
                item["out_path"] = str(out_path)
                item["out_size"] = out_size
                diff = item["size"] - out_size
                pct_val = (diff / max(1, item["size"])) * 100.0
                ratio_txt = f"-{pct_val:.1f}%" if diff >= 0 else f"+{abs(pct_val):.1f}%"
                self._ui_update(iid, item["size"], format_bytes(out_size), ratio_txt, "已完成", idx, 100, total_files)
                ok_count += 1
            except Exception as exc:
                self._ui_update(iid, item["size"], "--", "--", f"失败: {str(exc)[:14]}", idx, 100, total_files)
                fail_count += 1

        self.root.after(0, lambda: self._on_all_done(ok_count, fail_count))

    def _ui_update(self, iid, orig_size, comp_txt, ratio_txt, status_txt, file_idx, file_pct, total_files):
        def apply():
            cur = self.tree.item(iid, "values")
            if not cur:
                return
            self.tree.item(iid, values=(
                cur[0],
                format_bytes(orig_size),
                comp_txt if comp_txt is not None else cur[2],
                ratio_txt if ratio_txt is not None else cur[3],
                status_txt
            ))
            overall = int(((file_idx * 100) + file_pct) / max(1, total_files))
            self.progress["value"] = min(100, overall)
        self.root.after(0, apply)

    def _on_all_done(self, ok_count, fail_count):
        self.running = False
        self.btn_start.config(state="normal")
        self.btn_add.config(state="normal")
        self.btn_clear.config(state="normal")
        if ok_count > 0:
            self.btn_open_dir.config(state="normal")
        self.progress["value"] = 100

        tot_orig = sum(f["size"] for f in self.files if f["out_size"] is not None)
        tot_out = sum(f["out_size"] for f in self.files if f["out_size"] is not None)
        if tot_orig > 0:
            pct = ((tot_orig - tot_out) / tot_orig) * 100.0
            self.summary_lbl.config(
                text=f"全部完成：成功 {ok_count}，失败 {fail_count} | {format_bytes(tot_orig)} → {format_bytes(tot_out)}（节省 {pct:.1f}%）"
            )
        else:
            self.summary_lbl.config(text=f"处理完成：成功 {ok_count}，失败 {fail_count}。")

    def _find_item_by_iid(self, iid):
        for f in self.files:
            if f["iid"] == iid:
                return f
        return None

    def _reveal_in_explorer(self, path: str):
        if not path or not os.path.exists(path):
            return
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif sys.platform == "darwin":
            subprocess.run(["open", "-R", path], check=False)
        else:
            subprocess.run(["xdg-open", os.path.dirname(path)], check=False)

    def on_row_double_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        item = self._find_item_by_iid(iid)
        if not item:
            return
        target = item["out_path"] or item["path"]
        self._reveal_in_explorer(target)

    def on_row_right_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        item = self._find_item_by_iid(iid)
        if not item:
            return
        m = tk.Menu(self.root, tearoff=0, font=("Microsoft YaHei", 9))
        if item["out_path"] and os.path.exists(item["out_path"]):
            m.add_command(label="打开压缩后文件", command=lambda p=item["out_path"]: os.startfile(p) if sys.platform == "win32" else None)
            m.add_command(label="在文件夹中选中（方便拖拽发送）", command=lambda p=item["out_path"]: self._reveal_in_explorer(p))
            m.add_command(label="复制文件路径", command=lambda p=item["out_path"]: (self.root.clipboard_clear(), self.root.clipboard_append(p)))
        else:
            m.add_command(label="在文件夹中选中原文件", command=lambda p=item["path"]: self._reveal_in_explorer(p))
        m.add_separator()
        m.add_command(label="从列表移除", command=lambda: self._remove_item(item))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _remove_item(self, item):
        if self.running:
            return
        self.tree.delete(item["iid"])
        self.files = [f for f in self.files if f["iid"] != item["iid"]]

    def open_last_folder(self):
        for f in reversed(self.files):
            if f["out_path"] and os.path.exists(f["out_path"]):
                folder = os.path.dirname(f["out_path"])
                if sys.platform == "win32":
                    os.startfile(folder)
                elif sys.platform == "darwin":
                    subprocess.run(["open", folder], check=False)
                else:
                    subprocess.run(["xdg-open", folder], check=False)
                return


def main():
    try:
        root = tk.Tk()
        PdfCompressorApp(root)
        root.mainloop()
    except Exception:
        err = traceback.format_exc()
        try:
            (APP_DIR / "pdf_error.log").write_text(err, encoding="utf-8")
        except Exception:
            pass
        try:
            tmp = tk.Tk()
            tmp.withdraw()
            messagebox.showerror("PDF 轻压启动失败", err[:1500])
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
