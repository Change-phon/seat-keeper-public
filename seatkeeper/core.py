# -*- coding: utf-8 -*-
"""超星「座位预约」核心客户端：登录、房间、座位、签名、预约查询与取消。"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(APP_DIR, "data")
PROFILE_DIR = os.path.join(DATA_DIR, "profile")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

AES_KEY = b"u2oh6Vu^HWe4_AES"
BASE = "https://office.chaoxing.com"
PASSPORT = "https://passport2.chaoxing.com"

SEAT_ID = 105          # 座位应用 id
FID_ENC = "0fd2b43990df8985"
SEAT_ID_ENC = "9dffbb2440d6a600"
INDEX_URL = (f"{BASE}/front/apps/seatengine/index?seatId={SEAT_ID}"
             f"&enc=045b3d33cae94eca05b91bebc52a68c5&fidEnc={FID_ENC}")

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.42(0x18002a2b) "
      "NetType/WIFI Language/zh_CN")


# --------------------------------------------------------------------------- 加密
def aes_encrypt(text: str) -> str:
    """学习通登录密码加密：AES-128-CBC / PKCS7 / key=iv。"""
    padder = padding.PKCS7(128).padder()
    data = padder.update(text.encode("utf-8")) + padder.finalize()
    enc = Cipher(algorithms.AES(AES_KEY), modes.CBC(AES_KEY)).encryptor()
    return base64.b64encode(enc.update(data) + enc.finalize()).decode()


def submit_enc(room_id: int | str, day: str, start_time: str, end_time: str,
               seat_num: str, page_enc: str, wy_token: str = "",
               wfw_engine_enc: str = "") -> str:
    """预约接口的 enc 签名（逆向自 submitVerify.min.js）。"""
    plain = (f"[captcha=][day={day}][endTime={end_time}][roomId={room_id}]"
             f"[seatNum={seat_num}][startTime={start_time}]"
             f"[wfwEngineEnc={wfw_engine_enc}][wyToken={wy_token}][{page_enc}]")
    return hashlib.md5(plain.encode("utf-8")).hexdigest()


def norm_seat(num: str | int) -> str:
    """座位号统一成 3 位。"""
    s = str(num).strip()
    return s.zfill(3) if s.isdigit() else s


# --------------------------------------------------------------------------- 配置
DEFAULT_CONFIG: Dict[str, Any] = {
    "phone": "",
    "password": "",
    "room_id": 0,
    "room_name": "",
    "seats": ["101"],
    "segments": [
        {"start": "08:00", "end": "12:00"},
        {"start": "12:00", "end": "16:00"},
        {"start": "16:00", "end": "20:00"},
        {"start": "20:00", "end": "22:00"},
    ],
    "day_offset": 1,
    "release_time": "20:00:00",
    "lead_seconds": 90,
    "presolve": False,
    "cancel_today": False,
    "auto_update": False,
    "same_seat": False,
    "same_seat_mode": "off",
    "permanent": False,
    "background": True,
    "autostart": False,
    "prevent_sleep": True,
    "parallel": True,
    "parallel_stagger": 1.2,
    "parallel_release_stagger": 0.2,
    "parallel_headless": False,
    "theme": "light",
    "auto_slider": True,
    "slider_attempts": 3,
    "manual_fallback": False,
    "segment_seconds": 75,
    "attempt_seconds": 10,
    "retry_interval": 0.35,
    "max_rounds": 400,
}


def load_config() -> Dict[str, Any]:
    os.makedirs(DATA_DIR, exist_ok=True)
    cfg = dict(DEFAULT_CONFIG)
    file_cfg: Dict[str, Any] = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                file_cfg = json.load(f)
            cfg.update(file_cfg)
        except Exception:
            pass
    # 老配置迁移：以前默认 40 轮，全自动换座不够用
    if "segment_seconds" not in file_cfg and int(cfg.get("max_rounds") or 0) == 40:
        cfg["max_rounds"] = 400
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- 客户端
@dataclass
class Room:
    id: int
    first: str
    second: str
    third: str
    capacity: int
    open_time: str
    reserve_before_day: int
    reserve_before_time: str
    max_duration: float = 4.0

    @property
    def name(self) -> str:
        parts = [p for p in (self.first, self.second, self.third) if p and p.strip("-")]
        return "-".join(parts)


@dataclass
class Reserve:
    id: int
    room_id: int
    seat_num: str
    start: int
    end: int
    status: int


class ChaoxingClient:
    def __init__(self, phone: str = "", password: str = "") -> None:
        self.phone = phone
        self.password = password
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": UA,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "X-Requested-With": "XMLHttpRequest",
        })
        self.server_offset = 0.0     # 服务器时间 - 本地时间（秒）
        self.nickname = ""

    # ---------------------------------------------------------------- 登录
    def login(self) -> Dict[str, Any]:
        r = self.s.post(f"{PASSPORT}/fanyalogin", timeout=20, data={
            "fid": "-1",
            "uname": aes_encrypt(self.phone),
            "password": aes_encrypt(self.password),
            "refer": ("https%3A%2F%2Foffice.chaoxing.com%2Ffront%2Fapps%2Fseatengine"
                      "%2Findex%3FseatId%3D105"),
            "t": "true",
            "forbidotherlogin": "0",
            "validate": "",
            "doubleFactorLogin": "0",
            "independentId": "0",
        })
        try:
            j = r.json()
        except Exception:
            return {"ok": False, "msg": f"登录接口异常 HTTP {r.status_code}"}
        if not j.get("status"):
            return {"ok": False, "msg": j.get("msg2") or j.get("msg") or "账号或密码错误"}
        self.s.get(INDEX_URL, timeout=20)
        return {"ok": True, "msg": "登录成功", "url": j.get("url")}

    def is_logged_in(self) -> bool:
        try:
            r = self.s.get(INDEX_URL, timeout=20, allow_redirects=False)
            if r.status_code in (301, 302, 303, 307, 308):
                loc = r.headers.get("Location", "")
                return "passport" not in loc
            return "passport2" not in r.url
        except Exception:
            return False

    # ---------------------------------------------------------------- 数据
    def room_info(self, room_id: int) -> Dict[str, Any]:
        t0 = time.time()
        r = self.s.get(f"{BASE}/data/apps/seatengine/room/info",
                       params={"id": room_id, "toDay": "", "queryReserve": "true"}, timeout=20)
        t1 = time.time()
        j = r.json()
        data = j.get("data") or {}
        now = data.get("serverNow")
        if isinstance(now, (int, float)):
            # serverNow 是服务器响应时刻，用往返中点校正，抵消网络延迟
            self.server_offset = now / 1000.0 - (t0 + t1) / 2.0
        return data

    def rooms(self, day: str) -> List[Room]:
        out: List[Room] = []
        page = 1
        while page < 10:
            r = self.s.get(f"{BASE}/data/apps/seatengine/room/list",
                           params={"seatId": SEAT_ID, "cpage": page, "pageSize": 100,
                                   "day": day}, timeout=20)
            data = r.json().get("data") or {}
            for it in data.get("seatRoomList") or []:
                st = it.get("seatEngineSpecialTime") or {}
                out.append(Room(
                    id=it["id"],
                    first=it.get("firstLevelName") or "",
                    second=it.get("secondLevelName") or "",
                    third=it.get("thirdLevelName") or "",
                    capacity=it.get("capacity") or 0,
                    open_time=f'{st.get("monStartTime", "")}-{st.get("monEndTime", "")}',
                    reserve_before_day=it.get("reserveBeforeDay") or 0,
                    reserve_before_time=it.get("reserveBeforeTime") or "",
                    max_duration=float(it.get("reserveDuration") or 4.0),
                ))
            if len(out) >= (data.get("totalRow") or 0) or not data.get("seatRoomList"):
                break
            page += 1
        return out

    def my_reserves(self) -> List[Dict[str, Any]]:
        r = self.s.post(f"{BASE}/data/apps/seatengine/index",
                        data={"r": 0.5, "seatId": SEAT_ID, "seatIdEnc": SEAT_ID_ENC}, timeout=20)
        data = (r.json() or {}).get("data") or {}
        out = list(data.get("curReserves") or []) + list(data.get("nearReserves") or [])
        return out

    def used_seats(self, room_id: int, day: str, start: str, end: str,
                   timeout: float = 20) -> List[Dict[str, Any]]:
        r = self.s.post(f"{BASE}/data/apps/seatengine/getusedseatnums", timeout=timeout, data={
            "seatId": SEAT_ID, "roomId": room_id, "startTime": start,
            "endTime": end, "day": day})
        return ((r.json() or {}).get("data") or {}).get("seatReserves") or []

    def cancel(self, reserve_id: int) -> Dict[str, Any]:
        r = self.s.post(f"{BASE}/data/apps/seatengine/cancel",
                        data={"id": reserve_id}, timeout=20)
        return r.json()

    def signback(self, reserve_id: int) -> Dict[str, Any]:
        """签退/退座：已签到、暂离或被监督的预约要先签退，座位才会释放。"""
        r = self.s.post(f"{BASE}/data/apps/seatengine/signback",
                        data={"id": reserve_id}, timeout=20)
        return r.json()

    # ---------------------------------------------------------------- 工具
    def now(self) -> float:
        """服务器时间戳（秒）。"""
        return time.time() + self.server_offset

    def page_submit_enc(self, room_id: int, day: str) -> Optional[str]:
        """取选座页里的 submit_enc（页内一次性安全码）。"""
        import re
        r = self.s.get(f"{BASE}/front/third/apps/seatengine/select", timeout=20, params={
            "id": room_id, "day": day, "seatId": SEAT_ID, "fidEnc": FID_ENC, "backLevel": 2})
        m = re.search(r'id="submit_enc"\s+value="([^"]*)"', r.text)
        return m.group(1) if m else None


def fmt_ts(ms: int | float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(ms / 1000))
