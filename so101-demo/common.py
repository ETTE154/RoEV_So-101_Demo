"""Configuration and read-only readiness checks. Never opens a serial device."""

import json
import math
import os
from pathlib import Path
import stat

ROOT = Path(__file__).resolve().parent
MOTORS = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")
STATE_DIR = Path.home() / ".local" / "state" / "so101-demo"


def load_config(path=None):
    with open(path or ROOT / "config.json", encoding="utf-8") as stream:
        cfg = json.load(stream)
    if cfg.get("schema_version") != 1:
        raise ValueError("지원하지 않는 설정 파일 버전입니다.")
    for role in ("leader", "follower"):
        for key in ("port", "id", "calibration"):
            if not isinstance(cfg[role].get(key), str) or not cfg[role][key]:
                raise ValueError(f"{role}.{key} 설정이 없습니다.")
        if not Path(cfg[role]["port"]).is_absolute() or not Path(cfg[role]["calibration"]).is_absolute():
            raise ValueError("포트와 보정 파일은 절대 경로여야 합니다.")
        if Path(cfg[role]["calibration"]).stem != cfg[role]["id"]:
            raise ValueError("보정 파일 이름과 로봇 ID가 다릅니다.")
    if not isinstance(cfg.get("python"), str) or not Path(cfg["python"]).is_absolute():
        raise ValueError("Python 실행 경로를 확인하세요.")
    limits = {"fps": (1, 60),
              "initial_pose_tolerance_degrees": (1, 30),
              "initial_gripper_tolerance_percent": (1, 40), "watchdog_timeout_s": (2, 5)}
    for key, (low, high) in limits.items():
        value = cfg.get(key)
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{key} 설정은 {low}~{high} 범위여야 합니다.")
    if not isinstance(cfg["fps"], int):
        raise ValueError("fps는 정수여야 합니다.")
    relative_target = cfg.get("max_relative_target")
    if relative_target is not None:
        if isinstance(relative_target, bool) or not isinstance(relative_target, (int, float)) or not math.isfinite(relative_target) or not 0.01 <= relative_target <= 2:
            raise ValueError("max_relative_target은 null 또는 0.01~2 범위여야 합니다.")
        cfg["max_relative_target"] = float(relative_target)
    return cfg


def validate_calibration(path):
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
    if set(data) != set(MOTORS):
        raise ValueError("6개 관절의 보정 정보가 필요합니다.")
    for index, motor in enumerate(MOTORS, 1):
        item = data[motor]
        if not isinstance(item, dict) or item.get("id") != index:
            raise ValueError(f"{motor}: 모터 ID가 다릅니다.")
        for key in ("id", "drive_mode", "homing_offset", "range_min", "range_max"):
            if type(item.get(key)) is not int:
                raise ValueError(f"{motor}: {key} 값이 올바르지 않습니다.")
        if not 0 <= item["range_min"] < item["range_max"] <= 4095:
            raise ValueError(f"{motor}: 보정 범위가 올바르지 않습니다.")
    return data


def port_users(ports):
    """Inspect proc symlinks, without touching the devices or changing torque."""
    wanted = {os.path.realpath(p) for p in ports}
    found = []
    proc = Path("/proc")
    if not proc.is_dir():
        return found
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            for fd in (entry / "fd").iterdir():
                if os.readlink(fd) in wanted:
                    found.append(int(entry.name))
                    break
        except (OSError, PermissionError):
            continue
    return sorted(set(found))


def preflight(cfg):
    checks = []

    def add(key, label, okay, detail):
        checks.append(dict(key=key, label=label, ok=bool(okay), detail=detail))

    python = Path(cfg["python"])
    add("python", "실행 환경", python.is_file() and os.access(python, os.X_OK), str(python))
    metadata = list((python.parent.parent / "lib").glob("python*/site-packages/lerobot-*.dist-info/METADATA"))
    version = None
    for meta in metadata:
        try:
            for line in meta.read_text(encoding="utf-8").splitlines():
                if line.startswith("Version: "):
                    version = line.split(": ", 1)[1]
                    break
        except OSError:
            continue
    expected = cfg["expected_lerobot_version"]
    add("lerobot", "LeRobot", version == expected, f"설치 {version or '없음'} / 설정 {expected}")
    for role, label in (("leader", "리더 USB"), ("follower", "팔로워 USB")):
        port = Path(cfg[role]["port"])
        okay = False
        try:
            okay = stat.S_ISCHR(port.stat().st_mode) and os.access(port, os.R_OK | os.W_OK)
        except OSError:
            pass
        detail = f"{port.name} → {os.path.realpath(port)}" if port.exists() else "USB 케이블과 연결을 확인하세요."
        if port.exists() and not okay:
            detail = "장치 접근 권한을 확인하세요. (dialout 그룹)"
        add(role, label, okay, detail)
        try:
            validate_calibration(cfg[role]["calibration"])
            add(role + "_calibration", label.replace("USB", "보정"), True, cfg[role]["id"] + " · 6개 관절")
        except (OSError, ValueError, TypeError, KeyError) as error:
            add(role + "_calibration", label.replace("USB", "보정"), False, str(error))
    distinct = os.path.realpath(cfg["leader"]["port"]) != os.path.realpath(cfg["follower"]["port"])
    add("ports_distinct", "장치 구분", distinct, "고유 USB ID 사용" if distinct else "리더와 팔로워 포트가 같습니다.")
    busy = port_users([cfg[role]["port"] for role in ("leader", "follower")])
    add("ports_busy", "다른 프로그램", not busy, "포트 사용 없음" if not busy else "포트 사용 중 · PID " + ", ".join(map(str, busy)))
    try:
        from wrist_limits import read_limit
        limit = read_limit(cfg)
        if limit:
            add("wrist_limit", "4번 손목 범위", True, "현장에서 확인한 손목 한계 적용 · 기존 원점 유지")
    except (OSError, ValueError, KeyError, TypeError) as error:
        add("wrist_limit", "4번 손목 범위", False, str(error))
    return dict(ok=all(item["ok"] for item in checks), checks=checks)
