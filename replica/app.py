"""Independent Tk workstation; all widgets and persistence stay on the Tk thread."""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
from urllib.parse import urlsplit
import queue
import re
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
import uuid
from datetime import datetime, timezone, timedelta

from PIL import Image, ImageGrab, ImageOps, ImageTk

from .core import AppStore, DEFAULTS, GradingCancelled, GradingService, validate_score
from licensing.client import LicenseDenied, from_config as license_from_config, machine_code as get_machine_code


MODES = {"自动": "auto", "一字不差": "verbatim", "踩点给分": "keyword",
         "意思对即可": "meaning", "推理成立即给分": "reasoning"}
IMAGE_TYPES = [("答题图片", "*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff"), ("所有文件", "*.*")]
BLUE = "#2563eb"
BG = "#f3f6fc"


def enable_dpi_awareness():
    """Platform coordinates must be physical pixels, before the first Tk window."""
    if os.name == "nt":
        import ctypes
        try:
            if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
        except (AttributeError, OSError):
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass


class ScreenPicker(tk.Toplevel):
    """Frozen, user-initiated desktop picker. Escape discards the selection."""

    def __init__(self, owner, image, origin, point, callback):
        super().__init__(owner)
        self.callback, self.image, self.origin, self.point = callback, image, origin, point
        self.start = None
        self.rectangle = None
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        w, h = image.size
        self.geometry(f"{w}x{h}{origin[0]:+d}{origin[1]:+d}")
        self.canvas = tk.Canvas(self, highlightthickness=0, cursor="crosshair", bg="#111827")
        self.canvas.pack(fill="both", expand=True)
        self.photo = ImageTk.PhotoImage(image)
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        self.canvas.create_rectangle(12, 12, 540, 54, fill="#172554", outline="")
        self.canvas.create_text(28, 33, anchor="w", fill="white", font=("Microsoft YaHei UI", 12),
                                text=("点击目标位置" if point else "拖动框选答题区域") + "  ·  Esc 取消")
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.bind("<Escape>", lambda _e: self.finish(None))
        self.protocol("WM_DELETE_WINDOW", lambda: self.finish(None))
        self.focus_force()
        self.grab_set()

    def press(self, event):
        self.start = (event.x, event.y)
        if not self.point:
            self.rectangle = self.canvas.create_rectangle(event.x, event.y, event.x, event.y,
                                                            outline="#3b82f6", width=3)

    def drag(self, event):
        if self.rectangle is not None:
            self.canvas.coords(self.rectangle, *self.start, event.x, event.y)

    def release(self, event):
        if self.start is None:
            return
        w, h = self.image.size
        sx = w / max(1, self.canvas.winfo_width())
        sy = h / max(1, self.canvas.winfo_height())
        x = min(w - 1, max(0, round(event.x * sx)))
        y = min(h - 1, max(0, round(event.y * sy)))
        if self.point:
            self.finish((x + self.origin[0], y + self.origin[1]))
            return
        x0, y0 = round(self.start[0] * sx), round(self.start[1] * sy)
        box = (max(0, min(x0, x)), max(0, min(y0, y)), min(w, max(x0, x)), min(h, max(y0, y)))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            return
        self.finish(tuple(n + self.origin[i % 2] for i, n in enumerate(box)))

    def finish(self, result):
        self.grab_release()
        self.destroy()
        self.callback(result)


