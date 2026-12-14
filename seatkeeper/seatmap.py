# -*- coding: utf-8 -*-
"""座位预约情况可视化：横轴时间、纵轴座位，支持切换自习室/日期。"""
from __future__ import annotations

import queue
import re
import threading
import time
import tkinter as tk
from tkinter import ttk
from typing import Any, Dict, List, Optional

from . import core, theme


class SeatMapWindow(tk.Toplevel):
    ROW_H = 17
    HEADER_H = 38
    LEFT_W = 56
    PX_PER_MIN = 1.0

    def __init__(self, master: tk.Misc, cli: core.ChaoxingClient,
                 cfg: Dict[str, Any]) -> None:
        super().__init__(master)
        self.cli = cli
        self.cfg = cfg
        self.p = theme.palette(cfg.get("theme", "light"))
        self._legend_items = []
        self.title("座位预约情况 · 学习通抢座助手")
        self.geometry("1180x820")
        self.minsize(900, 620)
        self.configure(bg=self.p["bg"])
        self.rooms: List[core.Room] = []
        self.room_by_label: Dict[str, core.Room] = {}
        self.cur_room: Optional[core.Room] = None
        self.cur_day = ""
        self.by_seat: Dict[str, List[Dict[str, Any]]] = {}
        self.own_ids: set = set()
        self.res_by_tag: Dict[str, Dict[str, Any]] = {}
        self.open_start = 8 * 60
        self.open_end = 22 * 60
        self.capacity = 100
        self.start_seat = 1
        self.room_info_data: Dict[str, Any] = {}
        self._loading = False
        self._pending_load = False
        self._alive = True
        self._req_key = None
        self.q: queue.Queue = queue.Queue()

        today = time.strftime("%Y-%m-%d")
        tomorrow = time.strftime("%Y-%m-%d", time.localtime(time.time() + 86400))
        self.date_days = [today, tomorrow]
        self.date_labels = [f"今天 {today[5:]}", f"明天 {tomorrow[5:]}"]

        self._build()
        self.after(80, self._load_rooms)
        self.after(120, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._close)

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        top = ttk.Frame(self, padding=(18, 14, 18, 8))
        top.pack(fill="x")
        self.lbl_title = ttk.Label(top, text="座位预约情况",
                                   font=("Microsoft YaHei UI", 16, "bold"),
                                   foreground=self.p["fg"])
        self.lbl_title.pack(anchor="w")
        self.lbl_subtitle = ttk.Label(
            top, text="横轴是时间，纵轴是座位；绿色为空闲，红色为占用，蓝色为你的预约。",
            foreground=self.p["muted"])
        self.lbl_subtitle.pack(anchor="w", pady=(2, 10))

        ctrl = ttk.Frame(top)
        ctrl.pack(fill="x")
        self.lbl_room = ttk.Label(ctrl, text="自习室", foreground=self.p["fg"])
        self.lbl_room.pack(side="left")
        self.var_room = tk.StringVar()
        self.room_cmb = ttk.Combobox(ctrl, textvariable=self.var_room, width=52,
                                     state="readonly")
        self.room_cmb.pack(side="left", padx=(6, 14))
        self.room_cmb.bind("<<ComboboxSelected>>", self._on_room)
        self.lbl_date = ttk.Label(ctrl, text="日期", foreground=self.p["fg"])
        self.lbl_date.pack(side="left")
        self.var_date = tk.StringVar(value=self.date_labels[0])
        self.date_cmb = ttk.Combobox(ctrl, textvariable=self.var_date, width=12,
                                     values=self.date_labels, state="readonly")
        self.date_cmb.pack(side="left", padx=(6, 14))
        self.date_cmb.bind("<<ComboboxSelected>>", self._on_date)
        self.btn_refresh = ttk.Button(ctrl, text="刷新", command=self._load_data)
        self.btn_refresh.pack(side="left")
        ttk.Button(ctrl, text="定位我的预约", command=self._jump_own).pack(
            side="left", padx=(8, 0))
        self.status_var = tk.StringVar(value="准备加载…")
        self.lbl_status = ttk.Label(ctrl, textvariable=self.status_var,
                                    foreground=self.p["muted"])
        self.lbl_status.pack(side="left", padx=(12, 0))

        legend = ttk.Frame(top)
        legend.pack(fill="x", pady=(10, 0))
        self._legend(legend, "free", "空闲")
        self._legend(legend, "busy", "已被占用")
        self._legend(legend, "own", "我的预约")
        self._legend(legend, "own_past", "我的历史")
        self._legend(legend, "past", "已过时段")
        self._legend(legend, "now", "当前时间", line=True)

        wrap = ttk.Frame(self, padding=(18, 4, 18, 8))
        wrap.pack(fill="both", expand=True)
        wrap.columnconfigure(1, weight=1)
        wrap.rowconfigure(1, weight=1)

        self.corner = tk.Label(wrap, text="座位\\时间", bg=self.p["card"],
                               fg=self.p["muted"], font=("Microsoft YaHei UI", 8),
                               bd=0, highlightthickness=1,
                               highlightbackground=self.p["grid"])
        self.corner.grid(row=0, column=0, sticky="nsew")
        self.header = tk.Canvas(wrap, bg=self.p["card"], height=self.HEADER_H,
                                highlightthickness=1,
                                highlightbackground=self.p["grid"], bd=0)
        self.header.grid(row=0, column=1, sticky="ew")

        self.labels_cv = tk.Canvas(wrap, bg=self.p["card"], width=self.LEFT_W,
                                   highlightthickness=1,
                                   highlightbackground=self.p["grid"], bd=0)
        self.labels_cv.grid(row=1, column=0, sticky="ns")

        self.body = tk.Canvas(wrap, bg=self.p["card"], highlightthickness=1,
                              highlightbackground=self.p["grid"], bd=0)
        self.body.grid(row=1, column=1, sticky="nsew")

        self.yscroll = ttk.Scrollbar(wrap, orient="vertical", command=self._yview)
        self.yscroll.grid(row=1, column=2, sticky="ns")
        self.xscroll = ttk.Scrollbar(wrap, orient="horizontal", command=self._xview)
        self.xscroll.grid(row=2, column=1, sticky="ew")
        self.body.configure(xscrollcommand=self.xscroll.set,
                            yscrollcommand=self.yscroll.set)

        self.body.bind("<MouseWheel>", self._on_wheel)
        self.body.bind("<Shift-MouseWheel>", self._on_shift_wheel)
        self.body.bind("<Button-1>", self._on_click)

        bottom = ttk.Frame(self, padding=(18, 0, 18, 12))
        bottom.pack(fill="x")
        self.summary_var = tk.StringVar(value="")
        self.lbl_summary = ttk.Label(bottom, textvariable=self.summary_var,
                                     foreground=self.p["fg"],
                                     font=("Microsoft YaHei UI", 9, "bold"))
        self.lbl_summary.pack(anchor="w")
        self.info_var = tk.StringVar(value="点击座位或色块查看详情")
        self.lbl_info = ttk.Label(bottom, textvariable=self.info_var,
                                  foreground=self.p["muted"])
        self.lbl_info.pack(anchor="w")

    def _legend(self, parent: tk.Misc, color_key: str, text: str,
                line: bool = False) -> None:
        box = tk.Frame(parent, bg=self.p[color_key], width=16, height=12,
                       highlightthickness=0, bd=0)
        box.pack(side="left", padx=(0, 4), pady=2)
        if line:
            box.configure(width=3)
        lbl = tk.Label(parent, text=text, bg=self.p["bg"], fg=self.p["muted"],
                       font=("Microsoft YaHei UI", 8))
        lbl.pack(side="left", padx=(0, 16))
        self._legend_items.append((box, lbl, color_key, line))

    def apply_theme(self, name: str) -> None:
        self.p = theme.palette(name)
        self.cfg["theme"] = "dark" if str(name).lower() == "dark" else "light"
        self.configure(bg=self.p["bg"])
        for w in (self.lbl_title, self.lbl_subtitle, self.lbl_status,
                  self.lbl_summary, self.lbl_info, self.lbl_room, self.lbl_date):
            try:
                w.configure(background=self.p["bg"])
            except Exception:
                pass
        self.lbl_title.configure(foreground=self.p["fg"])
        self.lbl_subtitle.configure(foreground=self.p["muted"])
        self.lbl_status.configure(foreground=self.p["muted"])
        self.lbl_summary.configure(foreground=self.p["fg"])
        self.lbl_info.configure(foreground=self.p["muted"])
        self.lbl_room.configure(foreground=self.p["fg"])
        self.lbl_date.configure(foreground=self.p["fg"])
        self.corner.configure(bg=self.p["card"], fg=self.p["muted"],
                              highlightbackground=self.p["grid"])
        for cv in (self.header, self.labels_cv, self.body):
            cv.configure(bg=self.p["card"], highlightbackground=self.p["grid"])
        for box, lbl, key, _line in self._legend_items:
            box.configure(bg=self.p[key])
            lbl.configure(bg=self.p["bg"], fg=self.p["muted"])
        self._render()

    # ------------------------------------------------------------------ 数据
    def _load_rooms(self) -> None:
        if self._loading:
            return
        self._loading = True
        self.status_var.set("加载自习室…")
        today = time.strftime("%Y-%m-%d")

        def work() -> None:
            try:
                rooms = self.cli.rooms(today)
                self.q.put(("rooms", rooms))
            except Exception as e:              # noqa: BLE001
                self.q.put(("error", f"加载自习室失败：{e}"))

        threading.Thread(target=work, daemon=True).start()

    def _rooms_ready(self, rooms: List[core.Room]) -> None:
        self._loading = False
        self.rooms = rooms
        self.room_by_label = {}
        labels = []
        for r in rooms:
            label = f"{r.name}  ({r.capacity}座)"
            labels.append(label)
            self.room_by_label[label] = r
        self.room_cmb["values"] = labels
        target = int(self.cfg.get("room_id", 0) or 0)
        pick = next((l for l, r in self.room_by_label.items() if r.id == target), None)
        if not pick and labels:
            pick = labels[0]
        if pick:
            self.var_room.set(pick)
            self.cur_room = self.room_by_label[pick]
            self._load_data()
        else:
            self.status_var.set("没有可选自习室")

    def _on_room(self, _event=None) -> None:
        room = self.room_by_label.get(self.var_room.get())
        if room:
            self.cur_room = room
            if self._loading:
                self._pending_load = True
            else:
                self._load_data()

    def _on_date(self, _event=None) -> None:
        idx = self.date_cmb.current()
        self.cur_day = self.date_days[max(0, idx)]
        if self._loading:
            self._pending_load = True
        else:
            self._load_data()

    def _load_data(self) -> None:
        if self._loading:
            self._pending_load = True
            return
        if self.cur_room is None:
            self._load_rooms()
            return
        idx = self.date_cmb.current()
        self.cur_day = self.date_days[max(0, idx)]
        room = self.cur_room
        day = self.cur_day
        self._loading = True
        self.btn_refresh.configure(state="disabled")
        self.status_var.set("加载预约数据…")
        self._req_key = (room.id, day)

        def work() -> None:
            try:
                try:
                    info = self.cli.room_info(room.id)
                except Exception:
                    info = {}
                used = self.cli.used_seats(room.id, day, "00:00", "23:59")
                mine = self.cli.my_reserves()
                self.q.put(("data", (room, day, used, mine, info)))
            except Exception as e:              # noqa: BLE001
                self.q.put(("error", f"加载预约失败：{e}"))

        threading.Thread(target=work, daemon=True).start()

    def _data_ready(self, room: core.Room, day: str,
                    used: List[Dict[str, Any]], mine: List[Dict[str, Any]],
                    info: Dict[str, Any]) -> None:
        self._loading = False
        self.btn_refresh.configure(state="normal")
        if (room.id, day) != self._req_key:
            if self._pending_load:
                self._pending_load = False
                self.after(10, self._load_data)
            return
        self.cur_room = room
        self.cur_day = day
        self.room_info_data = info or {}
        sr = (info or {}).get("seatRoom") or {}
        try:
            self.start_seat = int(sr.get("startSeatNum") or 1)
        except Exception:
            self.start_seat = 1
        try:
            self.capacity = int(sr.get("capacity") or room.capacity or 100)
        except Exception:
            self.capacity = int(room.capacity or 100)
        self.capacity = max(1, self.capacity)
        self.own_ids = {r.get("id") for r in mine if r.get("id") is not None}
        own_uids = {r.get("uid") for r in mine if r.get("uid")}
        self.by_seat = {}
        total = 0
        day_start = int(time.mktime(time.strptime(day, "%Y-%m-%d")) * 1000)
        self.day_start_ms = day_start
        day_end = day_start + 86400000
        existing_keys = set()
        for r in used:
            try:
                if r.get("status") not in (0, 1, 3):
                    continue
                st = max(int(r.get("startTime") or 0), day_start)
                et = min(int(r.get("endTime") or 0), day_end)
                if et <= st:
                    continue
                seat = core.norm_seat(r.get("seatNum") or "")
                if not seat.isdigit():
                    continue
                item = {"seat": seat, "start": st, "end": et,
                        "own": (r.get("id") in self.own_ids) or (r.get("uid") in own_uids),
                        "status": r.get("status"), "past": False}
                self.by_seat.setdefault(seat, []).append(item)
                existing_keys.add((seat, st, et))
                total += 1
            except Exception:
                continue
        # usedseat 接口对“今天已结束”的预约可能不返回，自己约过的用 my_reserves 补上
        for r in mine:
            try:
                if int(r.get("roomId") or 0) != int(room.id):
                    continue
                if r.get("status") not in (0, 1, 2, 3):
                    continue
                st = max(int(r.get("startTime") or 0), day_start)
                et = min(int(r.get("endTime") or 0), day_end)
                if et <= st:
                    continue
                seat = core.norm_seat(r.get("seatNum") or "")
                if not seat.isdigit():
                    continue
                key = (seat, st, et)
                if key in existing_keys:
                    for item in self.by_seat.get(seat, []):
                        if item["start"] == st and item["end"] == et:
                            item["own"] = True
                    continue
                self.by_seat.setdefault(seat, []).append(
                    {"seat": seat, "start": st, "end": et, "own": True,
                     "status": r.get("status"),
                     "past": r.get("status") == 2})
                existing_keys.add(key)
                total += 1
            except Exception:
                continue
        self.status_var.set(f"更新于 {time.strftime('%H:%M:%S')} · {total} 条预约")
        self._render()
        if self._pending_load:
            self._pending_load = False
            self.after(10, self._load_data)

    # ------------------------------------------------------------------ 绘制
    def _open_range(self, room: core.Room) -> tuple:
        # 优先用 room_info 里当天的特殊开放时间（周六/周日可能不同）
        sr = (self.room_info_data or {}).get("seatRoom") or {}
        st = sr.get("seatEngineSpecialTime") or {}
        try:
            wd = time.strptime(self.cur_day, "%Y-%m-%d").tm_wday
            key = ("mon", "tue", "wed", "thur", "fri", "sat", "sun")[wd]
            s = st.get(key + "StartTime")
            e = st.get(key + "EndTime")
            if s and e:
                sh, sm = (int(x) for x in s.split(":"))
                eh, em = (int(x) for x in e.split(":"))
                start, end = sh * 60 + sm, eh * 60 + em
                if end > start:
                    return start, end
        except Exception:
            pass
        m = re.match(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", room.open_time or "")
        if not m:
            return 8 * 60, 22 * 60
        sh, sm, eh, em = (int(x) for x in m.groups())
        start, end = sh * 60 + sm, eh * 60 + em
        if end <= start:
            return 8 * 60, 22 * 60
        return start, end

    def _render(self) -> None:
        if not self.cur_room or not self.cur_day:
            return
        room = self.cur_room
        p = self.p
        self.open_start, self.open_end = self._open_range(room)
        total_min = max(1, self.open_end - self.open_start)
        width = total_min * self.PX_PER_MIN
        grid_h = self.capacity * self.ROW_H

        self.header.delete("all")
        self.labels_cv.delete("all")
        self.body.delete("all")
        self.res_by_tag = {}
        self.header.configure(scrollregion=(0, 0, width, self.HEADER_H))
        self.labels_cv.configure(scrollregion=(0, 0, self.LEFT_W, grid_h))
        self.body.configure(scrollregion=(0, 0, width, grid_h))

        today = time.strftime("%Y-%m-%d")
        now_min = None
        if self.cur_day == today:
            now = time.localtime()
            now_min = now.tm_hour * 60 + now.tm_min
        past_x = 0.0
        if now_min is not None and now_min > self.open_start:
            past_x = (min(now_min, self.open_end) - self.open_start) * self.PX_PER_MIN
            self.header.create_rectangle(0, 0, past_x, self.HEADER_H,
                                         fill=p["past"], outline="")

        # 时间刻度
        for minute in range(self.open_start, self.open_end + 1, 30):
            x = (minute - self.open_start) * self.PX_PER_MIN
            if minute % 60 == 0:
                self.header.create_line(x, self.HEADER_H - 9, x, self.HEADER_H,
                                        fill=p["border"])
                self.header.create_text(x + 3, 6, text=f"{minute // 60:02d}:00",
                                        anchor="nw", fill=p["muted"],
                                        font=("Consolas", 8))
            else:
                self.header.create_line(x, self.HEADER_H - 4, x, self.HEADER_H,
                                        fill=p["grid"])
        self.header.create_line(0, self.HEADER_H - 1, width, self.HEADER_H - 1,
                                fill=p["grid"])

        # 座位行 + 小时竖线
        self.body.create_rectangle(0, 0, width, grid_h, fill=p["free"], outline="")
        if past_x:
            self.body.create_rectangle(0, 0, past_x, grid_h, fill=p["past"], outline="")
        for i in range(self.capacity):
            y = i * self.ROW_H
            seat = f"{self.start_seat + i:03d}"
            own = any(r["own"] for r in self.by_seat.get(seat, []))
            self.labels_cv.create_text(7, y + self.ROW_H / 2, text=seat, anchor="w",
                                       fill=(p["accent"] if own else p["muted"]),
                                       font=("Consolas", 7, "bold" if own else "normal"))
            self.body.create_line(0, y + self.ROW_H, width, y + self.ROW_H, fill=p["grid"])
        for minute in range(self.open_start, self.open_end + 1, 60):
            x = (minute - self.open_start) * self.PX_PER_MIN
            self.body.create_line(x, 0, x, grid_h, fill=p["grid"])

        # 预约色块
        for seat, items in self.by_seat.items():
            try:
                idx = int(seat) - self.start_seat
            except Exception:
                continue
            if idx < 0 or idx >= self.capacity:
                continue
            y = idx * self.ROW_H
            for r in items:
                x1 = ((r["start"] - self.day_start_ms) / 60000 - self.open_start) * self.PX_PER_MIN
                x2 = ((r["end"] - self.day_start_ms) / 60000 - self.open_start) * self.PX_PER_MIN
                if x2 <= 0 or x1 >= width or x2 - x1 < 0.8:
                    continue
                x1 = max(0, x1)
                x2 = min(width, x2)
                tag = f"res_{seat}_{r['start']}_{r['end']}"
                color = (p["own_past"] if r.get("past")
                         else (p["own"] if r["own"] else p["busy"]))
                self.body.create_rectangle(x1 + 0.5, y + 2, x2 - 0.5,
                                           y + self.ROW_H - 2,
                                           fill=color, outline="", tags=(tag,))
                self.res_by_tag[tag] = r

        # 当前时间
        ref_min = self.open_start
        if now_min is not None and self.open_start <= now_min <= self.open_end:
            x = (now_min - self.open_start) * self.PX_PER_MIN
            self.body.create_line(x, 0, x, grid_h, fill=p["now"], dash=(4, 3))
            self.header.create_line(x, 0, x, self.HEADER_H, fill=p["now"], dash=(4, 3))
            self.header.create_text(x + 3, self.HEADER_H - 17, text="现在",
                                    anchor="w", fill=p["now"],
                                    font=("Microsoft YaHei UI", 7, "bold"))
            ref_min = now_min
        elif self.cur_day != today:
            ref_min = self.open_start + 60

        occupied = 0
        for items in self.by_seat.values():
            if any((r["start"] - self.day_start_ms) / 60000 <= ref_min
                   < (r["end"] - self.day_start_ms) / 60000 for r in items):
                occupied += 1
        free = max(0, self.capacity - occupied)
        hh, mm = divmod(ref_min, 60)
        self.summary_var.set(
            f"{self.cur_day}  {room.name}  ·  {hh:02d}:{mm:02d} 空闲 {free} / "
            f"占用 {occupied}  （共 {self.capacity} 座）")

        self.body.yview_moveto(0)
        self.labels_cv.yview_moveto(0)
        self.body.xview_moveto(0)
        self.header.xview_moveto(0)

    # ------------------------------------------------------------------ 交互
    def _xview(self, *args) -> None:
        self.body.xview(*args)
        self.header.xview(*args)

    def _yview(self, *args) -> None:
        self.body.yview(*args)
        self.labels_cv.yview(*args)

    def _on_wheel(self, event) -> None:
        self._yview("scroll", -1 if event.delta > 0 else 1, "units")

    def _on_shift_wheel(self, event) -> None:
        self._xview("scroll", -1 if event.delta > 0 else 1, "units")

    def _on_click(self, event) -> None:
        cx, cy = self.body.canvasx(event.x), self.body.canvasy(event.y)
        for item in reversed(self.body.find_overlapping(cx, cy, cx, cy)):
            for tag in self.body.gettags(item):
                r = self.res_by_tag.get(tag)
                if r:
                    kind = "我的历史" if r.get("past") else (
                        "我的预约" if r["own"] else "已被占用")
                    self.info_var.set(
                        f"座位 {r['seat']}  ·  "
                        f"{self._fmt_ms(r['start'])}–{self._fmt_ms(r['end'])}  ·  "
                        f"{kind}")
                    return
        try:
            seat = int(cy // self.ROW_H) + 1
            minute = int(self.open_start + cx / self.PX_PER_MIN)
        except Exception:
            return
        if 1 <= seat <= self.capacity and self.open_start <= minute <= self.open_end:
            hh, mm = divmod(minute, 60)
            shown = self.start_seat + seat - 1
            self.info_var.set(f"座位 {shown:03d}  ·  {hh:02d}:{mm:02d} 空闲")

    @staticmethod
    def _fmt_ms(ms: int) -> str:
        return time.strftime("%H:%M", time.localtime(ms / 1000))

    def _jump_own(self) -> None:
        seats = []
        for seat, items in self.by_seat.items():
            if any(r["own"] for r in items):
                try:
                    seats.append(int(seat))
                except Exception:
                    pass
        if not seats:
            self.info_var.set("当前自习室/日期没有你的预约")
            return
        row = min(seats) - self.start_seat
        row = max(0, row - 3)
        total = max(1, self.capacity * self.ROW_H)
        frac = (row * self.ROW_H) / total
        self.body.yview_moveto(frac)
        self.labels_cv.yview_moveto(frac)
        self.info_var.set(f"已定位到你的预约（座位 {min(seats):03d}）")

    # ------------------------------------------------------------------ 轮询/关闭
    def _poll(self) -> None:
        if not self._alive:
            return
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "rooms":
                    self._rooms_ready(payload)
                elif kind == "data":
                    self._data_ready(*payload)
                elif kind == "error":
                    self._loading = False
                    self.btn_refresh.configure(state="normal")
                    self.status_var.set(payload)
                    self.info_var.set(payload)
                    if self._pending_load:
                        self._pending_load = False
                        self.after(10, self._load_data)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _close(self) -> None:
        self._alive = False
        self.destroy()
