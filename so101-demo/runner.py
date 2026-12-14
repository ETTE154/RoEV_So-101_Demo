#!/usr/bin/env python3
"""Supervised SO-101 teleoperation. Importing or checking never touches hardware.

Follower configuration values retain LeRobot 0.4.4's Apache-2.0 SOFollower
configuration (Copyright 2026 The HuggingFace Inc. team). Torque is enabled only
after all settings and the current-position goal have been acknowledged.
"""

import argparse
import json
import logging
import math
import os
from pathlib import Path
import select
import signal
import sys
import threading
import time
import traceback

from common import MOTORS, STATE_DIR, load_config, preflight
from wrist_limits import calibrated_with_limit, check_present_within_limit, constrain_action, ensure_physical_limit, read_limit


class StopRequested(Exception):
    pass


class StopToken:
    def __init__(self):
        self.event = threading.Event()
        self.reason = "운영자가 시연을 중지했습니다."

    def request(self, reason=None):
        if reason and not self.event.is_set():
            self.reason = reason
        self.event.set()

    def check(self):
        if self.event.is_set():
            raise StopRequested(self.reason)


def emit(event, **data):
    try:
        print("@SO101 " + json.dumps(dict(event=event, **data), ensure_ascii=False), flush=True)
    except BrokenPipeError:
        pass


class ClampLogFilter(logging.Filter):
    """Keep a fast control loop from flooding the GTK event queue and disk."""
    def __init__(self):
        super().__init__()
        self.next_log = 0

    def filter(self, record):
        if record.getMessage().startswith("Relative goal position magnitude had to be clamped"):
            now = time.monotonic()
            if now < self.next_log:
                return False
            self.next_log = now + 5
        return True


def acquire_lock(path=None):
    import fcntl
    lock_path = Path(path) if path else STATE_DIR / "runner.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    stream = lock_path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        stream.close()
        raise RuntimeError("이미 시연 프로그램이 실행 중입니다. 기존 화면에서 먼저 중지하세요.")
    stream.seek(0)
    stream.truncate()
    stream.write(str(os.getpid()))
    stream.flush()
    return stream


def monitor_controller(token, timeout, parent_pid, stream=None):
    """The GTK main loop supplies heartbeat; this thread never accesses motors."""
    stream = stream or sys.stdin
    last_ping = time.monotonic()
    pending = b""
    try:
        fd = stream.fileno()
        while not token.event.is_set():
            if parent_pid and os.getppid() != parent_pid:
                token.request("실행 화면과 연결이 끊겨 시연을 중지합니다.")
                return
            readable, _, _ = select.select([fd], [], [], 0.2)
            if readable:
                chunk = os.read(fd, 4096)
                if not chunk:
                    token.request("실행 화면이 종료되어 시연을 중지합니다.")
                    return
                pending += chunk
                if len(pending) > 8192:
                    token.request("실행 화면의 제어 메시지가 올바르지 않습니다.")
                    return
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    if line.strip() == b"ping":
                        last_ping = time.monotonic()
                    elif line.strip() == b"stop":
                        token.request()
                        return
            if time.monotonic() - last_ping > timeout:
                token.request("실행 화면의 응답이 없어 시연을 중지합니다.")
                return
    except (OSError, ValueError):
        token.request("실행 화면의 연결 오류로 시연을 중지합니다.")


def validate_positions(values, keys):
    if set(values) != set(keys):
        raise RuntimeError("관절 위치 데이터가 완전하지 않습니다.")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values.values()):
        raise RuntimeError("관절 위치 데이터가 올바르지 않습니다.")


def check_initial_pose(leader_positions, follower_positions, cfg):
    validate_positions(leader_positions, MOTORS)
    validate_positions(follower_positions, MOTORS)
    differences = []
    for motor in MOTORS:
        tolerance = cfg["initial_gripper_tolerance_percent"] if motor == "gripper" else cfg["initial_pose_tolerance_degrees"]
        difference = abs(leader_positions[motor] - follower_positions[motor])
        if difference > tolerance:
            differences.append(f"{motor} {difference:.1f}{'%' if motor == 'gripper' else '°'}")
    if differences:
        raise RuntimeError("시작 자세가 다릅니다. 두 팔을 비슷한 자세로 맞춘 뒤 다시 시작하세요. 차이: " + ", ".join(differences))


