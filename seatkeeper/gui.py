# -*- coding: utf-8 -*-
"""桌面界面：学习通抢座助手。"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional

from . import __version__, client_log, core, grab, parallel, power, seatmap, shortcut, startup, theme, tray, update

APP_TITLE = "学习通抢座助手"
ISSUES_URL = "https://github.com/Change-phon/seat-keeper-public/issues"


class App(tk.Tk):
    def __init__(self, start_minimized: bool = False) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("940x960")
        self.minsize(880, 860)
        self.cfg = core.load_config()
        self.theme = "dark" if str(self.cfg.get("theme", "light")).lower() == "dark" else "light"
        self.p = theme.palette(self.theme)
        self._state_key = "idle"
        self._state_detail = ""
        self._login_ok = None
        self.configure(bg=self.p["bg"])
        self.client = core.ChaoxingClient(self.cfg.get("phone", ""), self.cfg.get("password", ""))
        self.engine: grab.GrabEngine | None = None
        self.worker: threading.Thread | None = None
        self.q: queue.Queue = queue.Queue()
        self.rooms: List[core.Room] = []
        self.target_ts: float = 0.0
        self.logged_in = False
        self.permanent_job = None
        self.next_run_ts: float = 0.0
        self._cancel_today_timer = None
        self._updating = False
        self._auto_ran_today = ""
        self._stop_requested = False
        self.seatmap_win = None
        self._open_map_after_login = False
        self._open_reserves_after_login = False
        self._logging_in = False
        self.start_minimized = bool(start_minimized)
        self._sleep_guard_on = False
        self._wake_task_on = False
        self.tray = tray.Tray(lambda: self.q.put(("tray", "show")),
                              lambda: self.q.put(("tray", "start")),
                              lambda: self.q.put(("tray", "quit")))
        self.tray_ok = False

        self._build_style()
        self._build_ui()
        self._apply_theme(self.theme, initial=True)
        self.tray_ok = self.tray.start()
        if start_minimized:
            if self.tray_ok:
                self.withdraw()
            else:
                self.after(300, self.iconify)
        self.after(100, self._drain)
        self.after(200, self._tick)
        self.after(800, self._restore_permanent)
        self.after(1400, self._ensure_shortcut)
        self.after(2600, self._auto_update_check)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ 样式
    def _build_style(self) -> None:
        p = self.p
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(".", background=p["bg"], foreground=p["fg"],
                     font=("Microsoft YaHei UI", 10))
        st.configure("TFrame", background=p["bg"])
        st.configure("TLabelframe", background=p["bg"], bordercolor=p["border"],
                     lightcolor=p["bg"], darkcolor=p["bg"], relief="groove")
        st.configure("TLabelframe.Label", background=p["bg"], foreground=p["fg"])
        st.configure("TLabel", background=p["bg"], foreground=p["fg"])
        st.configure("Hint.TLabel", foreground=p["muted"], background=p["bg"])
        st.configure("Title.TLabel", font=("Microsoft YaHei UI", 15, "bold"),
                     background=p["bg"], foreground=p["fg"])
        st.configure("TButton", padding=(12, 6), background=p["button_bg"],
                     foreground=p["button_fg"], bordercolor=p["border"],
                     lightcolor=p["bg"], darkcolor=p["bg"], focuscolor=p["accent"])
        st.map("TButton",
               background=[("active", p["button_active"]),
                            ("pressed", p["button_active"]),
                            ("disabled", p["bg"])],
               foreground=[("disabled", p["muted"])])
        st.configure("Accent.TButton", padding=(16, 8),
                     font=("Microsoft YaHei UI", 10, "bold"),
                     background=p["accent"], foreground=p["accent_fg"],
                     bordercolor=p["accent"], lightcolor=p["accent"],
                     darkcolor=p["accent"], focuscolor=p["accent"])
        st.map("Accent.TButton",
               background=[("active", p["accent"]), ("pressed", p["accent"]),
                            ("disabled", p["button_bg"])],
               foreground=[("disabled", p["muted"])])
        st.configure("TCheckbutton", background=p["bg"], foreground=p["fg"],
                     indicatorcolor=p["fg"], indicatorbackground=p["entry_bg"],
                     indicatorforeground=p["fg"],
                     upperbordercolor=p["border"], lowerbordercolor=p["border"],
                     focuscolor=p["accent"])
        st.map("TCheckbutton",
               background=[("active", p["bg"])],
               foreground=[("disabled", p["muted"])])
        st.configure("TEntry", fieldbackground=p["entry_bg"], foreground=p["entry_fg"],
                     insertcolor=p["fg"], bordercolor=p["border"],
                     lightcolor=p["bg"], darkcolor=p["bg"], padding=4)
        st.map("TEntry",
               fieldbackground=[("disabled", p["bg"]), ("readonly", p["entry_bg"])],
               foreground=[("disabled", p["muted"])])
        st.configure("TCombobox", fieldbackground=p["entry_bg"],
                     background=p["button_bg"], foreground=p["entry_fg"],
                     arrowcolor=p["fg"], bordercolor=p["border"],
                     lightcolor=p["bg"], darkcolor=p["bg"],
                     selectbackground=p["select_bg"], selectforeground=p["select_fg"],
                     padding=4)
        st.map("TCombobox",
               fieldbackground=[("readonly", p["entry_bg"])],
               foreground=[("readonly", p["entry_fg"])],
               background=[("active", p["button_active"])])
        st.configure("Treeview", background=p["tree_bg"], fieldbackground=p["tree_bg"],
                     foreground=p["tree_fg"], bordercolor=p["border"], rowheight=24)
        st.map("Treeview",
               background=[("selected", p["select_bg"])],
               foreground=[("selected", p["select_fg"])])
        st.configure("Treeview.Heading", background=p["tree_head"],
                     foreground=p["fg"], bordercolor=p["border"], relief="flat")
        st.map("Treeview.Heading", background=[("active", p["button_active"])])
        st.configure("TScrollbar", background=p["scroll_thumb"],
                     troughcolor=p["scroll_trough"], bordercolor=p["bg"],
                     arrowcolor=p["fg"], lightcolor=p["bg"], darkcolor=p["bg"])
        st.map("TScrollbar", background=[("active", p["button_active"])])
        for sb in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
            st.configure(sb, background=p["scroll_thumb"],
                         troughcolor=p["scroll_trough"], bordercolor=p["bg"],
                         arrowcolor=p["fg"], lightcolor=p["bg"], darkcolor=p["bg"])
            st.map(sb, background=[("active", p["button_active"])])
        st.configure("TSeparator", background=p["border"])
        self.option_add("*TCombobox*Listbox.background", p["card"])
        self.option_add("*TCombobox*Listbox.foreground", p["fg"])
        self.option_add("*TCombobox*Listbox.selectBackground", p["select_bg"])
        self.option_add("*TCombobox*Listbox.selectForeground", p["select_fg"])

    def _section(self, parent: tk.Misc, text: str, padding: int = 8) -> ttk.LabelFrame:
        lf = ttk.LabelFrame(parent, padding=padding)
        lbl = ttk.Label(lf, text=text, foreground=self.p["fg"],
                        background=self.p["bg"])
        lf.configure(labelwidget=lbl)
        return lf

    def _sync_text_colors(self) -> None:
        """ttk.Label 在部分主题切换后不会重绘前景色，显式同步一遍。"""
        skip = {self.lbl_state, self.lbl_target, self.lbl_countdown, self.lbl_login}

        def walk(w: tk.Misc):
            for c in w.winfo_children():
                yield c
                yield from walk(c)

        for w in walk(self):
            try:
                if isinstance(w, ttk.Label):
                    if w in skip:
                        continue
                    style = str(w.cget("style"))
                    w.configure(foreground=self.p["muted"] if style == "Hint.TLabel"
                                else self.p["fg"], background=self.p["bg"])
                elif isinstance(w, ttk.Checkbutton):
                    w.configure(foreground=self.p["fg"], background=self.p["bg"])
            except Exception:
                pass

    # ------------------------------------------------------------------ 界面
    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=12)
        root.pack(fill="both", expand=True)

        ttk.Label(root, text="学习通抢座助手", style="Title.TLabel").pack(anchor="w")
        ttk.Label(root, text="登录一次即可长期免登录 · 到点自动选座提交 · 滑块全自动，失败自动换图/换座",
                  style="Hint.TLabel").pack(anchor="w", pady=(2, 10))

        # 账号
        acc = self._section(root, " 账号 ", 8)
        acc.pack(fill="x")
        ttk.Label(acc, text="手机号").grid(row=0, column=0, sticky="w")
        self.var_phone = tk.StringVar(value=self.cfg.get("phone", ""))
        ttk.Entry(acc, textvariable=self.var_phone, width=18).grid(row=0, column=1, padx=(6, 16))
        ttk.Label(acc, text="密码").grid(row=0, column=2, sticky="w")
        self.var_pwd = tk.StringVar(value=self.cfg.get("password", ""))
        ttk.Entry(acc, textvariable=self.var_pwd, width=20, show="*").grid(row=0, column=3, padx=(6, 16))
        self.btn_login = ttk.Button(acc, text="登录测试", command=self._do_login)
        self.btn_login.grid(row=0, column=4)
        self.lbl_login = ttk.Label(acc, text="未登录", style="Hint.TLabel",
                                   foreground=self.p["muted"])
        self.lbl_login.grid(row=0, column=5, padx=(12, 0))

        # 目标
        tgt = self._section(root, " 抢座目标 ", 8)
        tgt.pack(fill="x", pady=(8, 0))
        ttk.Label(tgt, text="自习室").grid(row=0, column=0, sticky="w")
        self.var_room = tk.StringVar()
        self.cmb_room = ttk.Combobox(tgt, textvariable=self.var_room, width=52, state="readonly")
        self.cmb_room.grid(row=0, column=1, columnspan=3, sticky="w", padx=(6, 8))
        self.cmb_room.set(self.cfg.get("room_name", ""))
        ttk.Button(tgt, text="刷新房间", command=self._load_rooms).grid(row=0, column=4)

        ttk.Label(tgt, text="座位号").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.var_seats = tk.StringVar(value=",".join(str(s) for s in self.cfg.get("seats", ["207"])))
        ttk.Entry(tgt, textvariable=self.var_seats, width=60).grid(
            row=1, column=1, columnspan=3, sticky="w", padx=(6, 8), pady=(8, 0))
        ttk.Label(tgt, text="按顺序尝试，逗号分隔", style="Hint.TLabel").grid(
            row=2, column=1, columnspan=3, sticky="w", padx=(6, 0))
        mode_labels = {"off": "同座关闭", "best": "尽量同座", "strict": "严格同座"}
        cur_mode = str(self.cfg.get("same_seat_mode")
                       or ("best" if self.cfg.get("same_seat") else "off")).lower()
        if cur_mode not in mode_labels:
            cur_mode = "off"
        self.var_same_seat_mode = tk.StringVar(value=mode_labels[cur_mode])
        self.cmb_same_seat = ttk.Combobox(
            tgt, textvariable=self.var_same_seat_mode,
            values=[mode_labels["off"], mode_labels["best"], mode_labels["strict"]],
            state="readonly", width=10)
        self.cmb_same_seat.grid(row=2, column=4, sticky="w")
        self.cmb_same_seat.bind("<<ComboboxSelected>>", lambda _e: self._save(silent=True))

        # 时段
        seg = self._section(root, " 时间段（最多 4 段，单次最长 4 小时，勾选即自动逐段预约） ", 8)
        seg.pack(fill="x", pady=(8, 0))
        self.seg_rows: List[Dict[str, Any]] = []
        defaults = self.cfg.get("segments", [])
        for i in range(4):
            d = defaults[i] if i < len(defaults) else {"start": "", "end": ""}
            on = tk.BooleanVar(value=bool(d.get("start")))
            cb = ttk.Checkbutton(seg, variable=on)
            cb.grid(row=i // 2, column=(i % 2) * 4, sticky="w", pady=3)
            sv = tk.StringVar(value=d.get("start", ""))
            ev = tk.StringVar(value=d.get("end", ""))
            ttk.Entry(seg, textvariable=sv, width=8).grid(row=i // 2, column=(i % 2) * 4 + 1, padx=(2, 2))
            ttk.Label(seg, text="至").grid(row=i // 2, column=(i % 2) * 4 + 2)
            ttk.Entry(seg, textvariable=ev, width=8).grid(row=i // 2, column=(i % 2) * 4 + 3, padx=(2, 18))
            self.seg_rows.append({"on": on, "start": sv, "end": ev})

        # 时间设置
        tim = self._section(root, " 放号设置 ", 8)
        tim.pack(fill="x", pady=(8, 0))
        ttk.Label(tim, text="放号时刻").grid(row=0, column=0, sticky="w")
        self.var_release = tk.StringVar(value=self.cfg.get("release_time", "20:00:00"))
        ttk.Entry(tim, textvariable=self.var_release, width=10).grid(row=0, column=1, padx=(6, 16))
        ttk.Label(tim, text="提前启动(秒)").grid(row=0, column=2, sticky="w")
        self.var_lead = tk.StringVar(value=str(self.cfg.get("lead_seconds", 90)))
        ttk.Entry(tim, textvariable=self.var_lead, width=6).grid(row=0, column=3, padx=(6, 16))
        ttk.Label(tim, text="预约日期").grid(row=0, column=4, sticky="w")
        self.var_dayoffset = tk.StringVar(value="次日" if int(self.cfg.get("day_offset", 1)) == 1 else "当天")
        ttk.Combobox(tim, textvariable=self.var_dayoffset, values=["次日", "当天"], width=6,
                     state="readonly").grid(row=0, column=5, padx=(6, 16))
        self.var_test = tk.BooleanVar(value=False)
        ttk.Checkbutton(tim, text="测试模式（10 秒后演练，几秒跑完）",
                        variable=self.var_test).grid(row=0, column=6, sticky="w")
        self.var_auto = tk.BooleanVar(value=bool(self.cfg.get("auto_slider", True)))
        ttk.Checkbutton(tim, text="自动识别并拖动滑块（本地识别）",
                        variable=self.var_auto).grid(row=1, column=0, columnspan=3,
                                                     sticky="w", pady=(6, 0))
        ttk.Label(tim, text="放号时刻准点直接提交（不扣请求）", style="Hint.TLabel").grid(
            row=1, column=4, columnspan=3, sticky="w", pady=(6, 0))
        self.var_fallback = tk.BooleanVar(value=bool(self.cfg.get("manual_fallback", False)))
        ttk.Checkbutton(tim, text="滑块失败时等我手动拖（不勾选 = 自动换图/换座继续，推荐）",
                        variable=self.var_fallback).grid(row=2, column=0, columnspan=6,
                                                         sticky="w", pady=(6, 0))

        # 永久运行 / 后台
        perm = self._section(root, " 永久运行 / 后台 ", 4)
        perm.pack(fill="x", pady=(6, 0))
        self.var_permanent = tk.BooleanVar(value=bool(self.cfg.get("permanent", False)))
        ttk.Checkbutton(perm, text="永久运行（每天按放号时刻自动，直到取消）",
                        variable=self.var_permanent,
                        command=self._toggle_permanent).grid(row=0, column=0, columnspan=4,
                                                             sticky="w")
        self.var_background = tk.BooleanVar(value=bool(self.cfg.get("background", True)))
        ttk.Checkbutton(perm, text="关闭窗口后最小化到托盘继续跑",
                        variable=self.var_background,
                        command=self._save).grid(row=0, column=4, columnspan=4, sticky="w")
        self.var_autostart = tk.BooleanVar(value=bool(self.cfg.get("autostart", False)))
        ttk.Checkbutton(perm, text="开机自启（登录 Windows 后自动打开）",
                        variable=self.var_autostart,
                        command=self._toggle_autostart).grid(row=1, column=0, columnspan=4,
                                                             sticky="w", pady=(4, 0))
        self.var_prevent_sleep = tk.BooleanVar(value=bool(self.cfg.get("prevent_sleep", True)))
        ttk.Checkbutton(perm, text="阻止电脑自动睡眠",
                        variable=self.var_prevent_sleep,
                        command=self._toggle_sleep).grid(row=1, column=4, columnspan=4,
                                                         sticky="w", pady=(4, 0))
        self.var_parallel = tk.BooleanVar(value=bool(self.cfg.get("parallel", False)))
        ttk.Checkbutton(perm, text="4 路并行（每个时段一个浏览器，滑块错开）",
                        variable=self.var_parallel,
                        command=self._toggle_parallel).grid(row=2, column=0, columnspan=6,
                                                            sticky="w", pady=(4, 0))
        self.var_dark = tk.BooleanVar(value=(self.theme == "dark"))
        ttk.Checkbutton(perm, text="深色模式", variable=self.var_dark,
                        command=self._toggle_theme).grid(row=2, column=6, columnspan=2,
                                                         sticky="w", pady=(4, 0))
        self.var_cancel_today = tk.BooleanVar(value=bool(self.cfg.get("cancel_today", False)))
        ttk.Checkbutton(perm, text="预约前释放当天已有预约（释放当天名额）",
                        variable=self.var_cancel_today,
                        command=self._toggle_cancel_today).grid(row=3, column=0, columnspan=6,
                                                                sticky="w", pady=(4, 0))
        self.var_auto_update = tk.BooleanVar(value=bool(self.cfg.get("auto_update", False)))
        ttk.Checkbutton(perm, text="自动更新", variable=self.var_auto_update,
                        command=self._toggle_auto_update).grid(row=3, column=6, columnspan=2,
                                                               sticky="w", pady=(4, 0))
        self.var_next = tk.StringVar(value="")
        ttk.Label(perm, textvariable=self.var_next, style="Hint.TLabel").grid(
            row=4, column=0, columnspan=8, sticky="w", pady=(4, 0))

        # 按钮
        bar = ttk.Frame(root)
        bar.pack(fill="x", pady=(10, 6))
        self.btn_start = ttk.Button(bar, text="▶  开始抢座", style="Accent.TButton", command=self._start)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(bar, text="■  停止", command=self._stop, state="disabled")
        self.btn_stop.pack(side="left", padx=8)
        ttk.Button(bar, text="我的预约", command=self._show_reserves).pack(side="left", padx=8)
        ttk.Button(bar, text="▦  座位图", command=self._show_seatmap).pack(side="left", padx=8)
        self.btn_save = ttk.Button(bar, text="保存配置", command=self._save)
        self.btn_save.pack(side="right")
        ttk.Button(bar, text="检查更新", command=self._check_updates).pack(
            side="right", padx=(0, 8))
        ttk.Button(bar, text="快捷方式", command=self._create_shortcuts).pack(
            side="right", padx=(0, 8))

        # 状态
        st = ttk.Frame(root)
        st.pack(fill="x")
        self.var_state = tk.StringVar(value="待命")
        self.lbl_state = ttk.Label(st, textvariable=self.var_state, font=("Microsoft YaHei UI", 11, "bold"),
                                   foreground=self.p["state_idle"])
        self.lbl_state.pack(side="left")
        self.var_target = tk.StringVar(value="预约目标：次日")
        self.lbl_target = ttk.Label(st, textvariable=self.var_target, foreground=self.p["muted"],
                                    font=("Microsoft YaHei UI", 9))
        self.lbl_target.pack(side="left", padx=(16, 0))
        self.var_countdown = tk.StringVar(value="")
        self.lbl_countdown = ttk.Label(st, textvariable=self.var_countdown,
                                       foreground=self.p["accent"],
                                       font=("Consolas", 12, "bold"))
        self.lbl_countdown.pack(side="right")

        # 日志
        logf = self._section(root, " 运行日志 ", 6)
        logf.pack(fill="both", expand=True, pady=(6, 0))
        self.txt = tk.Text(logf, height=14, bg=self.p["log_bg"], fg=self.p["log_fg"],
                           insertbackground=self.p["fg"], relief="flat",
                           selectbackground=self.p["accent"],
                           selectforeground=self.p["accent_fg"],
                           font=("Consolas", 9), wrap="word")
        sb = ttk.Scrollbar(logf, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(fill="both", expand=True)

    # ------------------------------------------------------------------ 日志/状态
    def log(self, msg: str) -> None:
        try:
            os.makedirs(core.DATA_DIR, exist_ok=True)
            with open(os.path.join(core.DATA_DIR, "run.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("[%m-%d %H:%M:%S] ") + str(msg) + "\n")
        except Exception:
            pass
        self.q.put(("log", msg))

    def _notify(self, text: str) -> None:
        try:
            if self.tray_ok:
                self.tray.notify(str(text))
        except Exception:
            pass

    def _drain(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self.txt.insert("end", time.strftime("[%H:%M:%S] ") + str(payload) + "\n")
                    self.txt.see("end")
                elif kind == "state":
                    state, detail = payload
                    self._apply_state(state, detail)
                elif kind == "login":
                    ok, text = payload
                    self._logging_in = False
                    self._login_ok = bool(ok)
                    self.lbl_login.configure(
                        text=text,
                        foreground=self.p["state_ok"] if ok else self.p["state_err"])
                    if ok and self._open_map_after_login:
                        self._open_map_after_login = False
                        self._show_seatmap()
                    if ok and self._open_reserves_after_login:
                        self._open_reserves_after_login = False
                        self._show_reserves()
                    if not ok:
                        self._open_map_after_login = False
                        self._open_reserves_after_login = False
                elif kind == "rooms":
                    self._fill_rooms(payload)
                elif kind == "reserves":
                    self._reserve_dialog(payload)
                elif kind == "engine_done":
                    self.btn_start.configure(state="normal")
                    self.btn_stop.configure(state="disabled")
                    self.target_ts = 0.0
                    if self.var_permanent.get():
                        self._schedule_permanent()
                    self._maybe_remind_failed_run()
                elif kind == "tray":
                    if payload == "show":
                        self._show_window()
                    elif payload == "start":
                        self._start()
                    elif payload == "quit":
                        self._quit()
                elif kind == "notify":
                    self._notify(str(payload))
                elif kind == "update_available":
                    rel, auto = payload
                    notes = update.release_notes(rel)
                    if auto:
                        self.log(f"发现新版本 v{rel['version']}，正在自动更新。\n"
                                 f"更新内容：\n{notes}")
                        self._begin_update(rel, True)
                    elif messagebox.askyesno(
                            "发现更新",
                            f"发现新版本 v{rel['version']}（当前 {__version__}）。\n\n"
                            f"更新内容：\n{notes}\n\n"
                            "是否立即更新？\n"
                            "更新会下载新代码、自动重启；\n"
                            "data/config.json 和浏览器登录态会保留。"):
                        self._begin_update(rel, False)
                elif kind == "update_result":
                    failed, text, auto = payload
                    self.log(text)
                    if not auto:
                        if failed:
                            messagebox.showerror("检查更新", text)
                        else:
                            messagebox.showinfo("检查更新", text)
                elif kind == "update_failed":
                    text, auto = payload
                    self._updating = False
                    self.log(f"更新失败：{text}")
                    if not auto:
                        messagebox.showerror("更新失败", text)
                elif kind == "update_ready":
                    self.log("更新已准备，程序即将重启…")
                    self.after(250, self._quit)
        except queue.Empty:
            pass
        self.after(120, self._drain)

    def _apply_state(self, state: str, detail: str) -> None:
        text_map = {
            "waiting": "⏳ 等待放号",
            "presolve": "🤖 预验证滑块",
            "ready": "✅ 预验证完成",
            "running": "🚀 正在提交",
            "captcha": "🤖 滑块验证",
            "solved": "✅ 滑块已通过",
            "success": "✅ 预约成功",
            "done": "🎉 全部完成",
            "failed": "😞 未抢到",
            "error": "❌ 出错",
            "idle": "待命",
        }
        self._state_key = state
        self._state_detail = detail
        text = text_map.get(state, state)
        self.var_state.set(text + (f" · {detail}" if detail else ""))
        self.lbl_state.configure(foreground=self._state_color(state))
        if state in ("captcha", "success", "done", "failed", "error"):
            self._beep(0x40 if state in ("captcha", "success", "done") else 0x30)
            if state == "captcha":
                self.attributes("-topmost", True)
                self.after(1500, lambda: self.attributes("-topmost", False))

    def _state_color(self, state: str) -> str:
        key = {
            "waiting": "state_wait", "presolve": "state_wait",
            "ready": "state_ok", "running": "accent",
            "captcha": "state_wait", "solved": "state_ok",
            "success": "state_ok", "done": "state_ok",
            "failed": "state_err", "error": "state_err",
            "idle": "state_idle",
        }.get(state, "state_idle")
        return self.p.get(key, self.p["fg"])

    def _apply_theme(self, name: str, initial: bool = False) -> None:
        self.theme = "dark" if str(name).lower() == "dark" else "light"
        self.p = theme.palette(self.theme)
        self.configure(bg=self.p["bg"])
        self._build_style()
        self._sync_text_colors()
        if hasattr(self, "txt"):
            self.txt.configure(bg=self.p["log_bg"], fg=self.p["log_fg"],
                               insertbackground=self.p["fg"],
                               selectbackground=self.p["accent"],
                               selectforeground=self.p["accent_fg"])
        if hasattr(self, "lbl_state"):
            self.lbl_state.configure(foreground=self._state_color(self._state_key))
            self.lbl_target.configure(foreground=self.p["muted"])
            self.lbl_countdown.configure(foreground=self.p["accent"])
            if self._login_ok is None:
                self.lbl_login.configure(foreground=self.p["muted"])
            else:
                self.lbl_login.configure(
                    foreground=self.p["state_ok"] if self._login_ok else self.p["state_err"])
        if self.seatmap_win is not None:
            try:
                if self.seatmap_win.winfo_exists():
                    self.seatmap_win.apply_theme(self.theme)
            except Exception:
                pass
        if not initial:
            self.update_idletasks()

    def _toggle_theme(self) -> None:
        name = "dark" if self.var_dark.get() else "light"
        self._apply_theme(name)
        try:
            cfg = self._collect()
            core.save_config(cfg)
            self.cfg = cfg
        except Exception:
            self.cfg["theme"] = name
            try:
                core.save_config(self.cfg)
            except Exception:
                pass
        self.log("已切换深色模式" if name == "dark" else "已切换浅色模式")

    def _beep(self, kind: int) -> None:
        try:
            import winsound
            winsound.MessageBeep(kind)
        except Exception:
            try:
                self.bell()
            except Exception:
                pass

    def _tick(self) -> None:
        if self.target_ts:
            left = self.target_ts - time.time()
            if left > 0:
                h, rem = divmod(int(left), 3600)
                m, s = divmod(rem, 60)
                self.var_countdown.set(f"距放号 {h:02d}:{m:02d}:{s:02d}")
            else:
                self.var_countdown.set("已到放号时间")
        self.after(200, self._tick)

    # ------------------------------------------------------------------ 动作
    def _collect(self) -> Dict[str, Any]:
        segments = []
        for row in self.seg_rows:
            if row["on"].get():
                s, e = row["start"].get().strip(), row["end"].get().strip()
                if s and e:
                    segments.append({"start": s, "end": e})
        seats = [x.strip() for x in self.var_seats.get().replace("，", ",").split(",") if x.strip()]
        if len(segments) > 4:
            raise ValueError("最多只能预约 4 个时间段")
        room_label = self.cmb_room.get().strip()
        return {
            "phone": self.var_phone.get().strip(),
            "password": self.var_pwd.get(),
            "room_id": self._room_id() if room_label else int(self.cfg.get("room_id", 0)),
            "room_name": room_label.split("  ")[0] if room_label else self.cfg.get("room_name", ""),
            "seats": seats or ["101"],
            "segments": segments,
            "release_time": self.var_release.get().strip() or "20:00:00",
            "lead_seconds": int(float(self.var_lead.get() or 90)),
            "day_offset": 1 if self.var_dayoffset.get() == "次日" else 0,
            "presolve": False,
            "cancel_today": bool(self.var_cancel_today.get()),
            "auto_update": bool(self.var_auto_update.get()),
            "same_seat_mode": {"同座关闭": "off", "尽量同座": "best",
                               "严格同座": "strict"}.get(self.var_same_seat_mode.get(), "off"),
            "same_seat": self.var_same_seat_mode.get() != "同座关闭",
            "permanent": bool(self.var_permanent.get()),
            "background": bool(self.var_background.get()),
            "autostart": bool(self.var_autostart.get()),
            "prevent_sleep": bool(self.var_prevent_sleep.get()),
            "parallel": bool(self.var_parallel.get()),
            "parallel_stagger": 1.2,
            "parallel_release_stagger": 0.2,
            "parallel_headless": False,
            "theme": "dark" if self.var_dark.get() else "light",
            "auto_slider": bool(self.var_auto.get()),
            "manual_fallback": bool(self.var_fallback.get()),
            "retry_interval": 0.35,
            "max_rounds": 400,
            "segment_seconds": 75,
            "attempt_seconds": 10,
        }

    def _room_id(self) -> int:
        name = self.cmb_room.get()
        for r in self.rooms:
            if r.name == name.split("  ")[0]:
                return r.id
        return int(self.cfg.get("room_id", 0))

    # ------------------------------------------------------------------ 托盘/后台
    def _minimize_to_tray(self) -> None:
        if self.tray_ok:
            self.withdraw()
            self.log("已最小化到系统托盘，后台继续运行")
        else:
            self.iconify()
            self.log("未启用托盘，已最小化到任务栏")

    def _show_window(self) -> None:
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
            self.attributes("-topmost", True)
            self.after(800, lambda: self.attributes("-topmost", False))
        except Exception:
            pass

    def _toggle_autostart(self) -> None:
        if self.var_autostart.get():
            ok = messagebox.askyesno(
                "开机自启",
                "将在 Windows「启动」文件夹放一个隐藏启动的快捷方式。\n"
                "登录 Windows 后会自动以托盘方式打开程序。\n\n确认开启？")
            if not ok:
                self.var_autostart.set(False)
                return
            ok2, info = startup.enable()
            if not ok2:
                messagebox.showerror("开机自启失败", info)
                self.var_autostart.set(False)
                return
            self.log(f"已开启开机自启：{info}")
        else:
            startup.disable()
            self.log("已关闭开机自启")
        self._save(silent=True)

    def _toggle_sleep(self) -> None:
        self._apply_sleep_guard()
        self._save(silent=True)

    def _toggle_cancel_today(self) -> None:
        if self.var_cancel_today.get():
            release_hm = (self.var_release.get().strip() or "20:00:00")[:5]
            ok = messagebox.askyesno(
                "预约前释放当天预约",
                f"开启后，每次开始抢座前（放号前约 10 秒）会释放【当天】包含 {release_hm} 及以后的预约：\n"
                "• 未签到：取消预约；\n"
                "• 已签到 / 暂离 / 被监督：先签退，释放座位；\n"
                "• 当天更早结束的预约不会处理。\n\n"
                "当天这些座位可能被其他人约走，已签到座位会被提前签退。\n\n"
                "确认开启？")
            if not ok:
                self.var_cancel_today.set(False)
                return
        self._save(silent=True)
        self.log("预约前释放当天预约已开启" if self.var_cancel_today.get()
                 else "预约前释放当天预约已关闭")

    def _toggle_auto_update(self) -> None:
        if self.var_auto_update.get():
            ok = messagebox.askyesno(
                "自动更新",
                "开启后每次启动会检查 GitHub 最新版本；\n"
                "发现更新会自动下载、替换程序代码并重启。\n"
                "data/config.json、浏览器登录态和当天预约不会被改动。\n\n"
                "确认开启？")
            if not ok:
                self.var_auto_update.set(False)
                return
        self._save(silent=True)
        self.log("自动更新已开启" if self.var_auto_update.get() else "自动更新已关闭")
        if self.var_auto_update.get():
            self.after(150, lambda: self._check_updates(auto=True))

    def _auto_update_check(self) -> None:
        if self.cfg.get("auto_update") and not self._updating:
            self._check_updates(auto=True)

    def _check_updates(self, auto: bool = False) -> None:
        if self._updating:
            return
        if (not auto) and self.worker and self.worker.is_alive():
            messagebox.showwarning("检查更新", "正在抢座中，请先停止再检查更新。")
            return
        self.log("正在检查 GitHub 最新版本…")

        def work() -> None:
            try:
                rel = update.latest_release()
                if update.is_newer(rel["version"], __version__):
                    self.q.put(("update_available", (rel, auto)))
                else:
                    self.q.put(("update_result",
                                 (False, f"当前已是最新版本 {__version__}", auto)))
            except Exception as e:          # noqa: BLE001
                self.q.put(("update_result", (True, f"检查更新失败：{e}", auto)))

        threading.Thread(target=work, daemon=True).start()

    def _begin_update(self, rel: Dict[str, Any], auto: bool) -> None:
        if self._updating:
            return
        if self.worker and self.worker.is_alive():
            if auto:
                self.log("正在抢座，跳过自动更新")
            else:
                messagebox.showwarning("更新", "正在抢座中，请先停止再更新。")
            return
        self._updating = True
        self.log(f"开始下载新版本 v{rel['version']}…")

        def work() -> None:
            try:
                root = update.download_release(rel, log=self.log)
                update.launch_updater(root, minimized=self.start_minimized, log=self.log)
                self.q.put(("update_ready", None))
            except Exception as e:          # noqa: BLE001
                self.q.put(("update_failed", (str(e), auto)))

        threading.Thread(target=work, daemon=True).start()

    def _toggle_parallel(self) -> None:
        if self.var_parallel.get():
            ok = messagebox.askyesno(
                "开启 4 路并行",
                "会为每个时段各开一个浏览器，共 4 个；滑块启动错开、提交也错峰。\n\n"
                "代价：\n"
                "• 放号前 2–3 分钟 CPU/内存会明显升高\n"
                "• 同账号多会话并发会显著增加风控/异常检测概率\n"
                "• 程序只做时间错开，不能保证不被识别\n\n"
                "确认开启 4 路并行？")
            if not ok:
                self.var_parallel.set(False)
                return
        self._save(silent=True)
        if self.var_permanent.get() and not (self.worker and self.worker.is_alive()):
            self._schedule_permanent()
        self.log("4 路并行已开启" if self.var_parallel.get() else "4 路并行已关闭")

    def _apply_sleep_guard(self) -> None:
        guard = bool(self.var_permanent.get() and self.var_prevent_sleep.get())
        if guard != self._sleep_guard_on:
            ok = power.prevent_sleep(guard)
            self._sleep_guard_on = guard
            if guard:
                self.log("已阻止系统自动睡眠（显示器仍可关闭）" if ok else
                         "阻止自动睡眠失败（系统可能不允许）")
            else:
                self.log("已恢复系统自动睡眠策略")

        # 唤醒/自启任务跟着「永久运行」走，和是否阻止睡眠无关
        task_want = bool(self.var_permanent.get())
        if task_want:
            if not self._wake_task_on:
                if power.wake_task_exists():
                    self._wake_task_on = True
                    self.log("唤醒任务已存在，保持不动")
                else:
                    at = self._wake_time()
                    ok, info = power.enable_wake_task(at)
                    self._wake_task_on = ok
                    if ok:
                        self.log(f"已创建 {at} 唤醒任务（从睡眠中唤醒电脑并自动启动）")
                    else:
                        self.log(f"创建唤醒任务失败：{info}")
        else:
            power.disable_wake_task()
            if self._wake_task_on:
                self.log("已移除唤醒任务")
            self._wake_task_on = False

    def _wake_time(self) -> str:
        try:
            h, m, _s = (int(x) for x in self.cfg.get("release_time", "20:00:00").split(":"))
        except Exception:
            h, m = 19, 55
        total = (h * 60 + m - 5) % (24 * 60)
        return f"{total // 60:02d}:{total % 60:02d}"

    def _release_power(self, keep_wake: bool = False) -> None:
        try:
            if self._sleep_guard_on:
                power.prevent_sleep(False)
                self._sleep_guard_on = False
        except Exception:
            pass
        try:
            if self._wake_task_on and not keep_wake:
                power.disable_wake_task()
                self._wake_task_on = False
        except Exception:
            pass

    def _quit(self) -> None:
        try:
            self._cancel_permanent_job()
        except Exception:
            pass
        # 永久运行开启时保留唤醒/自启任务：到点会把程序拉起来
        self._release_power(keep_wake=bool(self.var_permanent.get()))
        try:
            if self._cancel_today_timer is not None:
                self._cancel_today_timer.cancel()
                self._cancel_today_timer = None
        except Exception:
            pass
        try:
            if self.engine:
                self.engine.stop()
            if self.worker is not None and self.worker.is_alive():
                self.worker.join(timeout=3.0)
        except Exception:
            pass
        try:
            self.tray.stop()
        except Exception:
            pass
        self.destroy()

    def destroy(self) -> None:
        # 任何路径销毁窗口时都要停掉托盘线程，否则 pythonw 进程会残留
        try:
            self._cancel_permanent_job()
        except Exception:
            pass
        try:
            keep = bool(self.var_permanent.get())
        except Exception:
            keep = False
        self._release_power(keep_wake=keep)
        try:
            if self._cancel_today_timer is not None:
                self._cancel_today_timer.cancel()
                self._cancel_today_timer = None
        except Exception:
            pass
        try:
            self.tray.stop()
        except Exception:
            pass
        super().destroy()

    # ------------------------------------------------------------------ 永久运行
    def _release_ts_today(self) -> float:
        try:
            h, m, s = (int(x) for x in self.cfg.get("release_time", "20:00:00").split(":"))
        except Exception:
            h, m, s = 19, 0, 0
        lt = time.localtime(time.time() + self.client.server_offset)
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, s, 0, 0, -1))

    def _next_run_ts(self) -> float:
        release = self._release_ts_today()
        now = time.time() + self.client.server_offset
        lead = float(self.cfg.get("lead_seconds", 90))
        early = max(60.0, lead) if self.cfg.get("parallel") else max(120.0, lead + 30.0)
        start = release - early
        if now >= release:
            today = time.strftime("%Y-%m-%d", time.localtime(now))
            if self._auto_ran_today == today:
                return start + 86400.0
            return now + 2.0
        if start <= now:
            return now + 2.0
        return start

    def _cancel_permanent_job(self) -> None:
        if self.permanent_job is not None:
            try:
                self.after_cancel(self.permanent_job)
            except Exception:
                pass
            self.permanent_job = None
        self.next_run_ts = 0.0
        self.var_next.set("")

    def _schedule_permanent(self) -> None:
        if not self.var_permanent.get():
            return
        self._cancel_permanent_job()
        start = self._next_run_ts()
        self.next_run_ts = start
        now = time.time() + self.client.server_offset
        self.permanent_job = self.after(int(max(0.5, start - now) * 1000), self._permanent_start)
        label = time.strftime("%m-%d %H:%M", time.localtime(start))
        self.var_next.set(f"下次自动运行：{label}")
        self.log(f"⏰ 永久运行：下次自动运行 {label}")

    def _restore_permanent(self) -> None:
        if self.var_autostart.get():
            ok, info = startup.enable()
            self.log(f"已恢复开机自启：{info}" if ok else f"恢复开机自启失败：{info}")
        else:
            startup.disable()
        if self.var_permanent.get():
            self._apply_sleep_guard()
            self.log("永久运行已开启，恢复每日自动调度")
            self._schedule_permanent()

    def _toggle_permanent(self) -> None:
        if not self.var_permanent.get():
            self._cancel_permanent_job()
            self._save(silent=True)
            self._apply_sleep_guard()
            self.log("已关闭永久运行，不再自动启动")
            return
        wake_at = self._wake_time()
        ok = messagebox.askyesno(
            "开启永久运行",
            "开启后程序会每天按放号时刻前自动启动，抢次日的座位，直到你取消勾选。\n\n"
            "需要保持：\n"
            "• 程序窗口一直打开（可最小化到托盘）\n"
            "• 电脑开机\n"
            "• 网络连接正常\n\n"
            f"永久运行会创建一个 {wake_at} 的唤醒任务：电脑睡眠时会唤醒，\n"
            "并自动启动本程序（已运行则单实例直接退出）。\n"
            "如果勾选「阻止电脑自动睡眠」，还会阻止系统空闲睡眠。\n"
            "如果希望重启后也自动运行，请同时勾选「开机自启」。\n\n"
            f"注意：退出程序不会关闭永久运行，{wake_at} 的计划任务会把程序再次拉起；\n"
            "要彻底停止，请取消「永久运行」勾选。\n\n"
            "确认开启永久运行？")
        if not ok:
            self.var_permanent.set(False)
            return
        try:
            cfg = self._collect()
        except Exception as e:                  # noqa: BLE001
            messagebox.showerror("配置有误", str(e))
            self.var_permanent.set(False)
            return
        if not cfg.get("phone") or not cfg.get("password"):
            messagebox.showwarning("无法开启", "请先填写手机号和密码并点「登录测试」。")
            self.var_permanent.set(False)
            return
        if not cfg.get("segments"):
            messagebox.showwarning("无法开启", "请至少勾选一个时间段。")
            self.var_permanent.set(False)
            return
        self._save(silent=True)
        self._apply_sleep_guard()
        self.log("✅ 已开启永久运行，每天放号前自动启动")
        self._schedule_permanent()

    def _permanent_start(self) -> None:
        self.permanent_job = None
        if not self.var_permanent.get():
            return
        release = self._release_ts_today()
        now = time.time() + self.client.server_offset
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        late = now >= release
        if late and self._auto_ran_today == today:
            self.log("⏰ 今天已经自动运行过，等待下一个放号日")
            self._schedule_permanent()
            return
        if self.worker is not None and self.worker.is_alive():
            self.log("⏰ 已有任务在运行，跳过本次自动启动")
            return
        self._auto_ran_today = today
        if late:
            self.log(f"⏰ 已过放号时间 {max(0, int(now - release))} 秒："
                     "立即开始补约，不再等待")
        else:
            self.log("⏰ 永久运行：到点，开始自动抢座")
        try:
            self._start(auto=True)
        except Exception as e:                  # noqa: BLE001
            self.log(f"永久运行启动失败：{e}")
            self._schedule_permanent()

    def _save(self, silent: bool = False) -> None:
        old_segments = self.cfg.get("segments")
        try:
            cfg = self._collect()
        except Exception as e:                  # noqa: BLE001
            messagebox.showerror("配置有误", str(e))
            return
        if not cfg["phone"] or not cfg["password"]:
            messagebox.showwarning("提示", "请先填写手机号和密码")
            return
        if not cfg["segments"]:
            messagebox.showwarning("提示", "请至少勾选一个时间段")
            return
        core.save_config(cfg)
        self.cfg = cfg
        if (self.client.phone, self.client.password) != (cfg["phone"], cfg["password"]):
            self.client = core.ChaoxingClient(cfg["phone"], cfg["password"])
            self.logged_in = False
        if not silent:
            self.log("配置已保存")
        if cfg.get("segments") != old_segments:
            self._show_segment_reminder(cfg)

    def _do_login(self) -> None:
        if self._logging_in:
            return
        self._save(silent=True)
        self._logging_in = True
        self._login_ok = None
        self.lbl_login.configure(text="登录中…", foreground=self.p["muted"])

        def work():
            cli = core.ChaoxingClient(self.cfg["phone"], self.cfg["password"])
            res = cli.login()
            if res["ok"]:
                cli.room_info(int(self.cfg["room_id"]))
                self.client = cli
                self.logged_in = True
                self.q.put(("log", f"登录成功，服务器时间偏差 {cli.server_offset:+.2f}s"))
                self.q.put(("login", (True, "✓ 已登录")))
                try:
                    rooms = cli.rooms(time.strftime("%Y-%m-%d"))
                    self.rooms = rooms
                    labels = [f"{r.name}  ({r.capacity}座 {r.open_time})" for r in rooms]
                    self.q.put(("rooms", labels))
                    self.q.put(("log", f"已加载 {len(rooms)} 个自习室"))
                except Exception as e:          # noqa: BLE001
                    self.q.put(("log", f"加载房间失败：{e}"))
            else:
                self.q.put(("log", f"登录失败：{res['msg']}"))
                self.q.put(("login", (False, "✗ 登录失败")))

        threading.Thread(target=work, daemon=True).start()

    def _load_rooms(self) -> None:
        def work():
            try:
                cli = self.client
                if not self.logged_in:
                    res = cli.login()
                    if not res["ok"]:
                        self.q.put(("log", f"登录失败：{res['msg']}"))
                        self.q.put(("login", (False, "✗ 登录失败")))
                        return
                    self.logged_in = True
                    self.q.put(("login", (True, "✓ 已登录")))
                today = time.strftime("%Y-%m-%d")
                rooms = cli.rooms(today)
                self.rooms = rooms
                labels = [f"{r.name}  ({r.capacity}座 {r.open_time})" for r in rooms]
                self.q.put(("rooms", labels))
                self.q.put(("log", f"已加载 {len(rooms)} 个自习室"))
            except Exception as e:              # noqa: BLE001
                self.q.put(("log", f"加载房间失败：{e}"))

        threading.Thread(target=work, daemon=True).start()

    def _fill_rooms(self, labels: List[str]) -> None:
        self.cmb_room["values"] = labels
        cur = self.cfg.get("room_name", "")
        pick = next((l for l in labels if cur and cur in l), None)
        if not pick:
            pick = labels[0] if labels else ""
        self.cmb_room.set(pick)

    def _start(self, auto: bool = False) -> None:
        if self.worker and self.worker.is_alive():
            return
        self._stop_requested = False
        if not auto:
            self._save(silent=True)
        cfg = dict(self.cfg)
        if not cfg.get("phone") or not cfg.get("password"):
            if auto:
                self.log("永久运行启动失败：缺少手机号/密码")
                self._schedule_permanent()
            else:
                messagebox.showwarning("提示", "请先填写手机号和密码")
            return
        if not cfg.get("segments"):
            if auto:
                self.log("永久运行启动失败：没有勾选时间段")
                self._schedule_permanent()
            else:
                messagebox.showwarning("提示", "请至少勾选一个时间段")
            return
        self.txt.delete("1.0", "end")
        if (not auto) and self.var_test.get():
            cfg["release_time"] = time.strftime("%H:%M:%S", time.localtime(time.time() + 10))
            cfg["day_offset"] = 0
            cfg["dry_run"] = True
            cfg["max_rounds"] = 1
            cfg["lead_seconds"] = 6
            cfg["presolve"] = False
            cfg["manual_fallback"] = False
            cfg["segment_seconds"] = 20
            cfg["attempt_seconds"] = 10
            cfg["segments"] = cfg["segments"][:1]
            cfg["seats"] = ["999"]       # 不存在的座位，保证演练不会真预约
            self.log("🧪 测试模式：10 秒后触发一次（测试座位 999，不会真预约，几秒内跑完）")
        else:
            cfg["dry_run"] = False
        try:
            if not self.logged_in:
                res = self.client.login()
                if res["ok"]:
                    self.logged_in = True
                    self._login_ok = True
                    self.lbl_login.configure(text="✓ 已登录", foreground=self.p["state_ok"])
            self.client.room_info(int(cfg["room_id"]))
        except Exception as e:                  # noqa: BLE001
            self.log(f"同步服务器时间失败（按本地时间）：{e}")
        offset = self.client.server_offset
        cfg["allow_past"] = True
        now_s = grab.server_now(offset)
        rel_ts, target_day = grab.compute_target(now_s, cfg["release_time"],
                                                 cfg["day_offset"], allow_past=True)
        self.target_ts = rel_ts - offset        # 转成本地时间
        rel_label = time.strftime("%m-%d %H:%M", time.localtime(rel_ts))
        self.var_target.set(f"预约目标：{target_day}（放号时刻 {rel_label}）")
        self.log(f"预约目标 {target_day}；放号时刻 {rel_label}（浏览器里显示今天，提交时自动切成目标日）")
        left = rel_ts - now_s
        lead = float(cfg.get("lead_seconds", 90) or 0)
        if left <= 0:
            self.log(f"⏰ 已过放号时间约 {max(0, int(round(-left)))} 秒："
                     "不再等待，立即开始抢")
        elif left <= lead:
            self.log(f"⏱ 距放号仅约 {max(1, int(round(left)))} 秒："
                     "不再等提前启动，按倒计时直接准备")
        if not cfg.get("dry_run"):
            self._preflight_conflicts(cfg, target_day)
            self._choose_same_seat(cfg, target_day)
        use_parallel = (bool(cfg.get("parallel")) and len(cfg.get("segments") or []) > 1
                        and not (not auto and self.var_test.get()))
        if use_parallel:
            self.log("🧵 4 路并行：每个时段一个浏览器，滑块/提交错开")
            self.engine = parallel.ParallelEngine(
                cfg, self.log, lambda s, d="": self.q.put(("state", (s, d))),
                client=self.client, client_ready=self.logged_in)
        else:
            self.engine = grab.GrabEngine(
                cfg, self.log, lambda s, d="": self.q.put(("state", (s, d))),
                client=self.client, client_ready=self.logged_in)
        self._schedule_cancel_today(cfg)
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.worker = threading.Thread(target=self._run_engine, args=(self.engine,), daemon=True)
        self.worker.start()

    def _run_engine(self, engine: grab.GrabEngine) -> None:
        engine.run()
        self.q.put(("engine_done", None))

    def _missing_segments(self) -> Optional[tuple]:
        eng = self.engine
        if eng is None or self._stop_requested:
            return None
        cfg = getattr(eng, "cfg", {}) or {}
        if cfg.get("dry_run"):
            return None
        segments = cfg.get("segments") or []
        if not segments:
            return None
        expected = {(str(s.get("start")), str(s.get("end"))) for s in segments}
        results = getattr(eng, "results", []) or []
        got = set()
        for item in results:
            if not isinstance(item, dict):
                continue
            seg = item.get("segment") or {}
            key = (str(seg.get("start")), str(seg.get("end")))
            if key in expected:
                got.add(key)
        if not got and len(results) >= len(expected):
            return None
        missing = len(expected - got)
        if missing <= 0:
            return None
        return missing, len(expected) - missing, len(expected)

    def _maybe_remind_failed_run(self) -> None:
        info = self._missing_segments()
        if not info:
            return
        missing, success, total = info
        log_path = client_log.current_issue_log()
        if log_path is None:
            log_path = os.path.join(core.DATA_DIR, "run.log")
        self.log(f"⚠️ 未抢到全部时段：成功 {success}/{total}，还差 {missing} 段")
        self.log(f"反馈日志：{log_path}")
        try:
            if self.state() in ("withdrawn", "iconic"):
                self._show_window()
        except Exception:
            pass
        title = "本次没抢到" if success == 0 else "部分时段没抢到"
        text = (
            f"本次预约未全部成功：成功 {success}/{total}，还差 {missing} 段。\n\n"
            f"请把日志上传到 GitHub Issues：\n{ISSUES_URL}\n\n"
            f"日志文件：\n{log_path}\n\n"
            "上传前请打码或删除手机号、密码、Cookie、自习室、座位等个人信息。\n\n"
            "是否现在打开 Issues 页面？"
        )
        try:
            if messagebox.askyesno(title, text):
                webbrowser.open(ISSUES_URL)
        except Exception:
            pass

    def _schedule_cancel_today(self, cfg: Dict[str, Any]) -> None:
        if self._cancel_today_timer is not None:
            try:
                self._cancel_today_timer.cancel()
            except Exception:
                pass
        self._cancel_today_timer = None
        if not cfg.get("cancel_today") or cfg.get("dry_run"):
            return
        cancel_at = self.target_ts - 10.0
        delay = max(0.0, cancel_at - time.time())
        if self.target_ts <= time.time():
            self.log(f"⏱ 已过放号时间：先释放当天 {self._release_hm(cfg)} 及以后占用，再立即开始")
        else:
            self.log(f"⏱ 预约前释放：将在放号前约 "
                     f"{max(0, int(cancel_at - time.time()))} 秒取消当天预约")
        if delay <= 1.0:
            self._cancel_today(cfg)
            return
        t = threading.Timer(delay, self._cancel_today, args=(cfg,))
        t.daemon = True
        self._cancel_today_timer = t
        t.start()

    def _cancel_today(self, cfg: Dict[str, Any]) -> None:
        try:
            rows = self.client.my_reserves()
            today, _cutoff, targets = self._today_release_rows(cfg, rows)
            release_hm = self._release_hm(cfg)
            if not targets:
                self.log(f"预约前释放：当天 {release_hm} 及以后没有需要释放的预约（{today}）")
                return
            cancelled = 0
            signed = 0
            skipped = 0
            failed = 0
            for r in targets:
                status = r.get("status")
                label = self._row_label(r)
                st_text = self._status_label(status)
                if status in (1, 3, 5):
                    self.log(f"预约前释放：签退当天 {label}（{st_text}，释放座位）")
                    try:
                        res = self.client.signback(int(r.get("id")))
                        ok = bool(res.get("success")) if isinstance(res, dict) else True
                        if ok:
                            signed += 1
                            self.log(f"预约前释放：{label} 已签退，座位已释放")
                        else:
                            failed += 1
                            self.log(f"预约前释放：{label} 签退失败："
                                     f"{res.get('msg') if isinstance(res, dict) else res}")
                    except Exception as e:          # noqa: BLE001
                        failed += 1
                        self.log(f"预约前释放：签退 {label} 失败：{e}")
                elif status == 0:
                    self.log(f"预约前释放：取消当天 {label}（待签到，释放座位）")
                    try:
                        res = self.client.cancel(int(r.get("id")))
                        ok = bool(res.get("success")) if isinstance(res, dict) else True
                        if ok:
                            cancelled += 1
                            self.log(f"预约前释放：{label} 已取消，座位已释放")
                        else:
                            failed += 1
                            self.log(f"预约前释放：{label} 取消失败："
                                     f"{res.get('msg') if isinstance(res, dict) else res}")
                    except Exception as e:          # noqa: BLE001
                        failed += 1
                        self.log(f"预约前释放：取消 {label} 失败：{e}")
                else:
                    skipped += 1
                    self.log(f"预约前释放：{label} 状态 {status}（{st_text}），跳过")
            self.log(f"预约前释放完成：签退 {signed} 个，取消 {cancelled} 个，"
                     f"跳过 {skipped} 个，失败 {failed} 个")
            # 再查一遍，确认当天名额真的释放了；签退/取消失败会直接影响次日可预约数量
            try:
                rows2 = self.client.my_reserves()
                _today, _cutoff, remain = self._today_release_rows(cfg, rows2)
                if remain:
                    labels = "、".join(self._row_label(r) for r in remain)
                    self.log(f"⚠️ 当天 {release_hm} 及以后仍有预约未释放：{labels}；"
                             "次日能预约的数量可能不够")
                    self.q.put(("notify", f"当天 {release_hm} 及以后仍有预约未释放，可能少约时段"))
                else:
                    self.log(f"预约前释放：当天 {release_hm} 及以后占用已清空")
            except Exception as e:              # noqa: BLE001
                self.log(f"预约前释放：复核失败：{e}")
        except Exception as e:                  # noqa: BLE001
            self.log(f"预约前释放当天预约失败：{e}")

    @staticmethod
    def _active_reserve(r: Dict[str, Any]) -> bool:
        return r.get("status") in (0, 1, 3, 5, 9)

    @staticmethod
    def _status_label(status: Any) -> str:
        return {0: "待签到", 1: "使用中", 2: "已结束", 3: "暂离中", 5: "被监督中",
                7: "已失效", 9: "待审核"}.get(status, str(status))

    @staticmethod
    def _date_of(r: Dict[str, Any]) -> str:
        try:
            return time.strftime("%Y-%m-%d", time.localtime(int(r.get("startTime") or 0) / 1000))
        except Exception:
            return ""

    def _release_hm(self, cfg: Dict[str, Any]) -> str:
        try:
            return str(cfg.get("release_time") or "20:00:00")[:5]
        except Exception:
            return "20:00"

    def _release_cutoff(self, cfg: Dict[str, Any]) -> float:
        try:
            h, m, s = (int(x) for x in str(cfg.get("release_time") or "20:00:00").split(":"))
        except Exception:
            h, m, s = 20, 0, 0
        offset = float(getattr(self.client, "server_offset", 0.0) or 0.0)
        lt = time.localtime(time.time() + offset)
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, s, 0, 0, -1))

    def _row_label(self, r: Dict[str, Any]) -> str:
        try:
            seat = core.norm_seat(r.get("seatNum") or "")
            st = int(r.get("startTime") or 0) / 1000
            et = int(r.get("endTime") or 0) / 1000
            return (f"{seat} {time.strftime('%H:%M', time.localtime(st))}-"
                    f"{time.strftime('%H:%M', time.localtime(et))}")
        except Exception:
            return str(r.get("seatNum") or "?")

    def _today_release_rows(self, cfg: Dict[str, Any],
                            rows: Optional[List[Dict[str, Any]]] = None) -> tuple:
        if rows is None:
            rows = self.client.my_reserves()
        offset = float(getattr(self.client, "server_offset", 0.0) or 0.0)
        today = time.strftime("%Y-%m-%d", time.localtime(time.time() + offset))
        cutoff = self._release_cutoff(cfg)
        cutoff_ms = cutoff * 1000.0
        out = []
        for r in rows:
            if self._date_of(r) != today:
                continue
            try:
                if int(r.get("endTime") or 0) > cutoff_ms and self._active_reserve(r):
                    out.append(r)
            except Exception:
                continue
        return today, cutoff, out

    def _conflict_info(self, cfg: Dict[str, Any], rows: List[Dict[str, Any]],
                       target_day: str) -> Dict[str, Any]:
        target_rows = [r for r in rows
                       if self._date_of(r) == target_day and self._active_reserve(r)]
        segments = cfg.get("segments") or []
        try:
            y, mo, d = time.strptime(target_day, "%Y-%m-%d")[:3]
        except Exception:
            y = mo = d = 0
        ranges = []
        for seg in segments:
            try:
                sh, sm = (int(x) for x in str(seg.get("start") or "").split(":")[:2])
                eh, em = (int(x) for x in str(seg.get("end") or "").split(":")[:2])
                if not y:
                    continue
                start = time.mktime((y, mo, d, sh, sm, 0, 0, 0, -1)) * 1000.0
                end = time.mktime((y, mo, d, eh, em, 0, 0, 0, -1)) * 1000.0
                if end > start:
                    ranges.append((seg, start, end))
            except Exception:
                continue
        overlap_rows = []
        for r in target_rows:
            try:
                st = float(int(r.get("startTime") or 0))
                et = float(int(r.get("endTime") or 0))
                if any(st < e and et > s for _seg, s, e in ranges):
                    overlap_rows.append(r)
            except Exception:
                continue
        new_segments = 0
        for _seg, s, e in ranges:
            if not any(int(r.get("startTime") or 0) < e and int(r.get("endTime") or 0) > s
                       for r in target_rows):
                new_segments += 1
        return {
            "target_rows": target_rows,
            "overlap_rows": overlap_rows,
            "new_segments": new_segments,
            "projected": len(target_rows) + new_segments,
            "segment_ranges": ranges,
        }

    def _show_segment_reminder(self, cfg: Dict[str, Any]) -> None:
        # 尽量先登录，才能检查目标日已有预约；登录失败不影响保存
        if not self.logged_in and not self._logging_in:
            try:
                res = self.client.login()
                if res.get("ok"):
                    self.logged_in = True
                    self._login_ok = True
                    self.lbl_login.configure(text="✓ 已登录", foreground=self.p["state_ok"])
            except Exception:
                pass
        segments = cfg.get("segments") or []
        seg_text = "、".join(f"{s.get('start')}-{s.get('end')}" for s in segments) or "（无）"
        release_hm = self._release_hm(cfg)
        lines = [
            f"预约时间段已修改（最多 4 段）：{seg_text}",
            "",
            f"每天预约前（放号前约 10 秒）会释放当天包含 {release_hm} 及以后的预约（含已签到座位）：",
            "• 未签到：取消；已签到 / 暂离 / 被监督：先签退，释放座位；",
            "• 当天更早结束的预约不会处理。",
        ]
        offset = float(getattr(self.client, "server_offset", 0.0) or 0.0)
        target_day = ""
        try:
            _rel_ts, target_day = grab.compute_target(
                grab.server_now(offset), str(cfg.get("release_time") or "20:00:00"),
                int(cfg.get("day_offset", 1)), allow_past=True)
            if self.logged_in:
                rows = self.client.my_reserves()
                _today, _cutoff, today_targets = self._today_release_rows(cfg, rows)
                if today_targets:
                    lines.append("")
                    lines.append("当天会释放："
                                 + "；".join(f"{self._row_label(r)}（{self._status_label(r.get('status'))}）"
                                             for r in today_targets))
                else:
                    lines.append(f"当天 {release_hm} 及以后当前没有需要释放的预约。")
                info = self._conflict_info(cfg, rows, target_day)
                target_rows = info["target_rows"]
                lines.append("")
                if target_rows:
                    lines.append(f"目标日 {target_day} 当前已有 {len(target_rows)} 个预约："
                                 + "；".join(self._row_label(r) for r in target_rows))
                else:
                    lines.append(f"目标日 {target_day} 当前没有已有预约。")
                if info["overlap_rows"]:
                    lines.append("⚠️ 与所选时段冲突的已有预约："
                                 + "；".join(self._row_label(r) for r in info["overlap_rows"])
                                 + "。程序会跳过这些时段，不会自动取消目标日的已有座位。")
                if info["projected"] > 4:
                    lines.append(f"⚠️ 目标日已有 {len(target_rows)} 个预约，按当前时段新约后约 "
                                 f"{info['projected']} 个，超过 4 次上限，可能只能约到部分时段。")
            else:
                lines.append("")
                lines.append("尚未登录，无法检查目标日已有预约；开始抢座时会自动跳过已有预约。")
        except Exception as e:                  # noqa: BLE001
            lines.append("")
            lines.append(f"（无法检查目标日已有预约：{e}）")
        lines.append("")
        if target_day:
            lines.append(f"本提醒不会修改预约；如需换掉目标日 {target_day} 已有预约的座位，"
                         "请先在「我的预约」里取消/签退。")
        messagebox.showwarning("时间段已修改", "\n".join(lines))

    def _preflight_conflicts(self, cfg: Dict[str, Any], target_day: str) -> None:
        if not self.logged_in:
            return
        try:
            rows = self.client.my_reserves()
            _today, _cutoff, today_targets = self._today_release_rows(cfg, rows)
            release_hm = self._release_hm(cfg)
            if today_targets:
                self.log(f"🕒 今天 {release_hm} 及以后将由程序释放："
                         + "；".join(f"{self._row_label(r)}（{self._status_label(r.get('status'))}）"
                                     for r in today_targets))
            info = self._conflict_info(cfg, rows, target_day)
            if info["overlap_rows"]:
                self.log("⚠️ 目标日已有预约与配置时段重叠："
                         + "；".join(self._row_label(r) for r in info["overlap_rows"])
                         + "；这些时段会跳过，不会重复预约")
                self.q.put(("notify", "目标日已有预约与配置时段重叠，部分时段会跳过"))
            if info["projected"] > 4:
                self.log(f"⚠️ 目标日已有 {len(info['target_rows'])} 个预约，按当前时段新约后约 "
                         f"{info['projected']} 个，可能超过 4 次上限")
                self.q.put(("notify", "目标日预约数量可能超过 4 次上限"))
        except Exception as e:                  # noqa: BLE001
            self.log(f"预约前冲突检查失败：{e}")

    def _choose_same_seat(self, cfg: Dict[str, Any], target_day: str) -> None:
        """同一座位模式：优先把最能覆盖全部待约时段的座位放到候选第一位。"""
        mode = str(cfg.get("same_seat_mode")
                   or ("best" if cfg.get("same_seat") else "off")).lower()
        if mode not in ("best", "strict"):
            return
        segments = list(cfg.get("segments") or [])
        if len(segments) < 2:
            return
        seats = [core.norm_seat(x) for x in (cfg.get("seats") or []) if str(x).strip()]
        if not seats:
            return
        try:
            try:
                y, mo, d = time.strptime(target_day, "%Y-%m-%d")[:3]
            except Exception:
                return
            ranges = []
            for seg in segments:
                try:
                    sh, sm = (int(x) for x in str(seg.get("start") or "").split(":")[:2])
                    eh, em = (int(x) for x in str(seg.get("end") or "").split(":")[:2])
                    ss = time.mktime((y, mo, d, sh, sm, 0, 0, 0, -1)) * 1000.0
                    ee = time.mktime((y, mo, d, eh, em, 0, 0, 0, -1)) * 1000.0
                    if ee > ss:
                        ranges.append(((seg.get("start"), seg.get("end")), ss, ee))
                except Exception:
                    continue
            if len(ranges) < 2:
                return
            rows = self.client.my_reserves()
            target_rows = [r for r in rows
                           if self._date_of(r) == target_day and self._active_reserve(r)]
            existing_segments = set()
            for key, ss, ee in ranges:
                if any(int(r.get("startTime") or 0) < ee and int(r.get("endTime") or 0) > ss
                       for r in target_rows):
                    existing_segments.add(key)
            pending_ranges = [(key, ss, ee) for key, ss, ee in ranges
                              if key not in existing_segments]
            if existing_segments:
                self.log(f"🪑 同一座位模式：目标日已有 {len(existing_segments)} 个时段预约，"
                         f"只对剩余 {len(pending_ranges)} 个待约时段生效")
            if len(pending_ranges) < 2:
                return
            used = self.client.used_seats(int(cfg["room_id"]), target_day,
                                          "00:00", "23:59", timeout=10)
            taken_by_seg: Dict[tuple, set] = {}
            for key, ss, ee in pending_ranges:
                taken = set()
                for r in used:
                    try:
                        if int(r.get("startTime") or 0) < ee and int(r.get("endTime") or 0) > ss:
                            num = core.norm_seat(r.get("seatNum") or "")
                            if num:
                                taken.add(num)
                    except Exception:
                        continue
                taken_by_seg[key] = taken
            coverage = {s: sum(1 for key, _ss, _ee in pending_ranges
                               if s not in taken_by_seg.get(key, set()))
                        for s in seats}
            best = seats[0]
            best_n = -1
            for s in seats:
                if coverage.get(s, 0) > best_n:
                    best = s
                    best_n = coverage.get(s, 0)
            existing_seats = {core.norm_seat(r.get("seatNum") or "") for r in target_rows
                              if core.norm_seat(r.get("seatNum") or "")}
            if mode == "strict":
                # 严格同座：只允许一个座位，不会换座；某段用不了这个座位就少约
                if len(existing_seats) == 1:
                    only = next(iter(existing_seats))
                    if only in coverage:
                        best = only
                        best_n = coverage[only]
                        self.log(f"严格同座：目标日已有预约在 {only} 号，优先沿用该座位")
                elif len(existing_seats) > 1:
                    self.log("⚠️ 严格同座：目标日已有多个不同座位的预约，"
                             "无法让全部最终同座；只保证新约时段同座")
                cfg["seats"] = [best]
                if best_n <= 0:
                    self.log(f"⚠️ 严格同座：{best} 号在这些待约时段都不可用；"
                             "不换座，可能约不到")
                    self.q.put(("notify", "严格同座：选定座位不可用，不换座，可能少约"))
                elif best_n >= len(pending_ranges):
                    self.log(f"🪑 严格同座：只使用 {best} 号；"
                             f"覆盖全部 {len(pending_ranges)} 个待约时段，不换座")
                else:
                    self.log(f"⚠️ 严格同座：没有座位覆盖全部 {len(pending_ranges)} 个待约时段；"
                             f"只使用 {best} 号（覆盖 {best_n}/{len(pending_ranges)} 段），"
                             "未覆盖时段不换座，可能少约")
                    self.q.put(("notify", f"严格同座：{best} 号只覆盖 "
                                          f"{best_n}/{len(pending_ranges)} 段，其余时段可能少约"))
                if existing_seats and existing_seats != {best}:
                    self.log("⚠️ 严格同座：目标日已有预约不在选定座位 "
                             + "、".join(sorted(existing_seats))
                             + "，最终无法全部同座")
                return
            if best_n <= 0:
                self.log("⚠️ 同一座位模式：待约时段的候选座位都被占用，按普通候选顺序尝试")
                self.q.put(("notify", "同一座位模式：候选座位都被占用，将按普通顺序尝试"))
                return
            cfg["seats"] = [best] + [s for s in seats if s != best]
            if best_n >= len(pending_ranges):
                self.log(f"🪑 同一座位模式：{best} 号在 {len(pending_ranges)} 个待约时段都空闲，"
                         "优先全部使用同一座位")
            else:
                self.log(f"⚠️ 同一座位模式：没有座位覆盖全部 {len(pending_ranges)} 个待约时段；"
                         f"优先 {best} 号（覆盖 {best_n}/{len(pending_ranges)} 段），"
                         "其余时段可能换座")
                self.q.put(("notify", f"同一座位模式：{best} 号只覆盖 "
                                      f"{best_n}/{len(pending_ranges)} 段，其余可能换座"))
        except Exception as e:                  # noqa: BLE001
            self.log(f"同一座位模式检查失败，按普通候选顺序：{e}")

    def _stop(self) -> None:
        self._stop_requested = True
        if self._cancel_today_timer is not None:
            self._cancel_today_timer.cancel()
            self._cancel_today_timer = None
        if self.engine:
            self.engine.stop()
            self.log("已请求停止本次…" +
                     ("（永久运行仍开启，取消请去掉勾选）" if self.var_permanent.get() else ""))
        self.btn_stop.configure(state="disabled")

    # ------------------------------------------------------------------ 预约
    def _show_seatmap(self) -> None:
        if not self.logged_in:
            self._open_map_after_login = True
            if not self._logging_in:
                self._do_login()
            self.log("登录完成后自动打开座位图…")
            return
        if self.seatmap_win is not None and self.seatmap_win.winfo_exists():
            self.seatmap_win.lift()
            self.seatmap_win.focus_force()
            return
        self.seatmap_win = seatmap.SeatMapWindow(self, self.client, self.cfg)

    def _ensure_shortcut(self) -> None:
        def work():
            try:
                paths = shortcut.ensure()
                if paths:
                    self.q.put(("log", f"已创建桌面快捷方式：{paths[0]}"))
            except Exception as e:              # noqa: BLE001
                self.q.put(("log", f"创建快捷方式失败：{e}"))

        threading.Thread(target=work, daemon=True).start()

    def _create_shortcuts(self) -> None:
        def work():
            try:
                paths = shortcut.create(force=True)
                if paths:
                    self.q.put(("log", "已创建桌面/开始菜单快捷方式"))
                else:
                    self.q.put(("log", "快捷方式创建失败（可手动把 启动.bat 发送到桌面）"))
            except Exception as e:              # noqa: BLE001
                self.q.put(("log", f"创建快捷方式失败：{e}"))

        threading.Thread(target=work, daemon=True).start()

    def _show_reserves(self) -> None:
        if not self.logged_in:
            self._open_reserves_after_login = True
            if not self._logging_in:
                self._do_login()
            self.log("登录完成后自动打开「我的预约」…")
            return
        self.log("正在查询我的预约…")

        def work():
            try:
                data = self.client.my_reserves()
                today = time.strftime("%Y-%m-%d")

                def keep(r):
                    try:
                        end = time.strftime(
                            "%Y-%m-%d",
                            time.localtime(int(r.get("endTime") or 0) / 1000))
                        return end >= today
                    except Exception:
                        return True

                data = [r for r in data if keep(r)]
                self.q.put(("reserves", data))
            except Exception as e:              # noqa: BLE001
                self.q.put(("log", f"查询预约失败：{e}"))
                self.q.put(("reserves", []))

        threading.Thread(target=work, daemon=True).start()

    def _reserve_dialog(self, data: List[Dict[str, Any]]) -> None:
        win = tk.Toplevel(self)
        win.title("我的预约")
        win.geometry("620x380")
        win.configure(bg=self.p["bg"])
        cols = ("seat", "room", "time", "status")
        tv = ttk.Treeview(win, columns=cols, show="headings", height=12)
        for c, t, w in (("seat", "座位", 80), ("room", "自习室", 220), ("time", "时间", 200), ("status", "状态", 90)):
            tv.heading(c, text=t)
            tv.column(c, width=w, anchor="w")
        tv.pack(fill="both", expand=True, padx=10, pady=10)
        for it in data:
            st = {0: "待签到", 1: "使用中", 2: "已结束", 3: "暂离中", 5: "被监督中",
                  7: "已失效", 9: "待审核"}.get(it.get("status"), str(it.get("status")))
            tv.insert("", "end", iid=str(it.get("id")), values=(
                it.get("seatNum"),
                it.get("roomName") or it.get("thirdLevelName") or it.get("secondLevelName") or it.get("roomId"),
                f'{core.fmt_ts(it.get("startTime", 0))} - {core.fmt_ts(it.get("endTime", 0))}', st))
        by_id = {str(it.get("id")): it for it in data}

        def do_cancel():
            sel = tv.selection()
            if not sel:
                return
            needs_signback = any(by_id.get(str(i), {}).get("status") in (1, 3, 5) for i in sel)
            msg = (f"选中的 {len(sel)} 个预约中，已签到 / 暂离 / 被监督的会先签退释放座位，"
                   "其余会取消。\n\n确认继续？" if needs_signback
                   else f"取消选中的 {len(sel)} 个预约？")
            if not messagebox.askyesno("确认", msg):
                return

            def work():
                for iid in sel:
                    try:
                        it = by_id.get(str(iid), {})
                        status = it.get("status")
                        label = self._row_label(it)
                        if status in (1, 3, 5):
                            res = self.client.signback(int(iid))
                            action = "签退"
                        elif status == 0:
                            res = self.client.cancel(int(iid))
                            action = "取消"
                        else:
                            self.q.put(("log", f"{label} 状态 {status}，不处理"))
                            continue
                        self.q.put(("log", f"{action} {label}：{res.get('msg') or res}"))
                    except Exception as e:      # noqa: BLE001
                        self.q.put(("log", f"处理失败 {iid}：{e}"))
                win.after(0, win.destroy)

            threading.Thread(target=work, daemon=True).start()

        if not data:
            ttk.Label(win, text="暂无预约记录", foreground=self.p["muted"],
                      background=self.p["bg"]).pack(pady=(0, 4))
        ttk.Button(win, text="取消 / 签退选中预约", command=do_cancel).pack(pady=(0, 10))

    # ------------------------------------------------------------------ 关闭
    def _on_close(self) -> None:
        active = bool(self.worker and self.worker.is_alive())
        if self.var_background.get() and self.tray_ok and (self.var_permanent.get() or active):
            self.withdraw()
            self.tray.notify("已最小化到托盘，永久运行继续")
            return
        self._quit()


def main(minimized: bool = False) -> None:
    try:
        client_log.install()
    except Exception:
        pass
    app = App(start_minimized=minimized)
    app.mainloop()