class App:
    def __init__(self, root: tk.Tk, store=None, *, smoke=False, license_client=None):
        self.root, self.smoke = root, smoke
        self.license_client = license_client
        self.license_window = None
        self.license_state = tk.StringVar(value="未验证授权 · 查看记录和导出不受影响")
        self.store = store if store is not None else AppStore(
            Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "AIGradingCommercial" / "data")
        self.events = queue.Queue()
        self.stop_event = threading.Event()
        self.run_gate = threading.Event()
        self.run_gate.set()
        self.worker = None
        self.busy = False
        self.closing = False
        self.picking = False
        self.hidden_for_fill = False
        self.kind = ""
        self.after_id = None
        self.controls = []
        self.records = []
        self.record_by_item = {}
        self.current_record = None
        self.image_paths = []
        self.answer_region = self.score_point = self.submit_point = None
        self.capture_pending = None
        self.picker = None
        self.batch_done = 0
        self.batch_failed = 0
        self.batch_total = 0
        self._temp = tempfile.TemporaryDirectory(prefix="grading-ui-") if smoke else None
        self.capture_dir = (Path(self._temp.name) if self._temp else
                            Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "AIGradingCommercial" / "captures")
        self.config = dict(DEFAULTS)
        load_error = None
        try:
            self.config.update(self.store.load_config())
        except Exception as exc:
            load_error = str(exc)
        self.config["question_type"] = ""
        self.vars = {}
        self.texts = {}
        self.root.title("阅卷工作台 · 自有授权开发版")
        dpi_scale = max(1.0, self.root.winfo_fpixels('1i') / 96)
        width = min(round(1040*dpi_scale), self.root.winfo_screenwidth()-60)
        height = min(round(760*dpi_scale), self.root.winfo_screenheight()-90)
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(min(width,round(920*dpi_scale)),min(height,round(680*dpi_scale)))
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", lambda _e: self.stop())
        self._style()
        self._build()
        self.refresh_records()
        if load_error:
            self.error("加载本地设置", load_error)
        self.after_id = self.root.after(70, self._poll)

    def _style(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(".", font=("Microsoft YaHei UI", 10), background=BG, foreground="#172554")
        s.configure("TFrame", background=BG)
        s.configure("Card.TFrame", background="white")
        s.configure("TLabel", background=BG)
        s.configure("Card.TLabel", background="white")
        s.configure("Muted.TLabel", foreground="#64748b")
        s.configure("Title.TLabel", font=("Microsoft YaHei UI", 21, "bold"))
        s.configure("Section.TLabel", font=("Microsoft YaHei UI", 12, "bold"))
        s.configure("TButton", padding=(12, 7), background="#e6edfa", borderwidth=0)
        s.map("TButton", background=[("active", "#dbeafe")])
        s.configure("Primary.TButton", background=BLUE, foreground="white")
        s.map("Primary.TButton", background=[("disabled", "#b7c6e5"), ("active", "#1d4ed8")],
              foreground=[("disabled", "#f8fafc")])
        s.configure("TEntry", padding=7, fieldbackground="white")
        s.configure("TCombobox", padding=6)
        s.configure("TNotebook", borderwidth=0, tabmargins=(0, 6, 0, 12))
        s.configure("TNotebook.Tab", padding=(19, 10), background="#e6edfa")
        s.map("TNotebook.Tab", background=[("selected", BLUE)], foreground=[("selected", "white")])
        s.configure("Treeview", rowheight=30, fieldbackground="white", background="white")
        s.configure("Treeview.Heading", padding=7, background="#eaf0fb")
        s.configure("Score.TLabel", font=("Microsoft YaHei UI", 24, "bold"), foreground=BLUE)

    def button(self, parent, text, command, *, primary=False, guarded=True):
        widget = ttk.Button(parent, text=text, command=command,
                            style="Primary.TButton" if primary else "TButton")
        if guarded:
            self.controls.append(widget)
        return widget

    def label(self, parent, text, *, muted=False):
        return ttk.Label(parent, text=text, style="Muted.TLabel" if muted else "TLabel", wraplength=850)

    def text_box(self, parent, height=5, *, readonly=False):
        box = ScrolledText(parent, height=height, wrap="word", font=("Microsoft YaHei UI", 10),
                           bg="white", fg="#1e293b", relief="flat", bd=0, padx=12, pady=10,
                           highlightthickness=1, highlightbackground="#dce4f0", undo=not readonly)
        if readonly:
            box.configure(state="disabled")
        return box

    @staticmethod
    def put(box, text):
        old = str(box.cget("state"))
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", str(text))
        box.configure(state=old)

    def field(self, parent, label, key, row, values=None, secret=False):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=7, padx=(0, 18))
        variable = tk.StringVar(value=str(self.config.get(key, "")))
        self.vars[key] = variable
        if values:
            widget = ttk.Combobox(parent, textvariable=variable, values=values)
        else:
            widget = ttk.Entry(parent, textvariable=variable, show="●" if secret else "")
        widget.grid(row=row, column=1, sticky="ew", pady=7)
        return widget

    def _build(self):
        outer = ttk.Frame(self.root, padding=(24, 18, 24, 12))
        outer.pack(fill="both", expand=True)
        header = ttk.Frame(outer)
        header.pack(fill="x")
        ttk.Label(header, text="阅卷工作台", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="自有授权开发版  /  人工复核后使用", style="Muted.TLabel").pack(side="left", padx=16)
        self.button(header, "阅卷记录 / 导出", self.open_records).pack(side="right")
        self.button(header, "激活 / 续费", self.open_license).pack(side="right", padx=8)
        ttk.Label(outer, textvariable=self.license_state, style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        self.guide = tk.StringVar(value="第 1/3 步 · 配置 AI → 填写评分标准 → 导入答案试评")
        ttk.Label(outer, textvariable=self.guide, foreground=BLUE).pack(anchor="w", pady=(8, 6))
        self.tabs = ttk.Notebook(outer)
        self.tabs.pack(fill="both", expand=True)
        self.pages = []
        for name in ("AI设置", "改卷参数", "评分标准", "阅卷平台", "评分过程"):
            page = ttk.Frame(self.tabs, padding=18)
            self.tabs.add(page, text=name)
            self.pages.append(page)
        self._ai_page()
        self._parameter_page()
        self._criteria_page()
        self._platform_page()
        self._process_page()
        bottom = ttk.Frame(outer)
        bottom.pack(fill="x", pady=(12, 0))
        self.status = tk.StringVar(value="就绪 · 尚未调用 AI。Esc 停止当前操作。")
        ttk.Label(bottom, textvariable=self.status, wraplength=760).pack(side="left", fill="x", expand=True)
        self.stop_btn = self.button(bottom, "停止 · Esc", self.stop, guarded=False)
        self.stop_btn.pack(side="right")
        self.stop_btn.state(["disabled"])

    def _ai_page(self):
        p = self.pages[0]
        self.label(p, "连接你的模型服务").pack(anchor="w")
        self.label(p, "兼容 OpenAI Chat Completions；图片阅卷需使用支持视觉输入的模型。", muted=True).pack(anchor="w", pady=(4, 16))
        form = ttk.Frame(p)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        self.field(form, "服务商名称", "provider", 0, ["OpenAI", "自定义兼容服务"])
        self.field(form, "API 基础地址", "base_url", 1)
        self.field(form, "模型名称", "model", 2)
        self.key_entry = self.field(form, "API Key", "api_key", 3, secret=True)
        self.show_key = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text="显示密钥", variable=self.show_key,
                        command=lambda: self.key_entry.configure(show="" if self.show_key.get() else "●")).grid(row=4, column=1, sticky="w")
        actions = ttk.Frame(p)
        actions.pack(fill="x", pady=22)
        self.button(actions, "保存设置", self.save_settings).pack(side="left")
        self.button(actions, "测试连接", self.test_connection, primary=True).pack(side="left", padx=10)
        self.connection = tk.StringVar(value="未测试 · 不会自动联网")
        ttk.Label(p, textvariable=self.connection, wraplength=850).pack(anchor="w", pady=8)
        self.label(p, "密钥由本地后端使用 Windows DPAPI 加密保存。切换服务时，请同时核对地址、模型和密钥。", muted=True).pack(anchor="w", pady=10)

    def _parameter_page(self):
        p = self.pages[1]
        ttk.Label(p, text="题目与给分方式", style="Section.TLabel").pack(anchor="w", pady=(0, 10))
        form = ttk.Frame(p)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        self.field(form, "年级", "grade", 0, ["小学", "初一", "初二", "初三", "高一", "高二", "高三"])
        self.field(form, "学科", "subject", 1, ["语文", "数学", "英语", "物理", "化学", "生物", "历史", "地理", "政治"])
        self.question_type_entry = self.field(form, "题型（手动输入）", "question_type", 2)
        self.field(form, "题目满分", "max_score", 3)
        self.field(form, "打分步长", "score_step", 4)
        self.mode = tk.StringVar(value=next((k for k, v in MODES.items() if v == self.config.get("scoring_mode")), "自动"))
        ttk.Label(form, text="给分模式").grid(row=5, column=0, sticky="w", pady=7)
        ttk.Combobox(form, textvariable=self.mode, values=list(MODES), state="readonly").grid(row=5, column=1, sticky="ew", pady=7)
        for key, text in (("enhanced_recog", "增强识别（由后端与当前模型支持情况决定）"),
                          ("ignore_crossout", "忽略明确划掉、涂改的答案")):
            self.vars[key] = tk.BooleanVar(value=bool(self.config.get(key, False)))
            ttk.Checkbutton(p, text=text, variable=self.vars[key]).pack(anchor="w", pady=(12, 0))
        self.button(p, "保存参数，填写评分标准 →", self.save_and_criteria, primary=True).pack(anchor="w", pady=20)

    def _criteria_page(self):
        p = self.pages[2]
        p.columnconfigure(0, weight=1)
        for row, (key, title) in enumerate((("question", "① 题目"), ("reference_answer", "② 参考答案"), ("rubric", "③ 评分要求"))):
            ttk.Label(p, text=title, style="Section.TLabel").grid(row=row * 2, column=0, sticky="w", pady=(0 if row == 0 else 8, 5))
            box = self.text_box(p, height=3)
            box.insert("1.0", str(self.config.get(key, "")))
            box.grid(row=row * 2 + 1, column=0, sticky="nsew")
            p.rowconfigure(row * 2 + 1, weight=1)
            self.texts[key] = box
        actions = ttk.Frame(p)
        actions.grid(row=6, column=0, sticky="ew", pady=(12, 0))
        self.button(actions, "AI 生成评分要求", self.generate_criteria).pack(side="left")
        self.button(actions, "保存标准，开始试评 →", self.save_and_platform, primary=True).pack(side="right")
        self.label(p, "可自行填写要求；AI 生成会替换当前评分要求，生成结果请人工检查。", muted=True).grid(row=7, column=0, sticky="w", pady=(8, 0))

    def _platform_page(self):
        p = self.pages[3]
        p.columnconfigure(0, weight=1)
        p.rowconfigure(1, weight=1)
        top = ttk.Frame(p)
        top.grid(row=0, column=0, sticky="ew")
        self.button(top, "导入答题图片", self.import_images, primary=True).pack(side="left")
        self.button(top, "框选屏幕试评", lambda: self.pick_screen("capture")).pack(side="left", padx=8)
        self.button(top, "清空图片", self.clear_images).pack(side="left")
        content = ttk.Frame(p)
        content.grid(row=1, column=0, sticky="nsew", pady=(10, 6))
        content.columnconfigure(0, weight=3)
        content.columnconfigure(1, weight=2)
        content.rowconfigure(1, weight=1)
        self.label(content, "输入学生答案（留空时识别所选图片）").grid(row=0, column=0, sticky="w")
        self.answer_text = self.text_box(content, height=4)
        self.answer_text.grid(row=1, column=0, sticky="nsew", padx=(0, 10), pady=6)
        self.preview = tk.Label(content, text="暂无答题图片\n可输入文字进行试评", bg="white", fg="#64748b", relief="flat")
        self.preview.grid(row=0, column=1, rowspan=2, sticky="nsew")
        self.file_info = tk.StringVar(value="未导入图片 · 批量操作仅处理本地图片文件")
        ttk.Label(p, textvariable=self.file_info, style="Muted.TLabel").grid(row=2, column=0, sticky="w")
        actions = ttk.Frame(p)
        actions.grid(row=3, column=0, sticky="ew", pady=(10, 8))
        self.button(actions, "试评当前答案", self.trial, primary=True).pack(side="left")
        self.button(actions, "批量阅卷 · 全部图片", self.batch).pack(side="left", padx=8)
        self.pause_btn = self.button(actions, "暂停", self.toggle_pause, guarded=False)
        self.pause_btn.pack(side="left")
        self.pause_btn.state(["disabled"])
        self.progress = ttk.Progressbar(p, mode="determinate")
        self.progress.grid(row=4, column=0, sticky="ew", pady=(0, 10))
        platform = ttk.LabelFrame(p, text="平台辅助 · 仅用户确认后填入当前分并提交", padding=10)
        platform.grid(row=5, column=0, sticky="ew")
        self.enable_fill = tk.BooleanVar(value=False)
        ttk.Checkbutton(platform, text="启用平台自动填分与提交", variable=self.enable_fill).pack(anchor="w")
        marks = ttk.Frame(platform)
        marks.pack(fill="x", pady=6)
        for title, kind in (("标记答题区域", "region"), ("标记分数位置", "score"), ("标记提交位置", "submit")):
            self.button(marks, title, lambda k=kind: self.pick_screen(k)).pack(side="left", padx=(0, 6))
        self.submit_method = tk.StringVar(value="点击提交")
        ttk.Combobox(marks, textvariable=self.submit_method, values=["点击提交", "回车提交"], state="readonly", width=10).pack(side="left")
        self.mark_info = tk.StringVar(value="尚未标记 · 切换平台页面后请重新标记")
        ttk.Label(platform, textvariable=self.mark_info, style="Muted.TLabel").pack(anchor="w")
        self.button(platform, "确认填入当前分并提交…", self.fill_current).pack(anchor="w", pady=(7, 0))
        continuous = ttk.Frame(platform)
        continuous.pack(fill="x",pady=(6,0))
        ttk.Label(continuous,text="连续份数").pack(side="left")
        self.screen_count=tk.StringVar(value="1")
        ttk.Entry(continuous,textvariable=self.screen_count,width=6).pack(side="left",padx=6)
        self.button(continuous,"连续截图批改…",self.screen_batch,primary=True).pack(side="left")
        self.label(p, "连续批改会最小化本窗口；全局 F8 停止。页面变化检测不能代替平台收分核对。", muted=True).grid(row=6, column=0, sticky="w", pady=(6, 0))

    def _process_page(self):
        p = self.pages[4]
        p.columnconfigure(0, weight=1)
        p.rowconfigure(3, weight=1)
        p.rowconfigure(5, weight=2)
        header = ttk.Frame(p)
        header.grid(row=0, column=0, sticky="ew")
        self.score = tk.StringVar(value="— / —")
        ttk.Label(header, textvariable=self.score, style="Score.TLabel").pack(side="left")
        self.metric = tk.StringVar(value="暂无评分 · 不估算费用")
        ttk.Label(header, textvariable=self.metric, wraplength=650, style="Muted.TLabel").pack(side="left", padx=18)
        nav = ttk.Frame(p)
        nav.grid(row=1, column=0, sticky="ew", pady=(8, 5))
        self.button(nav, "上一份", lambda: self.navigate(-1)).pack(side="left")
        self.button(nav, "下一份", lambda: self.navigate(1)).pack(side="left", padx=6)
        self.button(nav, "阅卷记录 / 导出", self.open_records).pack(side="left")
        self.button(nav, "修改评分标准", lambda: self.tabs.select(2)).pack(side="right")
        ttk.Label(p, text="识别 / 输入的学生答案", style="Section.TLabel").grid(row=2, column=0, sticky="w", pady=(6, 4))
        self.recognized = self.text_box(p, 3, readonly=True)
        self.recognized.grid(row=3, column=0, sticky="nsew")
        ttk.Label(p, text="评分理由", style="Section.TLabel").grid(row=4, column=0, sticky="w", pady=(10, 4))
        self.reason = self.text_box(p, 5, readonly=True)
        self.reason.grid(row=5, column=0, sticky="nsew")
        self.put(self.reason, "尚无阅卷记录。完成一次真实试评后，这里显示分数与依据。")
        correction = ttk.Frame(p)
        correction.grid(row=6, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(correction, text="人工纠分").pack(side="left")
        self.correct_score = tk.StringVar()
        ttk.Entry(correction, textvariable=self.correct_score, width=7).pack(side="left", padx=8)
        self.correct_note = tk.StringVar()
        ttk.Entry(correction, textvariable=self.correct_note, width=28).pack(side="left")
        self.button(correction, "保存纠分", self.correct).pack(side="left", padx=8)
        self.button(correction, "保存为范例", self.save_example).pack(side="right")

    def collect(self, *, api=False, grading=False):
        c = dict(self.config)
        for key, var in self.vars.items():
            c[key] = var.get() if isinstance(var, tk.BooleanVar) else var.get().strip()
        for key, box in self.texts.items():
            c[key] = box.get("1.0", "end-1c").strip()
        try:
            maximum, step = float(c["max_score"]), float(c["score_step"])
        except (ValueError, TypeError):
            raise ValueError("改卷参数：满分和步长必须是数字") from None
        if not math.isfinite(maximum) or not math.isfinite(step) or maximum <= 0 or step <= 0 or step > maximum:
            raise ValueError("改卷参数：请填写正数，步长不能超过满分")
        validate_score(maximum, maximum, step)
        c.update(max_score=maximum, score_step=step, scoring_mode=MODES[self.mode.get()])
        if api and (not c.get("base_url") or not c.get("model")):
            raise ValueError("AI设置：请填写 API 地址、模型名称和密钥")
        if api and not c.get('api_key') and urlsplit(c['base_url']).hostname not in ('localhost','127.0.0.1','::1'):
            raise ValueError("AI设置：请填写服务商 API 密钥（本机模型可留空）")
        if api and not c["base_url"].startswith(("https://", "http://")):
            raise ValueError("AI设置：API 地址需以 https:// 或 http:// 开头")
        if grading and not (c["question"] or c["reference_answer"] or c["rubric"]):
            raise ValueError("评分标准：请先填写题目、参考答案或评分要求")
        return c

    def save_settings(self):
        if self.busy or self.picking:
            return False
        try:
            c = self.collect()
            self.store.save_config(c)
            self.config = c
            self.status.set("设置已保存 · 密钥交由本地后端加密存储")
            return True
        except Exception as exc:
            self.error("保存设置", exc)
            return False

    def save_and_criteria(self):
        if self.save_settings():
            self.tabs.select(2)
            self.guide.set("第 2/3 步 · 填写题目、参考答案与评分要求")

    def save_and_platform(self):
        if self.save_settings():
            self.tabs.select(3)
            self.guide.set("第 3/3 步 · 输入学生答案或导入图片，先试评一份")

    def _safe(self, value):
        text = str(value)
        keys = [str(self.config.get("api_key", "")), self.vars.get("api_key").get() if "api_key" in self.vars else ""]
        for key in keys:
            if key:
                text = text.replace(key, "[密钥已隐藏]")
        text = re.sub(r"(?i)(bearer\s+)[^\s,\"']+", r"\1[隐藏]", text)
        text = re.sub(r"(?i)(api[_-]?key[=:]\s*)[^\s&]+", r"\1[隐藏]", text)
        return text[:1400]

    def error(self, location, exc):
        text = f"{location}：{self._safe(exc)}"
        self.status.set(text + " · 请检查相应输入后重试")
        if not self.smoke and not self.closing:
            messagebox.showerror(location, text, parent=self.root)

    def _set_busy(self, value, kind=""):
        self.busy, self.kind = value, kind
        for widget in self.controls:
            if widget.winfo_exists():
                widget.state(["disabled"] if value else ["!disabled"])
        self.stop_btn.state(["!disabled"] if value else ["disabled"])
        self.pause_btn.state(["!disabled"] if value and kind in ("batch","screen") else ["disabled"])
        self.pause_btn.configure(text="暂停")
        self.root.configure(cursor="watch" if value else "")

    def start(self, kind, work):
        if self.busy or self.picking or self.closing or self.smoke:
            return False
        self.stop_event.clear()
        self.run_gate.set()
        self._set_busy(True, kind)
        self.status.set({"test": "正在测试连接…", "criteria": "正在生成评分要求…", "trial": "正在试评…",
                         "batch": "正在批量阅卷…", "fill": "3 秒后填入当前分并提交 · Esc 取消"}.get(kind, "处理中…"))
        def worker():
            try:
                work()
            except (InterruptedError, GradingCancelled):
                self.events.put(("cancelled", None))
            except Exception as exc:
                self.events.put(("error", exc))
            finally:
                self.events.put(("done", kind))
        self.worker = threading.Thread(target=worker, name=f"grading-{kind}", daemon=True)
        self.worker.start()
        return True

    def _api_config(self, grading=False):
        try:
            return self.collect(api=True, grading=grading)
        except Exception as exc:
            self.error("检查设置", exc)
            return None

    def _license_client(self):
        # Called only by workers; startup and opening the dialog never block on HTTP.
        if self.license_client is None:
            self.license_client = license_from_config()
        return self.license_client

    def require_license(self):
        try:
            result = self._license_client().require_active()
        except LicenseDenied:
            self.events.put(("license_denied", None))
            raise
        self.events.put(("license", result))
        return result

    def open_license(self):
        if self.license_window is not None and self.license_window.winfo_exists():
            self.license_window.lift()
            return
        window = self.license_window = tk.Toplevel(self.root)
        window.title("本机激活 / 续费")
        window.geometry("760x420")
        window.transient(self.root)
        body = ttk.Frame(window, padding=22)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="复制机器码发给卖家，收到对应激活码后输入", style="Section.TLabel").pack(anchor="w")
        try:
            machine = self.license_client.machine_code if self.license_client else get_machine_code()
        except LicenseDenied as exc:
            machine = str(exc)
        ttk.Label(body, text="本机机器码").pack(anchor="w", pady=(18, 4))
        code_row = ttk.Frame(body)
        code_row.pack(fill="x")
        self.license_machine = tk.StringVar(value=machine)
        ttk.Entry(code_row, textvariable=self.license_machine, state="readonly", font=("Consolas", 10)).pack(side="left", fill="x", expand=True)
        def copy_machine():
            window.clipboard_clear(); window.clipboard_append(machine)
            self.status.set("机器码已复制 · 可发送给卖家")
        ttk.Button(code_row, text="复制机器码", command=copy_machine).pack(side="right", padx=(8, 0))
        ttk.Label(body, text="激活码 / 新续费码").pack(anchor="w", pady=(14, 4))
        self.license_code = tk.StringVar()
        self.license_entry = ttk.Entry(body, textvariable=self.license_code, show="●")
        self.license_entry.pack(fill="x")
        ttk.Label(body, textvariable=self.license_state, wraplength=690).pack(anchor="w", pady=14)
        actions = ttk.Frame(body); actions.pack(fill="x")
        def activate():
            if self.busy: return
            value = self.license_code.get().strip()
            if not value:
                self.error("激活", "请输入卖家提供的激活码")
                return
            def work():
                result = self._license_client().activate(value)
                self.events.put(("license", result))
            self.start("license", work)
        def check():
            if not self.busy: self.start("license", self.require_license)
        self.button(actions, "联网激活 / 续费", activate, primary=True).pack(side="left")
        self.button(actions, "重新验证授权", check).pack(side="left", padx=8)
        ttk.Label(body, text="支持月卡、半年卡和永久卡，当前售价以卖家报价为准。\n软件授权不含模型额度。首次激活起算；换机请联系卖家。", wraplength=690,
                  style="Muted.TLabel").pack(anchor="w", pady=(18, 0))
        self.license_entry.focus_set()

    def test_connection(self):
        if self.busy:
            return
        c = self._api_config()
        if c is None:
            return
        self.connection.set("测试中…")
        def work():
            result = GradingService(c, authorize=self.require_license).test_connection()
            if not self.stop_event.is_set():
                self.events.put(("connection", result))
        self.start("test", work)

    def generate_criteria(self):
        if self.busy:
            return
        c = self._api_config(True)
        if c is None:
            return
        if c["rubric"] and not messagebox.askyesno("替换评分要求", "生成成功后将替换当前评分要求，继续？", parent=self.root):
            return
        def work():
            result = GradingService(c, authorize=self.require_license).generate_criteria()
            if not self.stop_event.is_set():
                self.events.put(("criteria", result))
        self.start("criteria", work)

    def import_images(self):
        if self.busy or self.picking:
            return
        paths = filedialog.askopenfilenames(parent=self.root, title="选择答题图片，可多选", filetypes=IMAGE_TYPES)
        if paths:
            self.image_paths = list(dict.fromkeys([*self.image_paths, *paths]))
            self.update_preview()

    def clear_images(self):
        self.image_paths.clear()
        self.update_preview()

    def update_preview(self):
        self.file_info.set(f"已导入 {len(self.image_paths)} 张 · 试评使用第一张；批量忽略文字输入" if self.image_paths else "未导入图片 · 可直接输入文字试评")
        if not self.image_paths:
            self.preview.configure(image="", text="暂无答题图片\n可输入文字进行试评")
            self.preview.image = None
            return
        try:
            with Image.open(self.image_paths[0]) as im:
                image = ImageOps.exif_transpose(im).convert("RGB")
                image.thumbnail((300, 125))
            photo = ImageTk.PhotoImage(image)
            self.preview.configure(image=photo, text="")
            self.preview.image = photo
            self.status.set(f"图片就绪 · {Path(self.image_paths[0]).name}")
        except Exception as exc:
            self.preview.configure(image="", text="图片无法预览")
            self.error("图片预览", exc)

    def _record_payload(self, result, c, path=None):
        result = dict(result)
        result["score"] = validate_score(result["score"], c["max_score"], c["score_step"])
        result.update(max_score=c["max_score"], score_step=c["score_step"], question=c["question"],
                      subject=c["subject"], grade=c["grade"], question_type=c["question_type"],
                      scoring_mode=c["scoring_mode"], rubric=c["rubric"], image_path=path)
        return result

    def trial(self):
        if self.busy:
            return
        c = self._api_config(True)
        if c is None:
            return
        text = self.answer_text.get("1.0", "end-1c").strip()
        path = None if text else (self.image_paths[0] if self.image_paths else None)
        if not text and not path:
            self.error("试评输入", "请先输入学生答案、导入图片或框选屏幕")
            return
        def work():
            result = GradingService(c, authorize=self.require_license).grade(image_path=path, student_text=text, stop_event=self.stop_event)
            if not self.stop_event.is_set():
                self.events.put(("grade", (self._record_payload(result, c, path), None)))
        self.start("trial", work)

    def batch(self):
        if self.busy:
            return
        c = self._api_config(True)
        if c is None:
            return
        paths = list(self.image_paths)
        if not paths:
            self.error("图片批量阅卷", "请先导入答题图片")
            return
        self.batch_done = self.batch_failed = 0
        self.batch_total = len(paths)
        self.progress.configure(maximum=len(paths), value=0)
        def work():
            service = GradingService(c, authorize=self.require_license)
            for index, path in enumerate(paths):
                while not self.run_gate.wait(.1):
                    if self.stop_event.is_set():
                        raise InterruptedError()
                if self.stop_event.is_set():
                    raise InterruptedError()
                self.events.put(("batch_progress", (index, path)))
                try:
                    result = service.grade(image_path=path, student_text="", stop_event=self.stop_event)
                    if self.stop_event.is_set():
                        raise InterruptedError()
                    payload = self._record_payload(result, c, path)
                except (InterruptedError, LicenseDenied):
                    raise
                except Exception as exc:
                    self.events.put(("batch_failure", (index + 1, path, exc)))
                    continue
                ack = threading.Event()
                self.events.put(("grade", (payload, ack)))
                while not ack.wait(.1):
                    if self.stop_event.is_set():
                        raise InterruptedError()
            self.events.put(("batch_complete", None))
        self.start("batch", work)

    def toggle_pause(self):
        if not self.busy or self.kind not in ("batch","screen"):
            return
        if self.run_gate.is_set():
            self.run_gate.clear()
            self.pause_btn.configure(text="继续")
            self.status.set("暂停已请求 · 当前请求会完成并保存，之后不再发送下一张")
        else:
            self.run_gate.set()
            self.pause_btn.configure(text="暂停")
            self.status.set("批量阅卷继续")

    def stop(self):
        if self.busy:
            self.stop_event.set()
            self.run_gate.set()
            self.status.set("停止已请求 · 在途网络请求返回后结束，不再处理后续图片")

    def _poll(self):
        try:
            for _ in range(80):
                event, value = self.events.get_nowait()
                self._dispatch(event, value)
        except queue.Empty:
            pass
        except Exception as exc:
            self.stop_event.set()
            self.run_gate.set()
            self.error("处理任务结果", exc)
        if self.closing and (self.worker is None or not self.worker.is_alive()):
            self._destroy()
            return
        self.after_id = self.root.after(70, self._poll)

    def _dispatch(self, event, value):
        if event == "license":
            names={"monthly":"月卡","halfyear":"半年卡","permanent":"永久卡"}
            expiry=value.get("expires_at")
            until=(datetime.fromtimestamp(expiry, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
                   if expiry is not None else "永久有效")
            self.license_state.set(f"授权正常 · {names.get(value.get('plan_code'), '授权')} · {until} · 每次阅卷联网核验")
            if self.license_window is not None and self.license_window.winfo_exists():
                self.license_code.set("")
        elif event == "license_denied":
            self.license_state.set("授权验证失败 · 请在“激活 / 续费”中处理；历史记录仍可导出")
        elif event == "done":
            self._set_busy(False)
            if self.hidden_for_fill and not self.closing:
                self.root.deiconify()
                self.hidden_for_fill = False
            if self.stop_event.is_set() and not self.closing:
                self.status.set("任务已停止 · 已保存的记录仍可查看")
        elif event == "error":
            if self.kind == "test":
                self.connection.set("连接失败 · 请检查地址、模型、密钥和网络")
            if self.hidden_for_fill:
                self.root.deiconify()
                self.hidden_for_fill = False
            self.error("当前任务失败", value)
        elif event == "cancelled":
            self.status.set("任务已停止")
        elif event == "connection":
            self.connection.set("连接成功 · " + self._safe(value))
            self.status.set("连接测试成功 · 可继续填写评分标准")
        elif event == "criteria":
            self.put(self.texts["rubric"], value)
            self.status.set("评分要求已生成 · 请检查后点击保存标准")
        elif event == "grade":
            payload, ack = value
            try:
                saved = self.store.save_record(payload)
                self.display_record(saved)
                self.refresh_records()
                if ack is not None:
                    self.batch_done += 1
                    self.progress.configure(value=self.batch_done + self.batch_failed)
                    self.status.set(f"批量进度 {self.batch_done + self.batch_failed}/{self.batch_total} · 已保存 {self.batch_done} · 失败 {self.batch_failed}")
                else:
                    self.tabs.select(4)
                    self.status.set("试评完成并保存 · 请核对答案、分数与理由")
            except Exception:
                self.stop_event.set()
                self.run_gate.set()
                raise
            finally:
                if ack is not None:
                    ack.set()
        elif event == "batch_progress":
            index, path = value
            self.status.set(f"正在处理 {index + 1}/{self.batch_total} · {Path(path).name}")
        elif event == "batch_failure":
            index, path, exc = value
            self.batch_failed += 1
            self.progress.configure(value=index)
            self.status.set(f"第 {index} 张失败：{Path(path).name} · {self._safe(exc)}")
        elif event == "batch_complete":
            self.status.set(f"批量结束 · {self.batch_total} 张中保存 {self.batch_done}，失败 {self.batch_failed} · 失败图片可单独试评查看错误")
            if self.batch_done:
                self.tabs.select(4)
        elif event == "filled":
            self.status.set("已调用平台填分与提交 · 请在目标平台核对提交结果")
        elif event == "screen_status":
            self.status.set(value)
        elif event == "screen_complete":
            self.status.set(f"连续截图任务结束 · 已处理 {value} 份，请到目标平台核对收分")

    def refresh_records(self):
        try:
            self.records = self.store.list_records()
        except Exception as exc:
            self.error("读取阅卷记录", exc)
            return
        if hasattr(self, "record_tree") and self.record_tree.winfo_exists():
            self.record_tree.delete(*self.record_tree.get_children())
            self.record_by_item.clear()
            for i, record in enumerate(reversed(self.records)):
                item = self.record_tree.insert("", "end", iid=str(i), values=(record.get("timestamp", ""),
                    f"{record.get('score', '—')} / {record.get('max_score', '—')}", record.get("subject", ""),
                    Path(str(record.get("image_path") or "文字答案")).name, record.get("model", "")))
                self.record_by_item[item] = record
            self.record_count.set(f"共 {len(self.records)} 条真实记录" if self.records else "暂无记录 · 完成一次试评后自动保存")

    def display_record(self, record):
        self.current_record = record
        self.score.set(f"{record.get('score', '—')} / {record.get('max_score', '—')}")
        usage = record.get("usage") or {}
        elapsed = record.get("elapsed_ms")
        timing = f"{float(elapsed) / 1000:.2f} 秒" if isinstance(elapsed, (int, float)) else "用时未知"
        tokens = usage.get("total_tokens", "—") if isinstance(usage, dict) else "—"
        self.metric.set(f"{record.get('model', '模型未知')}  ·  {timing}  ·  Token {tokens}\n{record.get('timestamp', '')}")
        self.put(self.recognized, record.get("student_answer", ""))
        self.put(self.reason, record.get("analysis", ""))
        self.correct_score.set(str(record.get("score", "")))
        self.correct_note.set("")

    def navigate(self, direction):
        if not self.records:
            self.status.set("暂无记录 · 请先进行一次试评")
            return
        ids = [r.get("id") for r in self.records]
        current = self.current_record.get("id") if self.current_record else None
        index = ids.index(current) if current in ids else len(ids) - 1
        self.display_record(self.records[max(0, min(len(ids) - 1, index + direction))])

    def correct(self):
        if not self.current_record:
            self.error("人工纠分", "请先选择一条已保存记录")
            return
        try:
            record = self.current_record
            maximum = record.get("max_score", self.config["max_score"])
            step = record.get("score_step", self.config["score_step"])
            score = validate_score(self.correct_score.get(), maximum, step)
            note = self.correct_note.get().strip()
            if not note:
                raise ValueError("请在分数右侧填写纠分原因")
            saved = self.store.correct_record(record["id"], score, note)
            self.display_record(saved)
            self.refresh_records()
            self.status.set("人工纠分已保存 · 当前分数已更新")
        except Exception as exc:
            self.error("人工纠分", exc)

    def save_example(self):
        if not self.current_record:
            self.error("保存范例", "请先选择一条已保存记录")
            return
        try:
            if not hasattr(self.store, "save_example"):
                raise RuntimeError("当前后端未提供范例保存功能")
            self.store.save_example(self.current_record["id"])
            self.status.set("当前记录已保存为范例")
        except Exception as exc:
            self.error("保存范例", exc)

    def open_records(self):
        if hasattr(self, "records_window") and self.records_window.winfo_exists():
            self.records_window.lift()
            return
        win = self.records_window = tk.Toplevel(self.root)
        win.title("阅卷记录与导出")
        win.geometry("930x480")
        body = ttk.Frame(win, padding=18)
        body.pack(fill="both", expand=True)
        toolbar = ttk.Frame(body)
        toolbar.pack(fill="x", pady=(0, 12))
        self.record_count = tk.StringVar()
        ttk.Label(toolbar, textvariable=self.record_count).pack(side="left")
        self.button(toolbar, "导出 CSV", lambda: self.export("csv")).pack(side="right")
        self.button(toolbar, "导出 HTML 报告", lambda: self.export("html")).pack(side="right", padx=8)
        frame = ttk.Frame(body)
        frame.pack(fill="both", expand=True)
        self.record_tree = ttk.Treeview(frame, columns=("time", "score", "subject", "source", "model"), show="headings", selectmode="browse")
        for key, title, width in (("time", "时间", 190), ("score", "分数", 90), ("subject", "学科", 65), ("source", "来源", 230), ("model", "模型", 170)):
            self.record_tree.heading(key, text=title)
            self.record_tree.column(key, width=width, minwidth=50)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.record_tree.yview)
        self.record_tree.configure(yscrollcommand=scroll.set)
        self.record_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.record_tree.bind("<<TreeviewSelect>>", self.select_record)
        ttk.Label(body, text="单击记录，在主窗口的“评分过程”查看答案、理由并纠分。", style="Muted.TLabel").pack(anchor="w", pady=(10, 0))
        self.refresh_records()

    def select_record(self, _event=None):
        selected = self.record_tree.selection()
        if selected and selected[0] in self.record_by_item:
            self.display_record(self.record_by_item[selected[0]])
            self.tabs.select(4)

    def export(self, kind):
        if not self.records:
            self.error("导出", "暂无记录，请先完成一次真实试评")
            return
        path = filedialog.asksaveasfilename(parent=self.records_window, title="导出阅卷记录", defaultextension="." + kind,
                                          filetypes=[("CSV 文件" if kind == "csv" else "HTML 报告", "*." + kind)])
        if path:
            try:
                (self.store.export_csv if kind == "csv" else self.store.report_html)(path)
                self.status.set(f"已导出：{path}")
            except Exception as exc:
                self.error("导出", exc)

    def pick_screen(self, kind):
        if self.busy or self.picking or self.smoke:
            return
        self.picking = True
        self.root.withdraw()
        def show():
            self.capture_pending = None
            try:
                import ctypes
                origin = (ctypes.windll.user32.GetSystemMetrics(76), ctypes.windll.user32.GetSystemMetrics(77)) if os.name == "nt" else (0, 0)
                image = ImageGrab.grab(all_screens=True)
                def chosen(value):
                    self.picker = None
                    self.picking = False
                    self.root.deiconify()
                    if value is None:
                        self.status.set("屏幕选择已取消")
                        return
                    if kind in ("capture", "region"):
                        self.answer_region = value
                    elif kind == "score":
                        self.score_point = value
                    else:
                        self.submit_point = value
                    self.mark_info.set(f"答题区域 {self.answer_region or '未标记'} · 分数位置 {self.score_point or '未标记'} · 提交位置 {self.submit_point or '未标记'}")
                    if kind == "capture":
                        try:
                            box = (value[0] - origin[0], value[1] - origin[1], value[2] - origin[0], value[3] - origin[1])
                            self.capture_dir.mkdir(parents=True, exist_ok=True)
                            path = self.capture_dir / f"capture-{uuid.uuid4().hex}.png"
                            image.crop(box).save(path)
                            self.image_paths = [str(path)]
                            self.answer_text.delete("1.0", "end")
                            self.update_preview()
                            self.status.set("屏幕选区已保存为答题图片 · 点击“试评当前答案”开始识别评分")
                        except Exception as exc:
                            self.error("保存截图", exc)
                    else:
                        self.status.set("平台位置已标记 · 本次会话有效，页面变化后请重新标记")
                self.picker = ScreenPicker(self.root, image, origin, kind in ("score", "submit"), chosen)
            except Exception as exc:
                self.picking = False
                self.root.deiconify()
                self.error("屏幕选择", exc)
        self.capture_pending = self.root.after(250, show)

    def fill_current(self):
        if self.busy or self.picking or self.smoke:
            return
        try:
            if not self.enable_fill.get():
                raise ValueError("请先勾选“启用平台自动填分与提交”")
            if not self.current_record:
                raise ValueError("请先试评并人工复核当前分数")
            if self.answer_region is None or self.score_point is None:
                raise ValueError("请先标记答题区域和分数位置")
            from .platform import PlatformConfig, fill_and_submit
            cfg = PlatformConfig(answer_region=self.answer_region, score_point=self.score_point,
                                 submit_point=self.submit_point, submit_method="enter" if self.submit_method.get() == "回车提交" else "click")
            cfg.validate()
            record = self.current_record
            score = validate_score(record["score"], record.get("max_score", self.config["max_score"]), record.get("score_step", self.config["score_step"]))
            if not messagebox.askyesno("确认填写并提交", f"将把当前记录的 {score:g} 分填入已标记位置并提交。\n请确认目标页面与当前学生一致。\n确认后有 3 秒切换窗口；可用任务栏回到本程序按 Esc 停止。", parent=self.root):
                return
            def work():
                if self.stop_event.wait(3):
                    raise InterruptedError()
                fill_and_submit(score, cfg, self.stop_event, authorize=self.require_license)
                self.events.put(("filled", None))
            # Minimize only after explicit confirmation; do not cover target input.
            if self.start("fill", work):
                self.root.iconify()
                self.hidden_for_fill = True
        except Exception as exc:
            self.error("平台填分", exc)

    def screen_batch(self):
        if self.busy or self.picking:
            return
        c=self._api_config(True)
        if c is None:
            return
        try:
            if not self.enable_fill.get():
                raise ValueError('请先勾选启用平台填分并标记区域及位置')
            if self.answer_region is None or self.score_point is None:
                raise ValueError('请先标记答题区域和分数位置')
            from .platform import PlatformConfig,emergency_stop
            from .workflow import screen_batch
            cfg=PlatformConfig(self.answer_region,self.score_point,self.submit_point,
                submit_method='enter' if self.submit_method.get()=='回车提交' else 'click')
            cfg.validate()
            count=int(self.screen_count.get())
            if not 1<=count<=10000:
                raise ValueError('连续份数应为 1–10000')
            if not messagebox.askyesno('确认连续截图批改',f'将连续截取 {count} 份作答，调用配置的模型并自动填分提交。\n请先试评并核对标记位置。开始后有 3 秒切换到目标页面。\n窗口会最小化，全局按 F8 可停止。\n页面变化仅是翻页线索，任务后仍需核对平台收分。',parent=self.root):
                return
            self.batch_done=self.batch_failed=0
            self.batch_total=count
            self.progress.configure(maximum=count,value=0)
            def work():
                def persist(result,path):
                    ack=threading.Event()
                    self.events.put(('grade',(self._record_payload(result,c,path),ack)))
                    while not ack.wait(.1):
                        if self.stop_event.is_set():
                            raise InterruptedError()
                with emergency_stop(self.stop_event,self.run_gate):
                    if self.stop_event.wait(3):
                        raise InterruptedError()
                    done=screen_batch(GradingService(c, authorize=self.require_license),cfg,count,self.capture_dir,self.stop_event,self.run_gate,
                        persist,lambda text:self.events.put(('screen_status',text)),authorize=self.require_license)
                    self.events.put(('screen_complete',done))
            if self.start('screen',work):
                self.root.iconify()
                self.hidden_for_fill=True
                self.status.set('3 秒后开始连续截图批改 · 全局 F8 停止')
        except Exception as exc:
            self.error('连续截图批改',exc)

    def close(self):
        if self.closing:
            return
        if self.busy and not self.smoke and not messagebox.askyesno("结束任务并退出", "当前任务仍在进行。停止后退出？在途网络请求可能需等待超时。", parent=self.root):
            return
        self.closing = True
        self.stop_event.set()
        self.run_gate.set()
        if self.capture_pending:
            self.root.after_cancel(self.capture_pending)
            self.capture_pending = None
        if self.picker and self.picker.winfo_exists():
            self.picker.finish(None)
        if self.worker and self.worker.is_alive():
            self.status.set("正在停止并退出 · 等待当前请求返回")
        else:
            self._destroy()

    def _destroy(self):
        if self.after_id:
            try:
                self.root.after_cancel(self.after_id)
            except tk.TclError:
                pass
            self.after_id = None
        self.root.destroy()
        if self._temp:
            self._temp.cleanup()