def configure_follower(bus, token, position_mode=0, wrist_limit=None):
    """Keep original recommended settings, seed goal while torque is disabled.

    Do not use torque_disabled(): its finally enables torque even on failure.
    Raw goal writes use acknowledged individual writes, not unacknowledged sync.
    """
    token.check()
    bus.disable_torque()
    token.check()
    ensure_physical_limit(bus, wrist_limit)
    bus.configure_motors()
    for motor in MOTORS:
        token.check()
        for register, value in (("Operating_Mode", position_mode), ("P_Coefficient", 16),
                                ("I_Coefficient", 0), ("D_Coefficient", 32)):
            bus.write(register, motor, value)
        if motor == "gripper":
            for register, value in (("Max_Torque_Limit", 500), ("Protection_Current", 250), ("Overload_Torque", 25)):
                bus.write(register, motor, value)
    token.check()
    positions = bus.sync_read("Present_Position", normalize=False)
    validate_positions(positions, MOTORS)
    check_present_within_limit(positions, wrist_limit)
    for motor, value in positions.items():
        token.check()
        bus.write("Goal_Position", motor, value, normalize=False)
        actual = bus.read("Goal_Position", motor, normalize=False)
        if actual != value:
            raise RuntimeError(f"{motor}: 초기 목표 위치 확인에 실패했습니다.")
    token.check()
    bus.enable_torque()


def make_hardware(cfg):
    """Construct only. Serial opening is exclusively in run_hardware()."""
    from importlib.metadata import version
    if version("lerobot") != cfg["expected_lerobot_version"]:
        raise RuntimeError("LeRobot 버전이 달라졌습니다. 실행 설정을 다시 검토하세요.")
    from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig
    from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig
    leader_cfg = SO101LeaderConfig(port=cfg["leader"]["port"], id=cfg["leader"]["id"],
                                  calibration_dir=Path(cfg["leader"]["calibration"]).parent, use_degrees=True)
    follower_cfg = SO101FollowerConfig(port=cfg["follower"]["port"], id=cfg["follower"]["id"],
                                      calibration_dir=Path(cfg["follower"]["calibration"]).parent,
                                      use_degrees=True, max_relative_target=cfg["max_relative_target"],
                                      disable_torque_on_disconnect=True, cameras={})
    return SO101Leader(leader_cfg), SO101Follower(follower_cfg)


def cleanup(leader, follower):
    failures = []
    for label, device in (("팔로워", follower), ("리더", leader)):
        if device is None:
            continue
        bus = device.bus
        if not bus.is_connected:
            continue
        try:
            bus.disconnect(disable_torque=True)
        except Exception as error:
            failures.append(f"{label}: {error}")
            try:
                bus.port_handler.closePort()
            except Exception:
                pass
    if failures:
        raise RuntimeError("모터 힘 해제를 확인하지 못했습니다. 로봇 전원을 차단하세요. " + " / ".join(failures))


def teleop_loop(cfg, token, leader, follower, report=emit, wrist_limit=None):
    """Match the original read-observation/read-leader/send-action loop.

    Count completed periods, including I/O and the wait, for measured Hz.
    Waiting only the remaining period avoids adding I/O time to a fixed sleep.
    A slow period is never followed by a burst of catch-up commands.
    """
    began = last_stats = time.perf_counter()
    period = 1 / cfg["fps"]
    frames = overruns = 0
    work_total = max_interval = 0.0
    joint_error = gripper_error = 0.0
    while True:
        token.check()
        tick = time.perf_counter()
        # Keep the original follower feedback read: broadcast writes alone do
        # not prove that the follower is responding to commands.
        observation = follower.get_observation()
        validate_positions(observation, (m + ".pos" for m in MOTORS))
        token.check()
        action = leader.get_action()
        validate_positions(action, (m + ".pos" for m in MOTORS))
        action = constrain_action(action, wrist_limit)
        token.check()
        follower.send_action(action)
        joint_error = max(joint_error, *(abs(action[m + ".pos"] - observation[m + ".pos"]) for m in MOTORS if m != "gripper"))
        gripper_error = max(gripper_error, abs(action["gripper.pos"] - observation["gripper.pos"]))
        work = time.perf_counter() - tick
        work_total += work
        overruns += int(work > period)
        token.event.wait(max(0, period - work))
        now = time.perf_counter()
        frames += 1
        max_interval = max(max_interval, now - tick)
        if now - last_stats >= 1:
            report("stats", elapsed=now - began, hz=frames / (now - last_stats), target_hz=cfg["fps"],
                   work_ms=1000 * work_total / frames, overruns=overruns, max_interval_ms=1000 * max_interval,
                   max_joint_error_deg=joint_error, max_gripper_error_percent=gripper_error)
            last_stats = now
            frames = overruns = 0
            work_total = max_interval = joint_error = gripper_error = 0.0


