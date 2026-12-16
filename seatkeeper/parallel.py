# -*- coding: utf-8 -*-
"""4 路并行：每个时段一个独立浏览器，滑块错开启动、提交错峰。"""
from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from . import core, grab


class ParallelEngine:
    def __init__(self, cfg: Dict[str, Any], log: grab.LogFn, status: grab.StatusFn,
                 client: Optional[core.ChaoxingClient] = None,
                 client_ready: bool = False) -> None:
        self.cfg = cfg
        self.log = log
        self.status = status
        self.client = client
        self.client_ready = client_ready
        self.stop_flag = False
        self.children: List[grab.GrabEngine] = []
        self.results: List[Dict[str, Any]] = []
        self._threads: List[threading.Thread] = []

    def stop(self) -> None:
        self.stop_flag = True
        for eng in self.children:
            try:
                eng.stop()
            except Exception:
                pass

    def run(self) -> None:
        try:
            self._run()
        except Exception as e:                  # noqa: BLE001
            self.log(f"❌ 并行出错：{e}")
            self.status("error", str(e))

    def _run(self) -> None:
        cfg = self.cfg
        segments = list(cfg.get("segments") or [])
        seats = [core.norm_seat(x) for x in (cfg.get("seats") or ["207"])]
        if not segments or self.stop_flag:
            return
        if self.client is None or not self.client_ready:
            cli = self.client or core.ChaoxingClient(cfg["phone"], cfg["password"])
            self.log("并行模式：先登录一次，再分给各浏览器复用")
            res = cli.login()
            if not res["ok"]:
                raise RuntimeError(f"登录失败：{res['msg']}")
            cli.room_info(int(cfg["room_id"]))
            self.client = cli
            self.client_ready = True

        n = len(segments)
        stagger = float(cfg.get("parallel_stagger", 1.2) or 0)
        rel_stagger = float(cfg.get("parallel_release_stagger", 0.2) or 0)
        same_seat = (bool(cfg.get("same_seat"))
                     or str(cfg.get("same_seat_mode") or "off").lower() != "off")
        self.status("running", f"4 路并行准备（{n} 个浏览器）")
        self.log(f"🧵 并行模式：{n} 个时段 / {n} 个浏览器，"
                 f"滑块间隔 {stagger:.1f}s，提交间隔 {rel_stagger:.1f}s")
        if same_seat:
            self.log(f"🪑 同一座位模式：各浏览器使用相同候选顺序，优先 {seats[0]}")

        for i, seg in enumerate(segments):
            group = seats if same_seat else (seats[i::n] or [seats[i % len(seats)]])
            child_cfg = dict(cfg)
            child_cfg["segments"] = [seg]
            child_cfg["seats"] = group
            child_cfg["ephemeral"] = True
            child_cfg["headless"] = bool(cfg.get("parallel_headless", False))
            child_cfg["parallel_index"] = i
            child_cfg["presolve_delay"] = round(i * stagger, 2)
            child_cfg["release_delay"] = round(i * rel_stagger, 2)
            child_cfg["max_rounds"] = int(cfg.get("max_rounds", 400))
            label = f"{seg['start']}-{seg['end']}"

            def child_log(msg: str, label: str = label) -> None:
                self.log(f"[{label}] {msg}")

            def child_status(s: str, d: str = "", label: str = label) -> None:
                if s in ("done", "failed", "success", "idle", "error"):
                    self.status("running", f"{label} {d}".strip())
                else:
                    self.status(s, f"{label} {d}".strip())

            eng = grab.GrabEngine(child_cfg, child_log, child_status,
                                  client=self.client, client_ready=True)
            self.children.append(eng)

        for eng in self.children:
            t = threading.Thread(target=eng.run, daemon=True)
            self._threads.append(t)
            t.start()

        for t in self._threads:
            while t.is_alive():
                t.join(timeout=0.4)
                if self.stop_flag:
                    break
            if self.stop_flag:
                break
        if self.stop_flag:
            for t in self._threads:
                t.join(timeout=3.0)

        for eng in self.children:
            self.results.extend(eng.results)
        ok = len(self.results)
        if ok:
            self.status("done", f"并行完成 {ok}/{n} 个时段")
            self.log(f"🎉 并行完成：{ok}/{n} 个时段")
        else:
            self.status("failed", "并行未抢到")
            self.log("😞 并行未抢到")
