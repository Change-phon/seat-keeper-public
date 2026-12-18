# -*- coding: utf-8 -*-
"""客户端日志记录。

每次启动创建一个日志会话，保存界面日志、关键 API 返回，
用于在没抢到时上传 GitHub Issues 排查问题。
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

from . import core

_lock = threading.Lock()
_installed = False
_session_dir: Path | None = None
_debug_file: Path | None = None
_run_log_path: Path | None = None


def current_issue_log() -> Path | None:
    """当前会话用于上传 Issue 的日志文件；未安装时返回 None。"""
    return _debug_file


def current_session_dir() -> Path | None:
    return _session_dir


def _write(message: str) -> None:
    if _debug_file is None:
        return
    try:
        with _lock:
            _debug_file.parent.mkdir(parents=True, exist_ok=True)
            with open(_debug_file, "a", encoding="utf-8") as f:
                f.write(time.strftime("[%m-%d %H:%M:%S] ") + str(message) + "\n")
    except Exception:
        pass


def _row_summary(rows: Any, limit: int = 3000) -> str:
    if not isinstance(rows, list):
        return _json_summary(rows)
    out = []
    for r in rows[:limit]:
        if not isinstance(r, dict):
            continue
        item = {}
        for k in ("id", "seatNum", "roomId", "roomName", "status",
                  "startTime", "endTime", "updatetime"):
            if k in r:
                item[k] = r.get(k)
        for k in ("startTime", "endTime", "updatetime"):
            try:
                if item.get(k):
                    item[k] = time.strftime("%Y-%m-%d %H:%M:%S",
                                            time.localtime(int(item[k]) / 1000))
            except Exception:
                pass
        out.append(item)
    if len(rows) > limit:
        out.append({"_omitted": len(rows) - limit})
    return json.dumps(out, ensure_ascii=False)


def _json_summary(obj: Any, limit: int = 3000) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        text = str(obj)
    if len(text) > limit:
        text = text[:limit] + f"... ({len(text)} chars)"
    return text


def _snapshot_cfg(cfg: Dict[str, Any]) -> Dict[str, Any]:
    keep = {}
    for k, v in cfg.items():
        if k in ("phone", "password"):
            continue
        keep[k] = v
    return keep


def install() -> Path:
    global _installed, _session_dir, _debug_file, _run_log_path
    if _installed:
        return _session_dir or Path(core.DATA_DIR)
    _installed = True
    base = Path(core.DATA_DIR)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    _session_dir = base / "logs" / f"run-{stamp}-pid{os.getpid()}"
    _session_dir.mkdir(parents=True, exist_ok=True)
    try:
        (base / "logs" / "latest.txt").write_text(str(_session_dir), encoding="utf-8")
    except Exception:
        pass
    _run_log_path = base / "run.log"
    if _run_log_path.exists():
        try:
            shutil.copy2(_run_log_path, _session_dir / "previous_run.log")
        except Exception:
            pass
    _debug_file = _session_dir / "issue.log"
    _write("=== client log session start ===")
    _write(f"pid={os.getpid()} python={os.sys.executable}")

    import seatkeeper.gui as gui
    from . import grab, parallel

    # 1) 把所有 App.log（界面日志 + run.log）同步到本次日志目录
    if not getattr(gui.App.log, "__seatkeeper_debug__", False):
        original_log = gui.App.log

        def log_with_debug(self: Any, msg: str) -> None:
            original_log(self, msg)
            _write(f"[app] {msg}")

        log_with_debug.__seatkeeper_debug__ = True       # type: ignore[attr-defined]
        gui.App.log = log_with_debug                 # type: ignore[method-assign]

    # 2) App 启动时记录一份脱敏配置
    if not getattr(gui.App._start, "__seatkeeper_debug__", False):
        original_start = gui.App._start

        def start_with_debug(self: Any, auto: bool = False) -> None:
            try:
                cfg = self._collect()
                _write(f"=== App._start auto={auto} ===")
                _write("config=" + _json_summary(_snapshot_cfg(cfg), limit=6000))
                _write("client_offset=" + str(getattr(self.client, "server_offset", None)))
            except Exception as e:
                _write(f"start snapshot failed: {e}")
            return original_start(self, auto)

        start_with_debug.__seatkeeper_debug__ = True    # type: ignore[attr-defined]
        gui.App._start = start_with_debug            # type: ignore[method-assign]

    # 3) 退出时把最终 run.log 留一份到日志目录
    if not getattr(gui.App.destroy, "__seatkeeper_debug__", False):
        original_destroy = gui.App.destroy

        def destroy_with_debug(self: Any) -> None:
            _write("=== App.destroy ===")
            try:
                if _run_log_path and _run_log_path.exists() and _session_dir:
                    shutil.copy2(_run_log_path, _session_dir / "run.log")
            except Exception:
                pass
            return original_destroy(self)

        destroy_with_debug.__seatkeeper_debug__ = True   # type: ignore[attr-defined]
        gui.App.destroy = destroy_with_debug         # type: ignore[method-assign]

    # 4) 记录关键 API 的原始入参/返回，方便排查同座失败
    api_methods = ("used_seats", "my_reserves", "cancel", "signback")
    for name in api_methods:
        original = getattr(core.ChaoxingClient, name)
        if getattr(original, "__seatkeeper_debug__", False):
            continue

        def make_wrapper(method_name: str, original_method: Any):
            def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
                _write(f"API {method_name} args={_json_summary(list(args))} kwargs={_json_summary(kwargs)}")
                try:
                    result = original_method(self, *args, **kwargs)
                except Exception as e:
                    _write(f"API {method_name} error={type(e).__name__}: {e}")
                    raise
                if isinstance(result, list):
                    _write(f"API {method_name} rows={_row_summary(result)}")
                else:
                    _write(f"API {method_name} result={_json_summary(result)}")
                return result

            wrapped.__name__ = method_name
            wrapped.__seatkeeper_debug__ = True          # type: ignore[attr-defined]
            return wrapped

        setattr(core.ChaoxingClient, name, make_wrapper(name, original))

    # 5) 记录每个时段的已占用座位查询结果
    if not getattr(grab.GrabEngine._taken_seats, "__seatkeeper_debug__", False):
        original_taken = grab.GrabEngine._taken_seats

        def taken_with_debug(self: Any, cli: Any, seg: Dict[str, str],
                             force: bool = False) -> Any:
            _write(f"taken_seats target_day={getattr(self, 'target_day', '')} "
                   f"seg={seg.get('start')}-{seg.get('end')} force={force}")
            result = original_taken(self, cli, seg, force)
            _write(f"taken_seats result {seg.get('start')}-{seg.get('end')} = "
                   f"{sorted(result)}")
            return result

        taken_with_debug.__seatkeeper_debug__ = True  # type: ignore[attr-defined]
        grab.GrabEngine._taken_seats = taken_with_debug  # type: ignore[method-assign]

    # 6) 记录并行模式的座位分组
    if not getattr(parallel.ParallelEngine._run, "__seatkeeper_debug__", False):
        original_parallel_run = parallel.ParallelEngine._run

        def parallel_with_debug(self: Any) -> Any:
            try:
                _write("PARALLEL cfg seats=" + _json_summary(self.cfg.get("seats"))
                       + " same_seat_mode=" + str(self.cfg.get("same_seat_mode"))
                       + " segments=" + _json_summary(self.cfg.get("segments")))
            except Exception:
                pass
            return original_parallel_run(self)

        parallel_with_debug.__seatkeeper_debug__ = True  # type: ignore[attr-defined]
        parallel.ParallelEngine._run = parallel_with_debug  # type: ignore[method-assign]

    _write("=== client log session ready ===")
    return _session_dir
