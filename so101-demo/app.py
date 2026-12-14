#!/usr/bin/python3
"""Native exhibition UI. Startup and refresh never open motor connections."""
import argparse
from datetime import datetime
import fcntl
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango
from common import ROOT, STATE_DIR, load_config, preflight

CSS = b"""
window { background:#111a29; color:#eef4ff; font-family:Sans; }
label { color:#eef4ff; }
.title { font-size:26px; font-weight:800; }
.muted { color:#aab9ce; font-size:13px; }
.badge { padding:9px 15px; border-radius:18px; background:#26354b; font-weight:700; }
.badge.ready { background:#163e35; color:#82edc0; }
.badge.error { background:#542d35; color:#ffb9bd; }
.badge.busy { background:#423b25; color:#ffdc91; }
.card { background:#1b283c; border:1px solid #304159; border-radius:12px; padding:14px; }
.card-value { font-size:20px; font-weight:700; }
.good { color:#80e3b7; } .bad { color:#ffbd99; }
.runtime { font-size:25px; font-weight:700; }
button { background-image:none; background:#253650; color:#eef4ff; border:1px solid #3b506d;
  border-radius:9px; padding:9px 15px; box-shadow:none; }
button:hover { background:#324964; }
button:disabled { color:#7c8da5; background:#1c2b40; border-color:#2c3d54; }
.start { background:#61dfae; color:#102b29; border-color:#61dfae; font-size:24px; font-weight:800; min-height:53px; }
.start:hover { background:#89edc7; }
.start:disabled { color:#829a99; background:#28463f; border-color:#35554b; }
.stop { background:#dd9958; color:#251b13; border-color:#dd9958; font-size:24px; font-weight:800; min-height:53px; }
.stop:hover { background:#efb577; }
.stop:disabled { background:#45382e; color:#a18b7a; border-color:#5a4839; }
checkbutton { padding:5px 0; } checkbutton check { min-width:20px; min-height:20px; }
.warning { background:#382d24; color:#ffe1b9; padding:10px 13px; border-radius:8px; font-size:13px; }
.simulation { background:#24395b; color:#bdd8ff; padding:9px; border-radius:8px; font-weight:700; }
.step { background:#182438; border-radius:9px; padding:11px; }
.step-title { font-weight:700; font-size:14px; }
textview, textview text { background:#0d1522; color:#cad7eb; font-family:monospace; font-size:12px; }
expander { color:#bacce4; }
"""


def style(widget, cls):
    widget.get_style_context().add_class(cls)
    return widget


def label(text="", cls=None, wrap=False):
    widget = Gtk.Label(label=text, xalign=0)
    if cls:
        style(widget, cls)
    widget.set_line_wrap(wrap)
    if wrap:
        widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        widget.set_max_width_chars(100)
    return widget