# Useful for simple launchers and integration checks.
MainWindow = App


def main(argv=None):
    parser = argparse.ArgumentParser(description="阅卷工作台 · 独立复刻版")
    parser.add_argument("--smoke", action="store_true", help="构建并切换全部标签页后退出，不联网，不读取用户配置")
    args = parser.parse_args(argv)
    enable_dpi_awareness()
    smoke_store = tempfile.TemporaryDirectory(prefix="grading-smoke-") if args.smoke else None
    root = tk.Tk()
    failures = []
    def callback_error(exc_type, value, traceback):
        if args.smoke:
            failures.append(f"{exc_type.__name__}: {value}")
        else:
            messagebox.showerror("界面错误", f"{exc_type.__name__}：请检查当前输入后重试", parent=root)
    root.report_callback_exception = callback_error
    try:
        app = App(root, AppStore(Path(smoke_store.name)) if smoke_store else None, smoke=args.smoke)
        if args.smoke:
            def exercise():
                try:
                    for i in range(5):
                        app.tabs.select(i)
                        root.update_idletasks()
                    app.open_records()
                    root.update_idletasks()
                    if len(app.tabs.tabs()) != 5:
                        raise RuntimeError("Expected five tabs")
                    if app.vars['question_type'].get() or app.question_type_entry.winfo_class()!='TEntry':
                        raise RuntimeError('题型必须默认空白且没有预设列表')
                    app.vars['question_type'].set('自定义题型')
                    app.vars['subject'].set('数学')
                    if app.vars['question_type'].get()!='自定义题型':
                        raise RuntimeError('切换学科不能覆盖手动题型')
                    app.vars['question_type'].set('')
                    app.open_license()
                    root.update_idletasks()
                    if not app.license_window.winfo_exists():
                        raise RuntimeError('Expected activation dialog')
                except Exception as exc:
                    failures.append(str(exc))
                finally:
                    app.close()
            root.after(250, exercise)
        root.mainloop()
        if failures:
            raise RuntimeError("Smoke failed: " + "; ".join(failures))
        if args.smoke and sys.stdout is not None:
            print("SMOKE OK: five tabs, manual question type, activation dialog, records viewer; no network or screen capture")
    finally:
        if smoke_store:
            smoke_store.cleanup()


if __name__ == "__main__":
    main()
