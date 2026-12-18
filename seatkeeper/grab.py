# -*- coding: utf-8 -*-
"""抢座引擎：真实浏览器定时提交 + 人工滑块验证。

流程：
  1. 打开持久化浏览器（登录一次后长期有效）；
  2. 提前打开「今天」的选座页（目标日未开放时也能打开）；
  3. 放号前 2 秒把 Vue 数据改成目标日期/座位/时段，并刷新页面安全码 submit_enc；
  4. 放号时刻调用页面自身的 submit()，弹出滑块后由用户拖动；
  5. 监听提交响应，成功则继续下一时段，失败则换下一个候选座位。
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from playwright.sync_api import BrowserContext, Page, sync_playwright

from . import captcha, core

LogFn = Callable[[str], None]
StatusFn = Callable[[str, str], None]   # (state, detail)


# --------------------------------------------------------------------------- 工具
def server_now(offset: float) -> float:
    return time.time() + offset


def compute_target(now: float, release: str, day_offset: int = 1,
                   allow_past: bool = False) -> tuple[float, str]:
    """返回 (放号时间戳, 目标日期 YYYY-MM-DD)。"""
    h, m, s = (int(x) for x in release.split(":"))
    lt = time.localtime(now)
    rel = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, s, 0, 0, -1))
    if (not allow_past) and now > rel + 60:          # 今天的放号点已过
        rel += 86400
    target = time.strftime("%Y-%m-%d", time.localtime(rel + 86400 * day_offset))
    return rel, target


def sleep_until(ts: float, offset: float = 0.0) -> None:
    """按服务器时间睡到 ts（最后 0.3 秒忙等，保证准点）。"""
    while True:
        left = ts - (time.time() + offset)
        if left <= 0:
            return
        if left > 0.3:
            time.sleep(min(left - 0.2, 1.0))
        else:
            time.sleep(0.002)


# --------------------------------------------------------------------------- 引擎
class GrabEngine:
    def __init__(self, cfg: Dict[str, Any], log: LogFn, status: StatusFn,
                 client: Optional[core.ChaoxingClient] = None,
                 client_ready: bool = False) -> None:
        self.cfg = cfg
        self.log = log
        self.status = status
        self.client = client
        self.client_ready = bool(client_ready)
        self.cli: Optional[core.ChaoxingClient] = None
        self.stop_flag = False
        self.offset = 0.0
        self.target_ts = 0.0
        self.target_day = ""
        self._pw = None
        self._browser = None
        self.ctx: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self.results: List[Dict[str, Any]] = []
        self.existing_reserves: Dict[tuple, Dict[str, Any]] = {}
        self.held = None
        self.hold_submit = False
        self.presolved = False
        self.first_click_done = False
        self.need_reclick = False
        self.auto_slider = bool(cfg.get("auto_slider", True))
        self.slider_attempts = int(cfg.get("slider_attempts", 3))
        self.manual_fallback = bool(cfg.get("manual_fallback", False))
        self.auto_only = self.auto_slider and not self.manual_fallback
        self.attempt_seconds = float(cfg.get("attempt_seconds", 10))
        self.last_auto_failed = False
        self._taken_cache: tuple[float, Any, set[str]] = (0.0, None, set())

    # ------------------------------------------------------------------ 基础
    def stop(self) -> None:
        self.stop_flag = True

    def _state(self, state: str, detail: str = "") -> None:
        try:
            self.status(state, detail)
        except Exception:
            pass

    def _close(self) -> None:
        try:
            if self._browser:
                self._browser.close()
        except Exception:
            pass
        try:
            if self.ctx:
                self.ctx.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self.ctx = None
        self.page = None
        self._browser = None
        self._pw = None

    # ------------------------------------------------------------------ 启动
    def _launch(self) -> None:
        os.makedirs(core.PROFILE_DIR, exist_ok=True)
        self._pw = sync_playwright().start()
        last_err = None
        idx = int(self.cfg.get("parallel_index", 0) or 0)
        window_args = ["--window-size=460,900",
                       f"--window-position={30 + idx * 470},{40 + idx * 50}",
                       "--disable-blink-features=AutomationControlled"]
        for channel in ("msedge", "chrome"):
            try:
                if self.cfg.get("ephemeral"):
                    self._browser = self._pw.chromium.launch(
                        channel=channel,
                        headless=bool(self.cfg.get("headless", False)),
                        args=window_args,
                    )
                    self.ctx = self._browser.new_context(user_agent=core.UA, no_viewport=True)
                else:
                    self.ctx = self._pw.chromium.launch_persistent_context(
                        core.PROFILE_DIR,
                        channel=channel,
                        headless=False,
                        no_viewport=True,
                        user_agent=core.UA,
                        args=window_args,
                    )
                self.log(f"浏览器已启动（{channel}）")
                break
            except Exception as e:      # noqa: BLE001
                last_err = e
                self.log(f"{channel} 启动失败：{e}")
        if not self.ctx:
            raise RuntimeError(f"无法启动浏览器：{last_err}")
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.set_default_timeout(30000)
        # 注入响应拦截
        self.page.add_init_script("""
            (() => {
              if (window.__skHooked) return;
              window.__skHooked = true;
              const open = XMLHttpRequest.prototype.open;
              const send = XMLHttpRequest.prototype.send;
              XMLHttpRequest.prototype.open = function (m, u) {
                this.__skUrl = u; return open.apply(this, arguments);
              };
              XMLHttpRequest.prototype.send = function (body) {
                if (String(this.__skUrl || '').indexOf('seatengine/submit') >= 0) {
                  this.addEventListener('load', () => {
                    window.__skSubmit = {url: this.__skUrl, status: this.status,
                                         text: this.responseText, at: Date.now()};
                  });
                }
                return send.apply(this, arguments);
              };
            })();
        """)

    @staticmethod
    def _cookies_from(cli: core.ChaoxingClient) -> List[Dict[str, Any]]:
        cookies = []
        for c in cli.s.cookies:
            dom = c.domain if c.domain.startswith(".") else "." + c.domain
            cookies.append({"name": c.name, "value": c.value, "domain": dom,
                            "path": c.path or "/", "secure": True, "httpOnly": False,
                            "sameSite": "Lax"})
        return cookies

    def _ensure_login(self, cli: core.ChaoxingClient) -> None:
        assert self.page
        self.page.goto(core.INDEX_URL, wait_until="domcontentloaded", timeout=45000)
        if "passport" not in self.page.url:
            self.log("已登录（浏览器会话有效）")
            return
        self.log("浏览器会话失效，重新登录…")
        res = cli.login()
        if not res["ok"]:
            raise RuntimeError(f"自动登录失败：{res['msg']}")
        self.ctx.add_cookies(self._cookies_from(cli))  # type: ignore[union-attr]
        self.page.goto(core.INDEX_URL, wait_until="domcontentloaded", timeout=45000)
        if "passport" in self.page.url:
            raise RuntimeError("自动登录后仍被跳转到登录页")
        self.log("自动登录成功")

    def _open_select(self, room_id: int, day: str) -> bool:
        assert self.page
        url = (f"{core.BASE}/front/third/apps/seatengine/select?id={room_id}&day={day}"
               f"&seatId={core.SEAT_ID}&fidEnc={core.FID_ENC}&backLevel=2")
        self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if "passport" in self.page.url:
            return False
        for _ in range(60):
            try:
                if "passport" in self.page.url:
                    return False
                ok = self.page.evaluate(
                    "() => !!Array.from(document.querySelectorAll('*')).find(e => e.__vue__)")
            except Exception:
                ok = False
            if ok:
                return True
            time.sleep(0.15)
        return False

    # ------------------------------------------------------------------ 页面操作
    def _prepare(self, seat: str, seg: Dict[str, str]) -> None:
        """把页面 Vue 数据改为目标日期/座位/时段，并刷新 submit_enc。"""
        assert self.page
        js = """
        async ({day, seat, start, end, roomId, seatId, fidEnc, today}) => {
          const vm = Array.from(document.querySelectorAll('*')).find(e => e.__vue__).__vue__;
          window.__vm = vm;
          // 刷新页面安全码（目标日未开放时用今天的页面取，安全码与日期无关）
          try {
            const html = await fetch(`/front/third/apps/seatengine/select?id=${roomId}` +
              `&day=${today}&seatId=${seatId}&fidEnc=${fidEnc}&backLevel=2`,
              {credentials: 'include'}).then(r => r.text());
            const m = html.match(/id="submit_enc"\\s+value="([^"]*)"/);
            if (m) document.getElementById('submit_enc').value = m[1];
          } catch (e) {}
          vm.chosedDay = day;
          vm.chosedSeatNum = seat;
          vm.chosedTimeInfo = {startTime: start, endTime: end, duration: 4};
          vm.submitStatus = true;
          vm.submitsuccess = false;
          vm.captcha = '';          // 清掉上一段的旧令牌，强制弹新滑块
          window.__skSubmit = null;
          return {ok: true, enc: document.getElementById('submit_enc').value,
                  seat: vm.chosedSeatNum, day: vm.chosedDay};
        }
        """
        return self.page.evaluate(js, {
            "day": self.target_day, "seat": seat, "start": seg["start"],
            "end": seg["end"], "roomId": self.cfg["room_id"],
            "seatId": core.SEAT_ID, "fidEnc": core.FID_ENC,
            "today": time.strftime("%Y-%m-%d", time.localtime(server_now(self.offset)))})

    def _click_submit(self) -> None:
        assert self.page
        self.page.evaluate("""() => {
            const vm = window.__vm ||
              Array.from(document.querySelectorAll('*')).find(e => e.__vue__).__vue__;
            window.__vm = vm;
            vm.submitStatus = true;
            vm.submit();
        }""")

    # ------------------------------------------------------------------ 预验证
    def _route_handler(self, route) -> None:
        """扣住第一个提交请求，等放号时刻再放行。"""
        try:
            if self.hold_submit and "seatengine/submit" in route.request.url:
                body = route.request.post_data or ""
                if "captcha=&" in body or body.endswith("captcha="):
                    # 页面偶发跳过滑块直接空提交，拦下来重试
                    self.log("⚠️ 拦截到空验证码提交，重新唤起滑块")
                    self.need_reclick = True
                    route.abort()
                    return
                if self.held is None:
                    self.held = route
                    self.log("✋ 已捕获提交请求，等待准点放行")
                    return
        except Exception:
            pass
        route.continue_()

    def _pump(self, seconds: float) -> None:
        """等待并处理浏览器事件（sync API 必须靠 API 调用泵事件）。"""
        assert self.page
        end = time.time() + seconds
        while time.time() < end:
            try:
                self.page.wait_for_timeout(60)
            except Exception:
                time.sleep(0.06)

    def _install_hold(self) -> None:
        assert self.page
        self.page.route("**/data/apps/seatengine/submit*", self._route_handler)

    @staticmethod
    def _is_captcha_error(resp: Optional[Dict[str, Any]]) -> bool:
        text = (resp or {}).get("text") or ""
        return ("验证码" in text or "captcha" in text.lower()) and "成功" not in text

    def _click_and_wait(self, timeout: float = 2.0) -> str:
        """点提交并确认滑块真的弹出来了（SDK 未就绪会空提交，要重新点）。"""
        for _ in range(3):
            self._click_submit()
            t0 = time.time()
            while time.time() - t0 < timeout:
                snap = self._snapshot()
                if snap.get("captcha"):
                    return "captcha"
                if self.held is not None:
                    return "held"
                if snap.get("resp"):
                    if self._is_captcha_error(snap.get("resp")):
                        self.log("⚠️ 空验证码提交，重新唤起滑块")
                        try:
                            self.page.evaluate("() => { window.__skSubmit = null; }")
                        except Exception:
                            pass
                        break
                    return "resp"
                time.sleep(0.06)
        return "none"

    def _ensure_ready(self, force: bool = False) -> None:
        """确保页面仍是可操作的选座页（提交成功后页面可能跳走）。"""
        assert self.page
        if not force:
            try:
                ok = self.page.evaluate(
                    "() => !!(window.__vm || Array.from(document.querySelectorAll('*')).find(e => e.__vue__))")
            except Exception:
                ok = False
            if ok:
                return
        self.log("页面已跳转，重新打开选座页…" if not force else "重新加载选座页…")
        if not self._open_select(int(self.cfg["room_id"]), self.target_day):
            self.log("重新打开选座页失败")

    def _snapshot(self) -> Dict[str, Any]:
        assert self.page
        try:
            return self.page.evaluate("""() => {
                const vm = window.__vm;
                const box = document.querySelector('#cxCaptcha .u-captcha');
                const visible = !!box && getComputedStyle(box).display !== 'none'
                                && box.getBoundingClientRect().height > 10;
                return {
                    captcha: visible,
                    success: !!(vm && vm.submitsuccess),
                    loading: !!(vm && vm.loadingShow),
                    resp: window.__skSubmit || null,
                    token: (vm && vm.captcha) || '',
                    url: location.href,
                };
            }""")
        except Exception:
            return {}

    def _auto_solve(self) -> bool:
        """自动识别并拖动滑块；全自动模式下失败会交给主循环换图/换座。"""
        if not self.auto_slider or not self.page:
            return False
        self._state("captcha", "自动识别滑块…")
        if captcha.auto_slide(self.page, self.log, attempts=self.slider_attempts,
                              fast=self.auto_only):
            self._state("solved", "等待提交结果")
            self.log("✅ 自动滑块通过，等待提交…")
            return True
        if self.auto_only:
            self._state("captcha", "自动识别失败，换图继续…")
            self.log("⚠️ 自动过滑块失败：换一张继续")
        else:
            self._state("captcha", "自动识别失败，请手动拖动滑块")
            self.log("⚠️ 自动过滑块失败：请在浏览器窗口里手动拖一下")
        return False

    def _dismiss_captcha(self) -> None:
        """关掉滑块弹窗，让下一次 submit 重新弹一张。"""
        assert self.page
        try:
            self.page.evaluate("""() => {
                const c = document.querySelector('.cx_modal_close');
                if (c) c.click();
            }""")
        except Exception:
            pass
        try:
            self.page.keyboard.press("Escape")
        except Exception:
            pass
        self._pump(0.15)

    def _taken_seats(self, cli: core.ChaoxingClient, seg: Dict[str, str],
                     force: bool = False) -> set[str]:
        """查该时段已被别人预约的座位（2 秒缓存），用于跳过明显没戏的候选。"""
        key = (self.target_day, seg["start"], seg["end"])
        ts, cache_key, cache = self._taken_cache
        now = time.time()
        if not force and cache_key == key and now - ts < 2.0:
            return cache
        try:
            rows = cli.used_seats(int(self.cfg["room_id"]), self.target_day,
                                  seg["start"], seg["end"], timeout=4)
        except Exception:
            return cache if cache_key == key else set()
        try:
            base = time.mktime(time.strptime(self.target_day, "%Y-%m-%d"))
            sh, sm = (int(x) for x in seg["start"].split(":"))
            eh, em = (int(x) for x in seg["end"].split(":"))
            s_ms = int((base + sh * 3600 + sm * 60) * 1000)
            e_ms = int((base + eh * 3600 + em * 60) * 1000)
            out = set()
            for r in rows:
                st = int(r.get("startTime") or 0)
                et = int(r.get("endTime") or 0)
                if st < e_ms and et > s_ms:
                    num = core.norm_seat(r.get("seatNum") or "")
                    if num:
                        out.add(num)
        except Exception:
            out = set()
        self._taken_cache = (now, key, out)
        return out

    def _segment_bounds(self, seg: Dict[str, str]) -> tuple[int, int]:
        base = time.mktime(time.strptime(self.target_day, "%Y-%m-%d"))
        sh, sm = (int(x) for x in seg["start"].split(":"))
        eh, em = (int(x) for x in seg["end"].split(":"))
        return (int((base + sh * 3600 + sm * 60) * 1000),
                int((base + eh * 3600 + em * 60) * 1000))

    def _reservation_map(self, cli: core.ChaoxingClient) -> Dict[tuple, Dict[str, Any]]:
        """返回该目标日已有预约：{(start,end): 预约记录}。"""
        try:
            rows = cli.my_reserves()
        except Exception:
            return {}
        out: Dict[tuple, Dict[str, Any]] = {}
        for r in rows:
            try:
                st = int(r.get("startTime") or 0)
                et = int(r.get("endTime") or 0)
                if not st or not et:
                    continue
                if r.get("status") not in (0, 1, 3):
                    continue
                day = time.strftime("%Y-%m-%d", time.localtime(st / 1000))
                if day != self.target_day:
                    continue
                for seg in self.cfg.get("segments", []):
                    s_ms, e_ms = self._segment_bounds(seg)
                    if st < e_ms and et > s_ms:
                        out[(seg["start"], seg["end"])] = r
            except Exception:
                continue
        return out

    def _presolve_slide(self) -> None:
        """预验证：自动模式最多换两张图；手动模式失败就把弹窗留给用户。"""
        if not self.auto_only:
            if self._auto_solve():
                return
            self._state("presolve", "自动识别失败，请手动拖一下滑块")
            return
        for cycle in range(2):
            if self.held is not None or self.stop_flag:
                return
            if cycle:
                self._pump(0.3)
                if self._click_and_wait() != "captcha":
                    return
            if self._auto_solve():
                return
            self._dismiss_captcha()
        self.log("⚠️ 预验证自动滑块未通过，放号后继续自动尝试")

    def _wait_captcha_done(self, timeout: float = 180.0) -> Optional[Dict[str, Any]]:
        """等待滑块完成并产生提交响应。

        全自动模式下，自动识别失败不再干等人工：关掉弹窗、立刻返回，让主循环换一张
        图或换下一个座位继续。只有勾选了 manual_fallback 才会一直等人工拖。
        """
        t0 = time.time()
        announced = False
        auto_tried = False
        idle_since: Optional[float] = None
        limit = min(timeout, 20.0) if self.auto_only else timeout
        while time.time() - t0 < limit and not self.stop_flag:
            snap = self._snapshot()
            if snap.get("captcha"):
                idle_since = None
                if not announced:
                    announced = True
                    self._state("captcha", "正在自动识别滑块…")
                    self.log("⏳ 检测到滑块验证…")
                    try:
                        self.page.bring_to_front()   # type: ignore[union-attr]
                    except Exception:
                        pass
                if self.auto_slider and not auto_tried:
                    auto_tried = True
                    if not self._auto_solve() and self.auto_only:
                        self.last_auto_failed = True
                        self._dismiss_captcha()
                        return None
            else:
                if snap.get("resp"):
                    return snap
                if idle_since is None:
                    idle_since = time.time()
                if self.auto_only and time.time() - idle_since > 5.0:
                    return None
            if snap.get("resp"):
                return snap
            time.sleep(0.08)
        return None

    # ------------------------------------------------------------------ 主流程
    def run(self) -> None:
        try:
            self._run()
        except Exception as e:                  # noqa: BLE001
            self.log(f"❌ 出错：{e}")
            self._state("error", str(e))
        finally:
            self._close()

    def _run(self) -> None:
        cfg = self.cfg
        ready = bool(self.client is not None and self.client_ready)
        if self.client is not None:
            # 克隆 cookie，避免和 GUI 线程共用同一个 requests.Session
            cli = core.ChaoxingClient(self.client.phone, self.client.password)
            cli.s.cookies.update(self.client.s.cookies)
            cli.server_offset = self.client.server_offset
            if ready:
                self.log("复用已登录会话，跳过账号登录")
        else:
            cli = core.ChaoxingClient(cfg["phone"], cfg["password"])

        if ready:
            try:
                cli.room_info(int(cfg["room_id"]))   # 顺便刷新服务器时间/验证会话
                self.log("复用已登录会话，跳过账号登录")
            except Exception as e:                  # noqa: BLE001
                self.log(f"复用会话失败（{e}），重新登录…")
                ready = False

        if not ready:
            self.log("正在登录…")
            login = cli.login()
            if not login["ok"]:
                raise RuntimeError(f"登录失败：{login['msg']}")
            cli.room_info(int(cfg["room_id"]))
        self.offset = cli.server_offset
        self.cli = cli
        self.log(f"服务器时间已同步（偏差 {self.offset:+.2f}s）")

        self._state("waiting", "计算放号时间")
        self.target_ts, self.target_day = compute_target(
            server_now(self.offset), cfg.get("release_time", "20:00:00"),
            int(cfg.get("day_offset", 1)),
            allow_past=bool(cfg.get("allow_past")))
        self.log(f"🎯 目标：{self.target_day}  {cfg['room_name']}  "
                 f"座位 {','.join(cfg['seats'])}")
        self.log(f"⏰ 放号时刻：{time.strftime('%Y-%m-%d %H:%M:%S',
                                             time.localtime(self.target_ts))}")

        # 先查已有预约：已经约到的时段直接跳过，别再去浪费滑块
        segments = cfg["segments"]
        self.existing_reserves = self._reservation_map(cli)
        if self.existing_reserves:
            for seg in segments:
                row = self.existing_reserves.get((seg["start"], seg["end"]))
                if not row:
                    continue
                seat_now = core.norm_seat(row.get("seatNum") or "")
                self.log(f"🎫 {seg['start']}-{seg['end']} 已有预约：{seat_now} 号，跳过")
                self.results.append({"seat": seat_now, "segment": seg,
                                     "data": row, "existing": True})
            if len(self.results) >= len(segments):
                self._state("done", "所有时段都已有预约")
                self.log("🎉 所有时段都已有预约，无需再抢")
                return
        pending_segments = [s for s in segments
                            if (s["start"], s["end"]) not in self.existing_reserves]

        self._launch()
        # 直接把已登录的 cookie 塞进浏览器，省掉一次「先开首页再判断」的跳转和二次登录
        self.ctx.add_cookies(self._cookies_from(cli))  # type: ignore[union-attr]

        today = time.strftime("%Y-%m-%d", time.localtime(server_now(self.offset)))
        self.log("打开选座页…")
        if not self._open_select(int(cfg["room_id"]), today):
            self.log("浏览器会话未生效，重新登录…")
            self._ensure_login(cli)
            if not self._open_select(int(cfg["room_id"]), today):
                raise RuntimeError("选座页加载失败（未找到页面数据）")
        self.log("选座页就绪")

        lead = float(cfg.get("lead_seconds", 90))
        wait_to = self.target_ts - lead
        if server_now(self.offset) < wait_to:
            self._state("waiting", f"预约 {self.target_day}")
            self.log(f"等待至放号前 {int(lead)} 秒…")
            sleep_until(wait_to, self.offset)

        # 提前准备（刷新安全码 + 设置座位/时段）
        first_seat = core.norm_seat(cfg["seats"][0])
        seg0 = pending_segments[0]
        # 不再扣住提交请求：放号时刻直接点提交、过滑块、提交。
        # 旧配置里的 presolve 一律忽略，避免扣 80 秒后 302/页面停留过久。
        presolve = False
        self.first_click_done = False

        if presolve:
            self.log("🛡 预验证模式：提前滑一次，放号时刻自动放行")
            self._install_hold()
            self.hold_submit = True
            pdelay = min(float(cfg.get("presolve_delay", 0) or 0), 60.0)
            if pdelay:
                self.log(f"并行错峰：本页延迟 {pdelay:.1f}s 再滑")
            sleep_until(self.target_ts - 80 + pdelay, self.offset)
            prep = self._prepare(first_seat, seg0)
            kind = self._click_and_wait()
            self.first_click_done = True
            if kind == "none":
                self.log("⚠️ 点击后没弹出滑块，请稍等或点一次「停止」重来")
            presolve_tried = False
            if self.auto_slider:
                if kind == "captcha":
                    presolve_tried = True
                    self._presolve_slide()
                else:
                    self._state("presolve", "等待滑块出现…")
            else:
                self._state("presolve", "请先拖一次滑块（放号时会自动提交）")
            deadline = self.target_ts - 3.0
            while server_now(self.offset) < deadline and not self.stop_flag:
                if self.need_reclick:
                    self.need_reclick = False
                    self._click_and_wait()
                if self.held is not None:
                    break
                if self.auto_slider and not presolve_tried:
                    if self._snapshot().get("captcha"):
                        presolve_tried = True
                        self._presolve_slide()
                self._pump(0.1)
            if self.held is not None:
                self.presolved = True
                self._state("ready", "预验证完成，等待放号自动提交")
                self.log("✅ 预验证完成，放号瞬间自动放行")
            else:
                self.log("预验证未完成，放号后拖滑块仍可正常提交")
        else:
            pdelay = min(float(cfg.get("presolve_delay", 0) or 0), 10.0)
            sleep_until(self.target_ts - 2.0 + pdelay, self.offset)
            prep = self._prepare(first_seat, seg0)
            self.log(f"已就绪：{prep.get('seat')} 号 / {seg0['start']}-{seg0['end']}"
                     f"（安全码 {str(prep.get('enc'))[:8]}…）")

        # 放号瞬间（+0.25s 抵消服务器开闸与时钟误差）
        sleep_until(self.target_ts, self.offset)
        self._state("running", "放号，正在提交")
        self.log("🚀 开始提交")
        sleep_until(self.target_ts + 0.25 + float(cfg.get("release_delay", 0) or 0),
                    self.offset)

        if self.hold_submit:
            if self.held is None:
                t0 = time.time()
                while self.held is None and time.time() - t0 < 2.5 and not self.stop_flag:
                    self._pump(0.05)
            if self.held is not None:
                try:
                    self.held.continue_()
                    self.log("➡️ 已放行提交请求")
                except Exception as e:          # noqa: BLE001
                    self.log(f"放行失败：{e}")
                self.held = None
                self.first_click_done = True
            else:
                self.log("⚠️ 预验证未捕获请求，直接进入普通提交")
                self._dismiss_captcha()
                self.first_click_done = False
            self.hold_submit = False

        seats = [core.norm_seat(x) for x in cfg["seats"]]
        segments = cfg["segments"]
        dry_run = bool(cfg.get("dry_run"))
        per_seg_limit = max(len(seats) * 2 + 6, 24)
        max_rounds = int(cfg.get("max_rounds", 200))
        max_rounds = min(max_rounds, 800)
        rounds = 0
        first_attempt = True

        for seg in pending_segments:
            done = False
            seat_idx = 0
            attempts = 0
            auto_fail_streak = 0
            refresh_taken = False
            seg_seconds = float(cfg.get("segment_seconds", 75))
            seg_deadline = time.time() + seg_seconds
            # 第一发不查座位表，避免放号瞬间多一次网络请求拖慢提交
            taken = set() if first_attempt else self._taken_seats(cli, seg)
            candidates = [s for s in seats if s not in taken] or seats[:]
            skipped = len(seats) - len(candidates)
            if skipped > 0:
                self.log(f"　该时段已有 {skipped} 个候选被预约，自动跳过")

            while (not done and not self.stop_flag and rounds < max_rounds
                   and attempts < per_seg_limit and time.time() < seg_deadline):
                # 滑块失败/座位冲突后强制刷新座位表：这几秒里可能已经被别人约走
                if refresh_taken and not first_attempt:
                    taken |= self._taken_seats(cli, seg, force=True)
                    refresh_taken = False
                # 跳过查询结果里已经被别人约掉的座位
                while seat_idx < len(candidates) and candidates[seat_idx] in taken:
                    self.log(f"　{candidates[seat_idx]} 号已被别人约走，跳过")
                    seat_idx += 1
                if seat_idx >= len(candidates):
                    self.log("候选座位已轮完，重新查询/加载…")
                    self._ensure_ready(force=True)
                    taken = self._taken_seats(cli, seg)
                    candidates = [s for s in seats if s not in taken] or seats[:]
                    seat_idx = 0
                    if all(s in taken for s in seats):
                        self.log("　所有候选都已被预约，本时段跳过")
                        break

                seat = candidates[min(seat_idx, len(candidates) - 1)]
                rounds += 1
                attempts += 1
                t_attempt = time.time()

                if not first_attempt:
                    self._ensure_ready()
                    self._prepare(seat, seg)
                    self._click_and_wait()
                elif not self.first_click_done:
                    self._click_and_wait()    # 第一发：已提前就绪，准点直接提交
                first_attempt = False
                self.first_click_done = True
                remain = max(3.0, self.attempt_seconds - (time.time() - t_attempt))
                snap = self._wait_captcha_done(timeout=remain)
                elapsed = time.time() - t_attempt
                if not snap:
                    # 有时提交成功但响应丢了（页面跳转/302），先查一次预约再决定重试
                    if not self.last_auto_failed and elapsed >= 4.0:
                        row = self._reservation_map(cli).get((seg["start"], seg["end"]))
                        if row:
                            seat_now = core.norm_seat(row.get("seatNum") or seat)
                            self.log(f"　✅ 未收到响应，但预约已生效（{seat_now} 号），继续下一段")
                            self.results.append({"seat": seat_now, "segment": seg,
                                                 "data": row, "existing": True})
                            seat = seat_now
                            done = True
                            break
                    if self.last_auto_failed:
                        self.last_auto_failed = False
                        auto_fail_streak += 1
                        refresh_taken = True
                        self.log(f"⌛ 自动滑块失败（连续 {auto_fail_streak} 次），立即换图重试")
                        if auto_fail_streak >= 2:
                            auto_fail_streak = 0
                            seat_idx += 1
                            if seat_idx >= len(candidates):
                                self.log("连续失败，重新加载选座页…")
                                self._ensure_ready(force=True)
                                seat_idx = 0
                            else:
                                self.log(f"↪ 改抢 {candidates[seat_idx]} 号")
                    elif elapsed >= self.attempt_seconds - 0.4:
                        self.log(f"⏱ 本次尝试 {elapsed:.1f}s 超过 {self.attempt_seconds:.0f}s，"
                                 f"立即换下一个")
                        self._dismiss_captcha()
                        auto_fail_streak = 0
                        refresh_taken = True
                        seat_idx += 1
                        if seat_idx >= len(candidates):
                            self.log("候选座位已轮完，重新加载选座页…")
                            self._ensure_ready(force=True)
                            seat_idx = 0
                        else:
                            self.log(f"↪ 改抢 {candidates[seat_idx]} 号")
                    else:
                        self.log(f"⌛ 未检测到滑块/响应（{elapsed:.1f}s），重试")
                    continue

                resp = self._parse_resp(snap.get("resp") or {})
                msg = resp.get("msg") or ""
                ok = bool(resp.get("success"))
                self.log(f"　{seat} 号 {seg['start']}-{seg['end']} → "
                         f"{'✅ 成功' if ok else '❌ ' + (msg or '未知错误')}")
                if dry_run:
                    self.log("（测试模式，收到响应后停止）")
                    return
                if ok:
                    self.results.append({"seat": seat, "segment": seg,
                                         "data": resp.get("data")})
                    done = True
                    break
                if "已有预约" in msg or ("时间段" in msg and "预约" in msg and "座位" not in msg):
                    row = self._reservation_map(cli).get((seg["start"], seg["end"]))
                    seat_now = core.norm_seat(row.get("seatNum") or seat) if row else seat
                    self.log(f"　✅ 该时段已有预约（{seat_now} 号），停止重试")
                    self.results.append({"seat": seat_now, "segment": seg,
                                         "data": row or {}, "existing": True})
                    seat = seat_now
                    done = True
                    break
                # 失败处理
                if "已过" in msg or "截止" in msg:
                    self.log(f"　（{msg}，该时段不可约）")
                    break
                if "页面停留过久" in msg or "302" in msg or "303" in msg:
                    row = self._reservation_map(cli).get((seg["start"], seg["end"]))
                    if row:
                        seat_now = core.norm_seat(row.get("seatNum") or seat)
                        self.log(f"　✅ 页面超时，但预约已生效（{seat_now} 号）")
                        self.results.append({"seat": seat_now, "segment": seg,
                                             "data": row, "existing": True})
                        seat = seat_now
                        done = True
                        break
                    self.log("　页面安全验证超时，重新加载选座页…")
                    self._ensure_ready(force=True)
                    refresh_taken = True
                    auto_fail_streak = 0
                    time.sleep(0.2)
                    continue
                if "座位" in msg and any(k in msg for k in ("预约", "占用", "已被", "被抢", "已约")):
                    taken.add(seat)
                    refresh_taken = True
                    seat_idx += 1
                    if seat_idx >= len(candidates):
                        self.log("候选座位已用完")
                        break
                    self.log(f"　{seat} 号已被抢，立即换 {candidates[seat_idx]} 号")
                    continue
                if "验证" in msg or "安全" in msg or "303" in msg or "302" in msg:
                    auto_fail_streak += 1
                    refresh_taken = True
                    self.log(f"　验证令牌失效（{auto_fail_streak}），换一张滑块重试")
                    if auto_fail_streak >= 2:
                        auto_fail_streak = 0
                        seat_idx += 1
                        if seat_idx >= len(candidates):
                            self.log("连续验证失败，重新加载选座页…")
                            self._ensure_ready(force=True)
                            seat_idx = 0
                        else:
                            self.log(f"↪ 改抢 {candidates[seat_idx]} 号")
                    else:
                        self._ensure_ready()
                        time.sleep(0.1)
                    continue
                if "开放" in msg or "未到" in msg:
                    wait_ts = max(self.target_ts + 0.6,
                                  time.time() + self.offset + 0.6)
                    left = max(0.0, wait_ts - (time.time() + self.offset))
                    self.log(f"　服务器还未开闸，{left:.1f}s 后重试（不扣请求）")
                    sleep_until(wait_ts, self.offset)
                    continue
                time.sleep(0.2)
                self._ensure_ready()
            if not done:
                if dry_run:
                    return
                self.log(f"⚠️ 时段 {seg['start']}-{seg['end']} 未抢到")
            else:
                self._state("success", f"{seat} 号 {seg['start']}-{seg['end']} 预约成功")
                time.sleep(0.3)
            first_attempt = False

        if self.results:
            self._state("done", f"完成 {len(self.results)}/{len(segments)} 个时段")
            self.log(f"🎉 完成：{len(self.results)}/{len(segments)} 个时段")
        else:
            self._state("failed", "未抢到")
            self.log("😞 本轮未抢到")

    @staticmethod
    def _parse_resp(resp: Dict[str, Any]) -> Dict[str, Any]:
        text = resp.get("text") or ""
        try:
            return json.loads(text)
        except Exception:
            return {"success": False, "msg": text[:120]}
