"""A verified wrist-only physical limit, separate from normalization calibration.

Changing calibration min/max changes LeRobot's degree zero. Keep the original
calibration untouched; validate an isolated encoder limit and use it when
checking the device. No function in this module enables torque or moves a motor.
"""
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path

PATH = Path(__file__).resolve().parent / "wrist_limits.json"
MARGIN_COUNTS = 23  # 2.02 degrees at 4096 counts/revolution
MAX_EXTENSION_COUNTS = 512  # reject an ambiguous wrap or a large recalibration


def make_limit_document(cfg, calibration_bytes, captured_position):
    base = json.loads(calibration_bytes)["wrist_flex"]
    if type(captured_position) is not int or not 0 <= captured_position <= 4095:
        raise ValueError("4번 손목 위치 값이 올바르지 않습니다.")
    low, high = base["range_min"], base["range_max"]
    if captured_position > high + MARGIN_COUNTS:
        boundary = "max"
        high = captured_position - MARGIN_COUNTS
        extension = high - base["range_max"]
    elif captured_position < low - MARGIN_COUNTS:
        boundary = "min"
        low = captured_position + MARGIN_COUNTS
        extension = base["range_min"] - low
    else:
        raise ValueError("확인한 위치가 기존 한계보다 충분히 바깥에 있지 않습니다. 한계값을 바꾸지 않습니다.")
    if extension > MAX_EXTENSION_COUNTS:
        raise ValueError("범위 차이가 커서 단일 한계 보정으로 적용할 수 없습니다. 전체 자세 보정을 점검하세요.")
    return {"schema_version": 1, "role": "follower", "joint": "wrist_flex", "motor_id": 4,
            "port": cfg["follower"]["port"], "robot_id": cfg["follower"]["id"],
            "calibration_sha256": hashlib.sha256(calibration_bytes).hexdigest(),
            "base": base, "limits": {"min": low, "max": high},
            "capture": {"position": captured_position, "boundary": boundary, "margin_counts": MARGIN_COUNTS}}


def read_limit(cfg, path=None):
    target = Path(path) if path else PATH
    if not target.exists():
        return None
    doc = json.loads(target.read_text(encoding="utf-8"))
    calibration = Path(cfg["follower"]["calibration"]).read_bytes()
    expected = make_limit_document(cfg, calibration, doc["capture"]["position"])
    # Every behavior-affecting field must match the measured, scoped document.
    if any(doc.get(key) != value for key, value in expected.items()):
        raise ValueError("4번 손목 한계 보정과 USB/기존 보정 정보가 다릅니다. 손목 한계 설정을 점검하세요.")
    return doc


def calibrated_with_limit(device, document):
    if document is None:
        return device.is_calibrated
    original = device.bus.calibration
    expected = dict(original)
    expected["wrist_flex"] = replace(original["wrist_flex"], range_min=document["limits"]["min"], range_max=document["limits"]["max"])
    device.bus.calibration = expected
    try:
        return device.is_calibrated
    finally:
        device.bus.calibration = original


def physical_bounds_match(bus, document):
    if document is None:
        return True
    for register, key in (("Min_Position_Limit", "min"), ("Max_Position_Limit", "max")):
        if bus.read(register, "wrist_flex", normalize=False) != document["limits"][key]:
            return False
    return True


def ensure_physical_limit(bus, document):
    """Called only with wrist torque disabled; retain verified homing and limits."""
    if document is None:
        return
    if bus.read("Torque_Enable", "wrist_flex", normalize=False) != 0:
        raise RuntimeError("4번 모터 힘이 켜져 있어 한계값을 적용하지 않습니다.")
    expected = document["limits"]
    baseline = {"min": document["base"]["range_min"], "max": document["base"]["range_max"]}
    registers = (("Min_Position_Limit", "min"), ("Max_Position_Limit", "max"))
    current = {key: bus.read(register, "wrist_flex", normalize=False) for register, key in registers}
    # Accept only a previously verified setting or the original setting.
    if current not in (baseline, expected):
        raise RuntimeError("4번 모터 한계값이 예상과 다릅니다. 자동으로 덮어쓰지 않습니다.")
    for register, key in registers:
        if current[key] != expected[key]:
            bus.write(register, "wrist_flex", expected[key], normalize=False)
            if bus.read(register, "wrist_flex", normalize=False) != expected[key]:
                raise RuntimeError("4번 모터 한계값 기록 확인에 실패했습니다.")


def constrain_action(action, document):
    """Clamp wrist targets in the unchanged coordinate; leave other joints alone."""
    if document is None:
        return action
    position = action["wrist_flex.pos"]
    if not math.isfinite(position):
        raise ValueError("4번 손목 목표 위치가 올바르지 않습니다.")
    midpoint = (document["base"]["range_min"] + document["base"]["range_max"]) / 2
    lower = (document["limits"]["min"] - midpoint) * 360 / 4095
    upper = (document["limits"]["max"] - midpoint) * 360 / 4095
    result = dict(action)
    result["wrist_flex.pos"] = min(upper, max(lower, position))
    return result


def check_present_within_limit(positions, document):
    if document and not document["limits"]["min"] <= positions["wrist_flex"] <= document["limits"]["max"]:
        raise RuntimeError("4번 손목이 보정한 범위 밖에 있습니다. 팔을 받친 상태에서 최저 위치보다 조금 안쪽으로 옮기고 두 팔의 시작 자세를 맞추세요.")