def run_hardware(cfg, token, hardware_factory=make_hardware):
    leader = follower = None
    error = None
    try:
        token.check()
        leader, follower = hardware_factory(cfg)
        wrist_limit = read_limit(cfg)
        token.check()
        for label, device in (("리더", leader), ("팔로워", follower)):
            emit("log", message=f"{label} 모터 통신과 보정값을 확인합니다.")
            token.check()
            device.bus.connect()
            token.check()
            calibration_ok = device.is_calibrated if label == "리더" else (calibrated_with_limit(device, wrist_limit) or device.is_calibrated)
            if not calibration_ok:
                raise RuntimeError(f"{label} 모터와 저장된 보정값이 다릅니다. 기존 보정을 점검하세요. 자동 재보정은 하지 않습니다.")
        # No standard connect(): it can ask for calibration or enable torque early.
        check_initial_pose(leader.bus.sync_read("Present_Position"),
                           follower.bus.sync_read("Present_Position"), cfg)
        token.check()
        leader.configure()
        token.check()
        from lerobot.motors.feetech import OperatingMode
        configure_follower(follower.bus, token, OperatingMode.POSITION.value, wrist_limit)
        token.check()
        emit("log", message=f"원격 조종 목표 {cfg['fps']} Hz / max_relative_target={cfg['max_relative_target']}")
        emit("state", state="running", message=f"목표 {cfg['fps']} Hz · 리더를 움직여 시연하세요.")
        teleop_loop(cfg, token, leader, follower, wrist_limit=wrist_limit)
    except StopRequested:
        pass
    except Exception as exc:
        error = exc
    finally:
        emit("state", state="stopping", message="조종을 종료하고 모터 힘을 해제합니다. 팔을 받쳐 주세요.")
        try:
            cleanup(leader, follower)
        except Exception as exc:
            error = RuntimeError(f"{error}; {exc}" if error else str(exc))
    if error:
        raise error


def simulate(cfg, token):
    """Exercise supervisor/UI only. Does not import or instantiate motor classes."""
    emit("log", message="연습 모드: 실제 로봇에 연결하지 않습니다.")
    if token.event.wait(0.5):
        return
    token.check()
    emit("state", state="running", message="연습 모드 · 실제 로봇 연결 안 함")
    began = time.monotonic()
    while not token.event.wait(0.5):
        emit("stats", elapsed=time.monotonic() - began, hz=float(cfg["fps"]), target_hz=cfg["fps"],
             work_ms=0.0, overruns=0, max_interval_ms=1000 / cfg["fps"])
    emit("state", state="stopping", message="연습 모드 종료 중")


def main():
    parser = argparse.ArgumentParser(description="SO-101 전시 시연 실행기")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_true", help="파일과 USB 경로만 확인, 모터 통신 없음")
    modes.add_argument("--validate", action="store_true", help="설치 API와 보정 파일 로드만 확인, 모터 통신 없음")
    modes.add_argument("--run", action="store_true")
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--parent-pid", type=int)
    args = parser.parse_args()
    try:
        cfg = load_config()
        if args.check:
            result = preflight(cfg)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["ok"] else 1
        if args.validate:
            leader, follower = make_hardware(cfg)
            print(json.dumps({"ok": True, "leader": str(leader), "follower": str(follower),
                              "leader_connected": leader.bus.is_connected, "follower_connected": follower.bus.is_connected,
                              "target_hz": cfg["fps"], "max_relative_target": follower.config.max_relative_target}, ensure_ascii=False))
            return 0
        if not args.parent_pid or args.parent_pid != os.getppid():
            raise RuntimeError("바탕화면의 SO-101 시연 아이콘으로 시작하세요. 제어 화면 연결이 필요합니다.")
        with acquire_lock():
            logging.basicConfig(level=logging.WARNING)
            for handler in logging.getLogger().handlers:
                handler.addFilter(ClampLogFilter())
            token = StopToken()
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                signal.signal(sig, lambda *_: token.request())
            threading.Thread(target=monitor_controller, args=(token, cfg["watchdog_timeout_s"], args.parent_pid), daemon=True).start()
            emit("state", state="starting", message="시연 준비 중입니다. 두 팔을 받쳐 주세요.")
            if args.simulate:
                simulate(cfg, token)
            else:
                result = preflight(cfg)
                if not result["ok"]:
                    raise RuntimeError(" / ".join(c["label"] + ": " + c["detail"] for c in result["checks"] if not c["ok"]))
                run_hardware(cfg, token)
            emit("state", state="stopped", message=token.reason)
            return 0
    except StopRequested:
        emit("state", state="stopped", message="시연을 중지했습니다.")
        return 0
    except Exception as error:
        emit("log", message=traceback.format_exc())
        emit("state", state="error", message=str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
