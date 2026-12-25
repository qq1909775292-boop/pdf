#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PDF 轻压（完全离线版 · 内网专用原生 Windows 桌面应用）
======================================================
特性：
- 100% 离线运行，无任何联网/CDN依赖，适合政务/企业内网电脑
- 基于 PyMuPDF (fitz) + Pillow + PyQt6，压缩速度远超网页版
- 支持批量添加 PDF 文件、拖拽添加、进度条实时显示
- 支持两种压缩模式：
  1. 图像重采样（强力瘦身）：支持 极度/推荐/轻度 预设、自定义 DPI/JPEG 质量、黑白灰度
  2. 无损结构优化（保留可选文字）：garbage=4 + deflate 清理冗余对象与元数据
- 支持自定义输出后缀，一键打开输出文件夹

本地运行（如需）：
    pip install PyQt6 PyMuPDF Pillow
    python pdf_compressor_app.py

打包为独立 .exe（免 Python）：
    pip install pyinstaller
    pyinstaller --noconfirm --onefile --windowed --name "PDFCompressor" pdf_compressor_app.py
"""

import io
import os
import sys
import subprocess
from pathlib import Path

try:
    import fitz  # PyMuPDF
    from PIL import Image
    from PyQt6.QtCore import Qt, QThread, pyqtSignal
    from PyQt6.QtGui import QFont, QColor
    from PyQt6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QLabel, QPushButton, QFileDialog, QTableWidget, QTableWidgetItem,
        QHeaderView, QProgressBar, QRadioButton, QButtonGroup, QSlider,
        QCheckBox, QLineEdit, QFrame, QMessageBox, QAbstractItemView
    )
except ImportError as e:
    print(f"缺少依赖库：{e}\n请先运行：pip install PyQt6 PyMuPDF Pillow")
    sys.exit(1)


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    kb = size / 1024.0
    if kb < 1024:
        return f"{kb:.0f} KB" if kb >= 100 else f"{kb:.1f} KB"
    return f"{kb / 1024.0:.2f} MB"


class CompressWorker(QThread):
    progress = pyqtSignal(int, int, str)       # row, percent, status_text
    file_done = pyqtSignal(int, int, str)      # row, out_size, out_path
    file_error = pyqtSignal(int, str)          # row, err_msg
    all_done = pyqtSignal(int, int)            # ok_count, fail_count

    def __init__(self, jobs, options):
        super().__init__()
        self.jobs = jobs      # list of (row, filepath)
        self.options = options

    def run(self):
        ok_count = 0
        fail_count = 0
        mode = self.options["mode"]
        dpi = self.options["dpi"]
        quality = self.options["quality"]
        grayscale = self.options["grayscale"]
        strip_meta = self.options["strip_meta"]
        suffix = self.options["suffix"].strip() or "_compressed"

        for row, src_path in self.jobs:
            try:
                p = Path(src_path)
                out_path = p.with_name(f"{p.stem}{suffix}.pdf")
                if out_path.resolve() == p.resolve():
                    out_path = p.with_name(f"{p.stem}_out.pdf")

                self.progress.emit(row, 8, "正在打开 PDF...")
                src_doc = fitz.open(str(p))

                if mode == "structure":
                    self.progress.emit(row, 45, "无损优化对象流...")
                    if strip_meta:
                        src_doc.set_metadata({})
                    src_doc.save(
                        str(out_path),
                        garbage=4,
                        deflate=True,
                        clean=True,
                        deflate_images=True,
                        deflate_fonts=True,
                    )
                    src_doc.close()
                else:
                    total = max(1, len(src_doc))
                    out_doc = fitz.open()
                    zoom = dpi / 72.0
                    mat = fitz.Matrix(zoom, zoom)

                    for idx, page in enumerate(src_doc):
                        pct = int(10 + (idx / total) * 82)
                        self.progress.emit(row, pct, f"压缩第 {idx + 1}/{total} 页...")

                        pix = page.get_pixmap(matrix=mat, alpha=False)
                        img_mode = "RGB"
                        pil_img = Image.frombytes(img_mode, [pix.width, pix.height], pix.samples)
                        if grayscale:
                            pil_img = pil_img.convert("L")

                        buf = io.BytesIO()
                        pil_img.save(buf, format="JPEG", quality=quality, optimize=True)
                        jpg_bytes = buf.getvalue()

                        rect = page.rect
                        new_page = out_doc.new_page(width=rect.width, height=rect.height)
                        new_page.insert_image(rect, stream=jpg_bytes)

                    if strip_meta:
                        out_doc.set_metadata({})
                    self.progress.emit(row, 95, "正在保存文件...")
                    out_doc.save(str(out_path), garbage=4, deflate=True)
                    out_doc.close()
                    src_doc.close()

                out_size = out_path.stat().st_size
                self.file_done.emit(row, out_size, str(out_path))
                ok_count += 1
            except Exception as exc:
                self.file_error.emit(row, str(exc))
                fail_count += 1

        self.all_done.emit(ok_count, fail_count)


class PdfCompressorWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PDF 轻压 · 内网离线版")
        self.resize(980, 650)
        self.setAcceptDrops(True)
        self.files = []  # list of dict: {path, size, out_path, out_size}
        self.worker = None

        self.setStyleSheet("""
            QMainWindow, QWidget#root { background-color: #F8FAFC; color: #0F172A; }
            QFrame#card {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 14px;
            }
            QTableWidget {
                background-color: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 12px;
                gridline-color: #F1F5F9;
                font-size: 13px;
                selection-background-color: #EFF6FF;
                selection-color: #1E3A8A;
            }
            QHeaderView::section {
                background-color: #F8FAFC;
                color: #475569;
                font-weight: bold;
                font-size: 12px;
                padding: 8px;
                border: none;
                border-bottom: 1px solid #E2E8F0;
            }
            QPushButton {
                background-color: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 9px;
                padding: 8px 14px;
                font-size: 13px;
                font-weight: bold;
            }
            QPushButton:hover { background-color: #F1F5F9; }
            QPushButton:disabled { color: #94A3B8; background-color: #F8FAFC; }
            QPushButton#primary {
                background-color: #2563EB;
                color: #FFFFFF;
                border: none;
            }
            QPushButton#primary:hover { background-color: #1D4ED8; }
            QPushButton#primary:disabled { background-color: #93C5FD; }
            QPushButton#success {
                background-color: #059669;
                color: #FFFFFF;
                border: none;
            }
            QPushButton#success:hover { background-color: #047857; }
            QPushButton#preset {
                padding: 7px 6px;
                font-size: 12px;
                border: 1px solid #E2E8F0;
                background-color: #FFFFFF;
            }
            QPushButton#preset:checked {
                border: 2px solid #2563EB;
                background-color: #EFF6FF;
                color: #1D4ED8;
            }
            QLineEdit {
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 8px;
                padding: 6px 10px;
                font-size: 13px;
            }
            QProgressBar {
                border: none;
                background-color: #E2E8F0;
                border-radius: 5px;
                height: 10px;
                text-align: center;
                font-size: 10px;
            }
            QProgressBar::chunk {
                background-color: #2563EB;
                border-radius: 5px;
            }
        """)

        self.build_ui()

    def build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(14)

        # 顶部标题栏
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        t_lbl = QLabel("PDF 轻压 · 内网离线版")
        t_lbl.setFont(QFont("Microsoft YaHei", 16, QFont.Weight.Bold))
        s_lbl = QLabel("100% 本地离线运算 · 支持直接拖入多个 PDF 文件 · 无需联网与 Python 环境")
        s_lbl.setStyleSheet("color:#64748B; font-size:12px;")
        title_box.addWidget(t_lbl)
        title_box.addWidget(s_lbl)
        header.addLayout(title_box)
        header.addStretch()

        offline_badge = QLabel("● 离线就绪")
        offline_badge.setStyleSheet(
            "background:#ECFDF5; color:#047857; border:1px solid #A7F3D0;"
            "border-radius:12px; padding:5px 12px; font-size:12px; font-weight:bold;"
        )
        header.addWidget(offline_badge)
        outer.addLayout(header)

        # 主体左右分栏
        body = QHBoxLayout()
        body.setSpacing(16)

        # 左侧：文件列表与操作
        left = QVBoxLayout()
        left.setSpacing(10)

        top_bar = QHBoxLayout()
        self.btn_add = QPushButton("＋ 添加 PDF 文件")
        self.btn_add.setObjectName("primary")
        self.btn_add.clicked.connect(self.choose_files)

        self.btn_clear = QPushButton("清空列表")
        self.btn_clear.clicked.connect(self.clear_files)

        self.btn_open_dir = QPushButton("打开输出文件夹")
        self.btn_open_dir.clicked.connect(self.open_last_folder)
        self.btn_open_dir.setEnabled(False)

        top_bar.addWidget(self.btn_add)
        top_bar.addWidget(self.btn_clear)
        top_bar.addWidget(self.btn_open_dir)
        top_bar.addStretch()
        left.addLayout(top_bar)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["文件名", "原始大小", "压缩后", "压缩率", "状态"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(4, 150)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        left.addWidget(self.table)

        # 汇总进度条
        bottom_bar = QHBoxLayout()
        self.summary_lbl = QLabel("提示：可以直接将 PDF 文件拖进本窗口，或点击上方「添加 PDF 文件」。")
        self.summary_lbl.setStyleSheet("color:#475569; font-size:12px;")
        self.btn_start = QPushButton("开始压缩全部")
        self.btn_start.setObjectName("success")
        self.btn_start.setMinimumWidth(140)
        self.btn_start.clicked.connect(self.start_compress)

        bottom_bar.addWidget(self.summary_lbl)
        bottom_bar.addStretch()
        bottom_bar.addWidget(self.btn_start)
        left.addLayout(bottom_bar)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        left.addWidget(self.progress_bar)

        body.addLayout(left, 3)

        # 右侧：设置面板
        panel = QFrame()
        panel.setObjectName("card")
        panel.setFixedWidth(290)
        p_lay = QVBoxLayout(panel)
        p_lay.setContentsMargins(16, 16, 16, 16)
        p_lay.setSpacing(12)

        sec_title = QLabel("压缩设置")
        sec_title.setFont(QFont("Microsoft YaHei", 11, QFont.Weight.Bold))
        p_lay.addWidget(sec_title)

        # 模式选择
        self.radio_raster = QRadioButton("图像重采样（强力瘦身）")
        self.radio_struct = QRadioButton("无损优化（保留可选文字）")
        self.radio_raster.setChecked(True)
        self.radio_raster.toggled.connect(self.update_mode_ui)
        p_lay.addWidget(self.radio_raster)
        p_lay.addWidget(self.radio_struct)

        # 预设等级
        self.raster_box = QWidget()
        r_lay = QVBoxLayout(self.raster_box)
        r_lay.setContentsMargins(0, 6, 0, 0)
        r_lay.setSpacing(10)

        p_lbl = QLabel("预设压缩等级：")
        p_lbl.setStyleSheet("font-size:12px; font-weight:bold; color:#334155;")
        r_lay.addWidget(p_lbl)

        preset_row = QHBoxLayout()
        self.preset_group = QButtonGroup(self)
        self.btn_p_ext = QPushButton("极度")
        self.btn_p_rec = QPushButton("推荐")
        self.btn_p_lgt = QPushButton("轻度")
        for btn, q, d in [
            (self.btn_p_ext, 40, 72),
            (self.btn_p_rec, 65, 120),
            (self.btn_p_lgt, 85, 168),
        ]:
            btn.setObjectName("preset")
            btn.setCheckable(True)
            self.preset_group.addButton(btn)
            btn.clicked.connect(lambda checked=False, qv=q, dv=d: self.apply_preset(qv, dv))
            preset_row.addWidget(btn)
        self.btn_p_rec.setChecked(True)
        r_lay.addLayout(preset_row)

        # JPEG 质量
        q_row = QHBoxLayout()
        q_row.addWidget(QLabel("JPEG 图像质量"))
        self.lbl_q = QLabel("65%")
        self.lbl_q.setStyleSheet("color:#2563EB; font-weight:bold;")
        q_row.addStretch()
        q_row.addWidget(self.lbl_q)
        r_lay.addLayout(q_row)

        self.slider_q = QSlider(Qt.Orientation.Horizontal)
        self.slider_q.setRange(25, 95)
        self.slider_q.setValue(65)
        self.slider_q.valueChanged.connect(lambda v: self.lbl_q.setText(f"{v}%"))
        r_lay.addWidget(self.slider_q)

        # DPI 分辨率
        d_row = QHBoxLayout()
        d_row.addWidget(QLabel("渲染分辨率 (DPI)"))
        self.lbl_d = QLabel("120 DPI")
        self.lbl_d.setStyleSheet("color:#2563EB; font-weight:bold;")
        d_row.addStretch()
        d_row.addWidget(self.lbl_d)
        r_lay.addLayout(d_row)

        self.slider_d = QSlider(Qt.Orientation.Horizontal)
        self.slider_d.setRange(72, 200)
        self.slider_d.setValue(120)
        self.slider_d.valueChanged.connect(lambda v: self.lbl_d.setText(f"{v} DPI"))
        r_lay.addWidget(self.slider_d)

        self.chk_gray = QCheckBox("转为黑白灰度（体积再降）")
        r_lay.addWidget(self.chk_gray)

        p_lay.addWidget(self.raster_box)

        self.chk_meta = QCheckBox("移除文档元数据（作者/标题等）")
        self.chk_meta.setChecked(True)
        p_lay.addWidget(self.chk_meta)

        self.mode_hint = QLabel(
            "重采样模式适合扫描件与图片型 PDF，大幅减小体积，但文字将转为图片。"
        )
        self.mode_hint.setWordWrap(True)
        self.mode_hint.setStyleSheet(
            "background:#FFFBEB; color:#92400E; border:1px solid #FDE68A;"
            "border-radius:8px; padding:8px; font-size:11px;"
        )
        p_lay.addWidget(self.mode_hint)

        p_lay.addSpacing(4)
        suf_lbl = QLabel("输出文件名后缀：")
        suf_lbl.setStyleSheet("font-size:12px; font-weight:bold; color:#334155;")
        p_lay.addWidget(suf_lbl)
        self.txt_suffix = QLineEdit("_compressed")
        p_lay.addWidget(self.txt_suffix)

        p_lay.addStretch()
        body.addWidget(panel)

        outer.addLayout(body)

    def apply_preset(self, q, d):
        self.slider_q.setValue(q)
        self.slider_d.setValue(d)

    def update_mode_ui(self):
        is_raster = self.radio_raster.isChecked()
        self.raster_box.setVisible(is_raster)
        if is_raster:
            self.mode_hint.setText("重采样模式适合扫描件与图片型 PDF，大幅减小体积，但文字将转为图片。")
            self.mode_hint.setStyleSheet(
                "background:#FFFBEB; color:#92400E; border:1px solid #FDE68A;"
                "border-radius:8px; padding:8px; font-size:11px;"
            )
        else:
            self.mode_hint.setText("无损优化保留矢量清晰度与可选中文字，适合纯文字或打印检索文档。")
            self.mode_hint.setStyleSheet(
                "background:#EFF6FF; color:#1E40AF; border:1px solid #BFDBFE;"
                "border-radius:8px; padding:8px; font-size:11px;"
            )

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [
            u.toLocalFile()
            for u in event.mimeData().urls()
            if u.toLocalFile().lower().endswith(".pdf")
        ]
        if paths:
            self.add_paths(paths)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择需要压缩的 PDF 文件", "", "PDF 文件 (*.pdf)"
        )
        if paths:
            self.add_paths(paths)

    def add_paths(self, paths):
        existing = {f["path"] for f in self.files}
        added = 0
        for p in paths:
            if p in existing or not os.path.isfile(p):
                continue
            size = os.path.getsize(p)
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(os.path.basename(p)))
            self.table.setItem(row, 1, QTableWidgetItem(format_bytes(size)))
            self.table.setItem(row, 2, QTableWidgetItem("--"))
            self.table.setItem(row, 3, QTableWidgetItem("--"))
            self.table.setItem(row, 4, QTableWidgetItem("待压缩"))
            self.files.append({"path": p, "size": size, "out_path": None, "out_size": None})
            added += 1
        if added:
            self.summary_lbl.setText(f"已添加 {len(self.files)} 个文件，点击右侧「开始压缩全部」。")

    def clear_files(self):
        if self.worker and self.worker.isRunning():
            return
        self.files.clear()
        self.table.setRowCount(0)
        self.progress_bar.setValue(0)
        self.summary_lbl.setText("已清空列表。")
        self.btn_open_dir.setEnabled(False)

    def start_compress(self):
        if not self.files:
            QMessageBox.information(self, "提示", "请先添加至少一个 PDF 文件。")
            return
        if self.worker and self.worker.isRunning():
            return

        jobs = [(i, f["path"]) for i, f in enumerate(self.files)]
        options = {
            "mode": "raster" if self.radio_raster.isChecked() else "structure",
            "dpi": self.slider_d.value(),
            "quality": self.slider_q.value(),
            "grayscale": self.chk_gray.isChecked(),
            "strip_meta": self.chk_meta.isChecked(),
            "suffix": self.txt_suffix.text(),
        }

        self.btn_start.setEnabled(False)
        self.btn_add.setEnabled(False)
        self.btn_clear.setEnabled(False)
        self.progress_bar.setValue(0)

        self.worker = CompressWorker(jobs, options)
        self.worker.progress.connect(self.on_progress)
        self.worker.file_done.connect(self.on_file_done)
        self.worker.file_error.connect(self.on_file_error)
        self.worker.all_done.connect(self.on_all_done)
        self.worker.start()

    def on_progress(self, row, pct, text):
        self.table.setItem(row, 4, QTableWidgetItem(f"{text} ({pct}%)"))
        total = max(1, len(self.files))
        overall = int(((row * 100) + pct) / total)
        self.progress_bar.setValue(min(99, overall))

    def on_file_done(self, row, out_size, out_path):
        self.files[row]["out_path"] = out_path
        self.files[row]["out_size"] = out_size
        orig = self.files[row]["size"]
        diff = orig - out_size
        pct = (diff / max(1, orig)) * 100.0

        self.table.setItem(row, 2, QTableWidgetItem(format_bytes(out_size)))
        ratio_item = QTableWidgetItem(f"-{pct:.1f}%" if diff >= 0 else f"+{abs(pct):.1f}%")
        ratio_item.setForeground(QColor("#059669" if diff >= 0 else "#D97706"))
        self.table.setItem(row, 3, ratio_item)

        done_item = QTableWidgetItem("已完成")
        done_item.setForeground(QColor("#059669"))
        self.table.setItem(row, 4, done_item)
        self.btn_open_dir.setEnabled(True)

    def on_file_error(self, row, msg):
        item = QTableWidgetItem(f"失败: {msg[:18]}")
        item.setForeground(QColor("#DC2626"))
        self.table.setItem(row, 4, item)

    def on_all_done(self, ok_count, fail_count):
        self.progress_bar.setValue(100)
        self.btn_start.setEnabled(True)
        self.btn_add.setEnabled(True)
        self.btn_clear.setEnabled(True)

        total_orig = sum(f["size"] for f in self.files if f["out_size"] is not None)
        total_out = sum(f["out_size"] for f in self.files if f["out_size"] is not None)
        if total_orig > 0:
            saved_pct = ((total_orig - total_out) / total_orig) * 100.0
            self.summary_lbl.setText(
                f"全部完成：成功 {ok_count} 个，失败 {fail_count} 个 | "
                f"{format_bytes(total_orig)} → {format_bytes(total_out)}（共节省 {saved_pct:.1f}%）"
            )
        else:
            self.summary_lbl.setText(f"处理完成：成功 {ok_count} 个，失败 {fail_count} 个。")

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
    app = QApplication(sys.argv)
    win = PdfCompressorWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()