class DemoWindow(Gtk.Window):
    def __init__(self, args):
        super().__init__(title="SO-101 전시 시연")
        self.args = args
        self.set_wmclass("so101-demo", "so101-demo")
        self.set_default_size(1040, 760)
        self.set_size_request(820, 640)
        self.connect("delete-event", self.on_close)
        self.connect("key-press-event", self.on_key)
        self.connect("destroy", lambda *_: Gtk.main_quit())
        self.process = None
        self.run_token = self.reader_count = self.generation = 0
        self.stop_requested = self.close_after_run = self.run_error = False
        self.stop_at = self.started_at = self.stats_at = None
        self.last_error = ""
        self.last_outcome = None
        self.ready = self.checking = False
        self.check_signature = None
        self.last_checks = {}
        self.stats_elapsed = 0
        self.last_stats_log = 0
        self.cfg = load_config()
        self.log_dir = STATE_DIR / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.log_dir / (datetime.now().strftime("demo-%Y%m%d-%H%M%S") + ".log")
        self.log_file = self.log_path.open("a", encoding="utf-8", buffering=1)
        self.connect("destroy", lambda *_: self.log_file.close())
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.build_ui()
        self.log("실행 화면 시작" + (" · 연습 모드" if args.simulate else ""))
        self.refresh_checks()
        GLib.timeout_add_seconds(3, self.periodic_check)
        if args.screenshot:
            GLib.timeout_add(2000, self.save_screenshot)
        if args.smoke_test:
            GLib.timeout_add(5000, self.smoke_close)

    def build_ui(self):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.add(scroll)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(22)
        scroll.add(box)
        header = Gtk.Box(spacing=14)
        icon = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(ROOT / "icon.svg"), 48, 48, True)
        self.set_icon(icon)
        header.pack_start(Gtk.Image.new_from_pixbuf(icon), False, False, 0)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        titles.pack_start(label("SO-101 전시 시연", "title"), False, False, 0)
        titles.pack_start(label("리더 팔을 움직이면 팔로워 팔이 따라 움직입니다.", "muted"), False, False, 0)
        header.pack_start(titles, True, True, 0)
        self.badge = style(label("연결 확인 중"), "badge")
        self.badge.set_valign(Gtk.Align.CENTER)
        header.pack_end(self.badge, False, False, 0)
        box.pack_start(header, False, False, 0)
        if self.args.simulate:
            box.pack_start(label("연습 모드 · 실제 로봇 연결 안 함", "simulation"), False, False, 0)
        cards = Gtk.Box(spacing=11, homogeneous=True)
        self.cards = {}
        for key, title in (("leader", "리더 USB"), ("follower", "팔로워 USB"), ("calibration", "저장된 보정 파일")):
            card = style(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5), "card")
            value, detail = label("확인 중", "card-value"), label("장치 설정 확인", "muted")
            detail.set_ellipsize(Pango.EllipsizeMode.END)
            for widget in (label(title, "muted"), value, detail):
                card.pack_start(widget, False, False, 0)
            cards.pack_start(card, True, True, 0)
            self.cards[key] = value, detail
        box.pack_start(cards, False, False, 0)
        self.summary = label("USB 경로와 보정 파일을 확인합니다.", "muted", True)
        box.pack_start(self.summary, False, False, 0)
        details = Gtk.Expander(label="연결 점검 상세")
        self.check_details = label("", "muted", True)
        self.check_details.set_selectable(True)
        details.add(self.check_details)
        box.pack_start(details, False, False, 0)
        runtime = Gtk.Box(spacing=16)
        self.message = label("준비 사항을 확인하고 아래 확인란을 체크하세요.", wrap=True)
        runtime.pack_start(self.message, True, True, 0)
        self.elapsed, self.frequency = label("00:00", "runtime"), label(f"목표 {self.cfg['fps']} Hz", "muted")
        self.frequency.set_tooltip_text("실제 완료된 제어 주파수 / 목표 주파수")
        runtime.pack_end(self.frequency, False, False, 0)
        runtime.pack_end(self.elapsed, False, False, 0)
        box.pack_start(runtime, False, False, 0)
        controls = Gtk.Box(spacing=13, homogeneous=True)
        self.start_button = style(Gtk.Button(label="시연 시작"), "start")
        self.stop_button = style(Gtk.Button(label="시연 중지"), "stop")
        self.start_button.connect("clicked", self.start)
        self.stop_button.connect("clicked", lambda *_: self.request_stop())
        controls.pack_start(self.start_button, True, True, 0)
        controls.pack_start(self.stop_button, True, True, 0)
        box.pack_start(controls, False, False, 0)
        self.confirm = Gtk.CheckButton()
        self.confirm.add(label("로봇 고정·작업 공간 확보·두 팔의 비슷한 시작 자세를 확인했습니다", wrap=True))
        self.confirm.connect("toggled", lambda *_: self.update_controls())
        box.pack_start(self.confirm, False, False, 0)
        box.pack_start(label("중지하면 모터 힘이 풀릴 수 있습니다. 팔을 받친 후 중지하세요. 위험 시 로봇 전원을 차단하세요.", "warning", True), False, False, 0)
        steps = Gtk.Box(spacing=10, homogeneous=True)
        for title, text in (("1  준비", "두 로봇을 고정하고 공간을 비웁니다.\n시작 자세를 비슷하게 맞춥니다."),
                            ("2  시연", "확인란을 체크한 뒤 시작합니다.\n리더 팔을 천천히 움직입니다."),
                            ("3  중지", "팔을 받친 뒤 중지를 누릅니다.\n중지 완료 표시를 확인합니다.")):
            step = style(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5), "step")
            step.pack_start(label(title, "step-title"), False, False, 0)
            step.pack_start(label(text, "muted", True), False, False, 0)
            steps.pack_start(step, True, True, 0)
        box.pack_start(steps, False, False, 0)
        toolbar = Gtk.Box(spacing=9)
        self.refresh_button = Gtk.Button(label="연결 다시 확인")
        self.refresh_button.connect("clicked", self.manual_refresh)
        folder = Gtk.Button(label="로그 폴더")
        folder.connect("clicked", self.open_logs)
        toolbar.pack_start(self.refresh_button, False, False, 0)
        toolbar.pack_start(folder, False, False, 0)
        toolbar.pack_end(label("Esc: 시연 중지", "muted"), False, False, 0)
        box.pack_start(toolbar, False, False, 0)
        logs = Gtk.Expander(label="실행 로그")
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_min_content_height(160)
        self.log_view = Gtk.TextView(editable=False, cursor_visible=False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.set_left_margin(10)
        self.log_view.set_right_margin(10)
        self.log_buffer = self.log_view.get_buffer()
        self.log_end = self.log_buffer.create_mark("log-end", self.log_buffer.get_end_iter(), False)
        log_scroll.add(self.log_view)
        logs.add(log_scroll)
        box.pack_start(logs, False, False, 0)
        box.pack_start(label("USB·파일 점검 후, 실제 모터 응답은 시작할 때 확인합니다. 창을 닫으면 중지를 요청합니다.", "muted", True), False, False, 0)
        self.update_controls()

    def set_status(self, text, kind="", message=None):
        ctx = self.badge.get_style_context()
        for cls in ("ready", "error", "busy"):
            ctx.remove_class(cls)
        if kind:
            ctx.add_class(kind)
        self.badge.set_text(text)
        if message is not None:
            self.message.set_text(str(message)[:400])

    def log(self, text):
        line = datetime.now().strftime("%H:%M:%S") + "  " + str(text).rstrip()[:12000] + "\n"
        try:
            self.log_file.write(line)
        except (OSError, ValueError):
            pass
        self.log_buffer.insert(self.log_buffer.get_end_iter(), line)
        excess = self.log_buffer.get_line_count() - 500
        if excess > 0:
            self.log_buffer.delete(self.log_buffer.get_start_iter(), self.log_buffer.get_iter_at_line(excess))
        self.log_view.scroll_mark_onscreen(self.log_end)

    def update_controls(self):
        active = self.process is not None
        self.start_button.set_sensitive(not active and self.ready and self.confirm.get_active() and not self.args.smoke_test)
        self.stop_button.set_sensitive(active and not self.stop_requested)
        self.confirm.set_sensitive(not active and not self.args.smoke_test)
        self.refresh_button.set_sensitive(not active and not self.checking)

    def periodic_check(self):
        if self.process is None:
            self.refresh_checks()
        return True

    def manual_refresh(self, *_):
        if self.process is None:
            self.last_outcome = None
            self.ready = False
            self.set_status("연결 확인 중")
            self.refresh_checks()

    def refresh_checks(self):
        if self.checking or self.process is not None:
            return
        self.checking = True
        generation = self.generation
        self.update_controls()
        def worker():
            cfg = None
            try:
                cfg = load_config()
                if self.args.simulate:
                    result = {"ok": True, "checks": [{"key": key, "label": name, "ok": True, "detail": "연습 모드"}
                        for key, name in (("leader", "리더 USB"), ("follower", "팔로워 USB"), ("leader_calibration", "리더 보정"),
                                          ("follower_calibration", "팔로워 보정"), ("python", "실행 환경"), ("lerobot", "LeRobot"))]}
                else:
                    result = preflight(cfg)
            except Exception as error:
                result = {"ok": False, "checks": [{"key": "config", "label": "실행 설정", "ok": False, "detail": str(error)}]}
            GLib.idle_add(self.apply_checks, generation, cfg, result)
        threading.Thread(target=worker, daemon=True).start()

    def apply_checks(self, generation, cfg, result):
        self.checking = False
        if generation != self.generation or self.process is not None:
            self.update_controls()
            return False
        if cfg is not None:
            self.cfg = cfg
            self.frequency.set_text(f"목표 {self.cfg['fps']} Hz")
        self.last_checks = result
        checks = result.get("checks", [])
        self.ready = bool(result.get("ok") and checks and all(c["ok"] for c in checks))
        by_key = {c["key"]: c for c in checks}
        for name, keys in (("leader", ("leader",)), ("follower", ("follower",)), ("calibration", ("leader_calibration", "follower_calibration"))):
            group = [by_key[k] for k in keys if k in by_key]
            good = len(group) == len(keys) and all(c["ok"] for c in group)
            value, detail = self.cards[name]
            value.set_text("확인 완료" if good else "확인 필요")
            for cls in ("good", "bad"):
                value.get_style_context().remove_class(cls)
            style(value, "good" if good else "bad")
            detail.set_text(" / ".join(c["detail"] for c in group) or "점검 결과 없음")
        failures = [c for c in checks if not c["ok"]]
        self.summary.set_text(f"점검 {len(checks)}개 완료 · 준비 확인란을 체크하면 시작할 수 있습니다." if self.ready else
                              " · ".join(c["label"] + ": " + c["detail"] for c in failures[:2]))
        self.check_details.set_text("\n".join(("✓ " if c["ok"] else "• ") + c["label"] + " — " + c["detail"] for c in checks))
        signature = json.dumps(checks, ensure_ascii=False, sort_keys=True)
        if signature != self.check_signature:
            self.check_signature = signature
            self.log("연결 점검: " + signature)
        if self.last_outcome is None:
            self.set_status("시연 준비 완료" if self.ready else "확인 필요", "ready" if self.ready else "busy")
        self.update_controls()
        return False

    def start(self, *_):
        if self.args.smoke_test or self.process is not None or not self.ready or not self.confirm.get_active():
            return
        self.run_token += 1
        token = self.run_token
        self.generation += 1
        self.stop_requested = self.close_after_run = self.run_error = False
        self.stop_at = self.stats_at = self.last_outcome = None
        self.last_error = ""
        self.reader_count = 0
        self.started_at = time.monotonic()
        self.stats_elapsed = 0
        self.last_stats_log = 0
        command = [self.cfg["python"], "-u", str(ROOT / "runner.py"), "--run", "--parent-pid", str(os.getpid())]
        if self.args.simulate:
            command.append("--simulate")
        self.log("시연 시작 요청" + (" · 연습 모드" if self.args.simulate else ""))
        self.log(f"시작 설정: 목표 {self.cfg['fps']} Hz / max_relative_target={self.cfg['max_relative_target']}")
        try:
            self.process = subprocess.Popen(command, cwd=str(ROOT), env=dict(os.environ, PYTHONUNBUFFERED="1"),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                errors="replace", bufsize=1, start_new_session=True)
            os.set_blocking(self.process.stdin.fileno(), False)
        except Exception as error:
            if self.process is None:
                self.last_outcome = "error"
                self.confirm.set_active(False)
                self.set_status("실행 오류", "error", str(error))
                self.log(str(error))
                self.update_controls()
                return
            self.run_error, self.last_error = True, str(error)
            self.request_stop()
        self.set_status("시작 중", "busy", "두 팔을 받치고 초기화 완료를 기다려 주세요.")
        self.elapsed.set_text("00:00")
        self.frequency.set_text(f"— / {self.cfg['fps']} Hz")
        self.update_controls()
        for source in ("stdout", "stderr"):
            threading.Thread(target=self.read_child, args=(token, source, getattr(self.process, source)), daemon=True).start()
        GLib.timeout_add(200, self.poll_child, token)
        GLib.timeout_add_seconds(1, self.heartbeat, token)
        self.send_control("ping")

    def read_child(self, token, source, stream):
        try:
            for line in stream:
                GLib.idle_add(self.child_line, token, source, line.rstrip("\r\n"))
        finally:
            stream.close()
            GLib.idle_add(self.reader_finished, token)

    def reader_finished(self, token):
        if token == self.run_token:
            self.reader_count += 1
        return False

    def child_line(self, token, source, line):
        if token != self.run_token or self.process is None:
            return False
        if source == "stdout" and line.startswith("@SO101 "):
            try:
                event = json.loads(line[7:])
                if isinstance(event, dict):
                    self.handle_event(event)
                    return False
            except (ValueError, TypeError):
                pass
        if line:
            self.log(("stderr: " if source == "stderr" else "") + line)
        return False

    def handle_event(self, event):
        kind = event.get("event")
        if kind == "stats":
            if self.stop_requested:
                return
            elapsed, hz = float(event.get("elapsed", 0)), float(event.get("hz", 0))
            if math.isfinite(elapsed) and math.isfinite(hz):
                self.stats_elapsed, self.stats_at = max(0, elapsed), time.monotonic()
                target = self.cfg["fps"]
                self.frequency.set_text(f"{max(0, hz):.1f} / {target} Hz")
                for cls in ("good", "bad"):
                    self.frequency.get_style_context().remove_class(cls)
                style(self.frequency, "good" if hz >= target * 0.8 else "bad")
                if not self.last_stats_log or self.stats_at - self.last_stats_log >= 5:
                    self.log("제어 주파수: " + json.dumps(event, ensure_ascii=False, sort_keys=True))
                    self.last_stats_log = self.stats_at
            return
        message = str(event.get("message", ""))
        if kind == "log":
            self.log(message)
            return
        if kind != "state":
            return
        state = event.get("state")
        self.log(f"상태 {state}: {message}")
        if state == "error":
            self.run_error, self.last_error = True, message
            self.set_status("실행 오류", "error", message)
        elif state in ("running", "starting") and not self.stop_requested and not self.run_error:
            self.set_status("시연 중" if state == "running" else "시작 중", "ready" if state == "running" else "busy", message)
        elif state == "stopping":
            self.stop_requested = True
            self.stop_at = self.stop_at or time.monotonic()
            if not self.run_error:
                self.set_status("중지 중", "busy", message)
            self.update_controls()
        elif state == "stopped" and not self.run_error:
            self.set_status("종료 확인 중", "busy", "실행 프로그램의 종료를 확인합니다.")

    def send_control(self, command):
        if self.process is None or self.process.poll() is not None:
            return
        try:
            os.write(self.process.stdin.fileno(), (command + "\n").encode("ascii"))
        except (BlockingIOError, BrokenPipeError, OSError, ValueError):
            pass

    def request_stop(self):
        if self.process is None or self.stop_requested:
            return
        self.stop_requested, self.stop_at = True, time.monotonic()
        self.log("시연 중지 요청")
        self.set_status("중지 중", "busy", "팔을 받치고 중지 완료를 기다리세요.")
        self.update_controls()
        self.send_control("stop")
        try:
            if self.process.poll() is None:
                self.process.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError as error:
            self.log("중지 신호 전달 오류: " + str(error))

    def heartbeat(self, token):
        if token != self.run_token or self.process is None:
            return False
        now = time.monotonic()
        if self.process.poll() is None:
            self.send_control("ping")
        seconds = self.stats_elapsed + (now - self.stats_at) if self.stats_at else now - self.started_at
        minute, second = divmod(int(max(0, seconds)), 60)
        self.elapsed.set_text(f"{minute:02d}:{second:02d}")
        if self.stop_requested and self.stop_at and now - self.stop_at >= 8:
            self.set_status("중지 대기", "error", "중지가 지연되고 있습니다. 팔을 받치고 로봇 전원을 차단하세요. 프로그램 종료를 기다립니다.")
        return True

    def poll_child(self, token):
        if token != self.run_token or self.process is None:
            return False
        code = self.process.poll()
        if code is None or self.reader_count < 2:
            return True
        process, self.process = self.process, None
        try:
            process.stdin.close()
        except (OSError, ValueError):
            pass
        self.log(f"실행 프로그램 종료: 코드 {code}")
        self.confirm.set_active(False)
        self.ready = False
        self.frequency.set_text(f"목표 {self.cfg['fps']} Hz")
        for cls in ("good", "bad"):
            self.frequency.get_style_context().remove_class(cls)
        if code != 0 or self.run_error:
            self.last_outcome = "error"
            self.set_status("오류로 종료", "error", (self.last_error or f"실행 오류 (코드 {code})") + " 로그를 확인하세요.")
        else:
            self.last_outcome = "stopped"
            self.set_status("중지 완료", message="로봇이 멈춘 것을 확인하세요. 다시 시작하려면 준비 사항을 확인하세요.")
        self.update_controls()
        if self.close_after_run:
            if self.run_error or code != 0:
                self.close_after_run = False
            else:
                self.destroy()
                return False
        self.refresh_checks()
        return False

    def on_key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape and self.process is not None:
            self.request_stop()
            return True
        return False

    def on_close(self, *_):
        if self.process is not None:
            self.close_after_run = True
            self.request_stop()
            return True
        return False

    def open_logs(self, *_):
        try:
            Gio.AppInfo.launch_default_for_uri(self.log_dir.resolve().as_uri(), None)
        except Exception as error:
            self.log("로그 폴더 열기 오류: " + str(error))
            self.message.set_text(str(self.log_dir))

    def save_screenshot(self):
        window = self.get_window()
        pixbuf = Gdk.pixbuf_get_from_window(window, 0, 0, self.get_allocated_width(), self.get_allocated_height())
        pixbuf.savev(self.args.screenshot, "png", [], [])
        return False

    def smoke_close(self):
        if self.process is None:
            self.destroy()
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--screenshot")
    args = parser.parse_args()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with (STATE_DIR / "ui.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("SO-101 시연 화면이 이미 실행 중입니다.")
            return 0
        okay = Gtk.init_check(None)
        if not (okay[0] if isinstance(okay, tuple) else okay):
            print("화면에 연결할 수 없습니다. 장치의 데스크톱에서 실행하세요.", file=sys.stderr)
            return 2
        try:
            window = DemoWindow(args)
        except Exception as error:
            print(str(error), file=sys.stderr)
            dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE,
                                       text="SO-101 시연 화면을 열지 못했습니다.")
            dialog.format_secondary_text(str(error))
            dialog.run()
            dialog.destroy()
            return 1
        window.show_all()
        Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
