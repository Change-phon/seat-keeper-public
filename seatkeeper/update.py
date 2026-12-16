# -*- coding: utf-8 -*-
"""从 GitHub 公共仓库检查并安装更新。

更新流程：
  1. 调 GitHub API 取 latest release；
  2. 下载对应 tag 的源码 ZIP，安全解压到 data/updates/<version>/；
  3. 生成一个独立的 updater 脚本，退出当前进程后由它替换代码、保留 data/、重启程序。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import requests

from . import core, startup

REPO = "Change-phon/seat-keeper-public"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/refs/tags/{{tag}}"
UA = "SeatKeeper-Updater/1.0"


def _log(log: Optional[Callable[[str], None]], msg: str) -> None:
    if log is not None:
        try:
            log(msg)
        except Exception:
            pass


def latest_release(timeout: float = 15.0) -> Dict[str, Any]:
    r = requests.get(API_LATEST, headers={"User-Agent": UA,
                                           "Accept": "application/vnd.github+json"},
                     timeout=timeout)
    if r.status_code == 404:
        raise RuntimeError("GitHub 上没有找到 Release")
    r.raise_for_status()
    data = r.json()
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        raise RuntimeError("Release 没有 tag")
    version = tag.lstrip("vV")
    return {
        "tag": tag,
        "version": version,
        "zipball_url": ZIP_URL.format(tag=tag),
        "html_url": data.get("html_url") or f"https://github.com/{REPO}/releases/tag/{tag}",
        "notes": data.get("body") or "",
    }


def version_tuple(version: str) -> tuple:
    nums = [int(x) for x in re.findall(r"\d+", str(version))]
    return tuple(nums[:4]) if nums else (0,)


def is_newer(latest: str, current: str) -> bool:
    return version_tuple(latest) > version_tuple(current)


def release_notes(release: Dict[str, Any], limit: int = 1600) -> str:
    """把 Release 正文转成弹窗/日志可显示的更新说明。"""
    text = str(release.get("notes") or "").strip()
    if not text:
        return "（该版本没有填写更新说明）"
    if len(text) > limit:
        text = text[:limit].rstrip() + "\n…"
    return text


def _safe_extract(zip_path: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            parts = Path(name).parts
            if name.startswith(("/", "\\")) or ".." in parts:
                continue
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def download_release(release: Dict[str, Any],
                     log: Optional[Callable[[str], None]] = None) -> Path:
    tag = str(release.get("tag") or "")
    version = str(release.get("version") or tag.lstrip("vV"))
    safe_version = re.sub(r"[^0-9A-Za-z._-]", "_", version) or "latest"
    base = Path(core.DATA_DIR) / "updates" / safe_version
    if base.exists():
        shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    zip_path = base / "update.zip"
    _log(log, f"正在下载新版本 v{version}…")
    url = release.get("zipball_url") or ZIP_URL.format(tag=tag)
    with requests.get(url, headers={"User-Agent": UA}, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(zip_path, "wb") as f:
            for chunk in r.iter_content(128 * 1024):
                if chunk:
                    f.write(chunk)
    _log(log, "下载完成，正在解压…")
    extract_dir = base / "extract"
    _safe_extract(zip_path, extract_dir)
    candidates = [d for d in extract_dir.iterdir()
                  if d.is_dir() and (d / "run.pyw").exists()
                  and (d / "seatkeeper").is_dir()]
    if not candidates and (extract_dir / "run.pyw").exists():
        candidates = [extract_dir]
    if not candidates:
        raise RuntimeError("更新包结构异常：找不到 run.pyw / seatkeeper")
    root = candidates[0]
    init = root / "seatkeeper" / "__init__.py"
    if init.exists():
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)', init.read_text(encoding="utf-8", errors="ignore"))
        if m and version_tuple(m.group(1)) != version_tuple(version):
            raise RuntimeError(f"更新包版本不一致：Release {version}，包内 {m.group(1)}")
    _log(log, f"新版本 v{version} 已解压，准备安装")
    return root


def generate_updater_script(stage_dir: Path, old_pid: int, minimized: bool,
                            app_dir: Optional[Path] = None,
                            pythonw: Optional[str] = None,
                            run_path: Optional[Path] = None) -> Path:
    app_dir = Path(app_dir or core.APP_DIR)
    pythonw = pythonw or startup.pythonw()
    run_path = Path(run_path or (app_dir / "run.pyw"))
    template = r'''# -*- coding: utf-8 -*-
import ctypes
import os
import shutil
import stat
import subprocess
import time

APP = __APP__
STAGE = __STAGE__
OLD_PID = __PID__
PYTHONW = __PYTHONW__
RUN = __RUN__
MINIMIZED = __MINIMIZED__
LOG = os.path.join(APP, "data", "update.log")


def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def wait_old():
    try:
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000, False, OLD_PID)
        if h:
            k.WaitForSingleObject(h, 60000)
            k.CloseHandle(h)
            return
    except Exception:
        pass
    time.sleep(2)


def backup():
    dst = os.path.join(APP, "data", "update_backup")
    if os.path.isdir(dst):
        shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(dst, exist_ok=True)
    for name in ("seatkeeper", "run.pyw", "启动.bat", "安装依赖.bat", "requirements.txt"):
        src = os.path.join(APP, name)
        if not os.path.exists(src):
            continue
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(dst, name),
                            ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(src, os.path.join(dst, name))
    log("backup saved")


def copy_stage():
    for name in os.listdir(STAGE):
        if name in ("data", ".git", "__pycache__"):
            continue
        src = os.path.join(STAGE, name)
        dst = os.path.join(APP, name)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__"))
        else:
            if os.path.exists(dst):
                try:
                    os.chmod(dst, stat.S_IWRITE)
                except Exception:
                    pass
            shutil.copy2(src, dst)
    log("stage copied")


def start_new():
    args = [PYTHONW, RUN]
    if MINIMIZED:
        args.append("--minimized")
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    subprocess.Popen(args, cwd=APP, creationflags=flags, close_fds=True)
    log("new app started")


def main():
    log("updater start")
    wait_old()
    try:
        backup()
    except Exception as e:
        log("backup failed: %s" % e)
    try:
        copy_stage()
    except Exception as e:
        log("copy failed: %s" % e)
    try:
        parent = os.path.dirname(STAGE)
        updates_root = os.path.abspath(os.path.join(APP, "data", "updates"))
        if os.path.commonpath([os.path.abspath(parent), updates_root]) == updates_root:
            shutil.rmtree(parent, ignore_errors=True)
    except Exception:
        pass
    start_new()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("updater error: %s" % e)
'''
    script = (template
              .replace("__APP__", repr(str(app_dir)))
              .replace("__STAGE__", repr(str(stage_dir)))
              .replace("__PID__", str(int(old_pid)))
              .replace("__PYTHONW__", repr(str(pythonw)))
              .replace("__RUN__", repr(str(run_path)))
              .replace("__MINIMIZED__", "True" if minimized else "False"))
    updater = app_dir / "data" / "update_apply.py"
    updater.parent.mkdir(parents=True, exist_ok=True)
    updater.write_text(script, encoding="utf-8")
    return updater


def launch_updater(stage_dir: Path, minimized: bool = False,
                   log: Optional[Callable[[str], None]] = None) -> Path:
    updater = generate_updater_script(Path(stage_dir), os.getpid(), minimized)
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    subprocess.Popen([startup.pythonw(), str(updater)],
                     cwd=str(core.APP_DIR), creationflags=flags, close_fds=True)
    _log(log, "更新脚本已启动，程序即将重启")
    return updater
