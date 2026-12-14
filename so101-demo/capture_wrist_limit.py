"""Persist only an operator-verified wrist endpoint. Never enables motor torque."""
import argparse
from dataclasses import asdict
from datetime import datetime
import json
import os
from pathlib import Path
import statistics
import time

from common import STATE_DIR, load_config, preflight
from runner import acquire_lock, make_hardware
from wrist_limits import PATH, calibrated_with_limit, ensure_physical_limit, make_limit_document


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected-position", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    cfg = load_config()
    with acquire_lock():
        ready = preflight(cfg)
        if not ready["ok"]:
            raise RuntimeError("시연과 다른 포트 사용을 중지한 상태에서 보정해야 합니다: " + str(ready))
        if PATH.exists():
            raise RuntimeError("이미 손목 한계 보정이 있습니다. 기존 기록을 먼저 점검하세요.")
        _, follower = make_hardware(cfg)
        bus = follower.bus
        base_bytes = Path(cfg["follower"]["calibration"]).read_bytes()
        try:
            bus.connect()
            if not follower.is_calibrated:
                raise RuntimeError("모터와 기존 보정 파일이 다릅니다. 한계값을 변경하지 않습니다.")
            if bus.read("Torque_Enable", "wrist_flex", normalize=False) != 0:
                raise RuntimeError("4번 모터 힘이 켜져 있습니다. 팔을 받친 뒤 시연을 중지하세요.")
            before = {name: asdict(value) for name, value in bus.read_calibration().items()}
            samples = []
            for _ in range(25):
                if bus.read("Torque_Enable", "wrist_flex", normalize=False) != 0:
                    raise RuntimeError("측정 중 모터 상태가 바뀌어 중단합니다.")
                samples.append(bus.read("Present_Position", "wrist_flex", normalize=False))
                time.sleep(0.03)
            captured = int(statistics.median(samples))
            if max(samples) - min(samples) > 12 or abs(captured - args.expected_position) > 15:
                raise RuntimeError("안전 위치가 앞서 확인한 위치와 다르거나 움직이고 있습니다. 보정을 중단합니다.")
            document = make_limit_document(cfg, base_bytes, captured)
            document["operator_verified"] = True
            document["captured_at"] = datetime.now().astimezone().isoformat()
            document["sample_span"] = max(samples) - min(samples)
            print(json.dumps(document, ensure_ascii=False, indent=2), flush=True)
            if not args.apply:
                return 0
            backup = STATE_DIR / "backups" / datetime.now().strftime("wrist-%Y%m%d-%H%M%S")
            backup.mkdir(parents=True, exist_ok=False)
            (backup / "follower-calibration.json").write_bytes(base_bytes)
            (backup / "motors-before.json").write_text(json.dumps(before, indent=2), encoding="utf-8")
            (backup / "proposal.json").write_text(json.dumps(document, indent=2), encoding="utf-8")
            staged = PATH.with_suffix(".json.pending")
            staged.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            applied = False
            try:
                ensure_physical_limit(bus, document)
                applied = True
                after = {name: asdict(value) for name, value in bus.read_calibration().items()}
                expected_after = json.loads(json.dumps(before))
                expected_after["wrist_flex"]["range_min"] = document["limits"]["min"]
                expected_after["wrist_flex"]["range_max"] = document["limits"]["max"]
                if after != expected_after or not calibrated_with_limit(follower, document):
                    raise RuntimeError("예상한 4번 한계 외의 값이 달라졌습니다.")
                if bus.read("Torque_Enable", "wrist_flex", normalize=False) != 0:
                    raise RuntimeError("기록 후 모터 힘 상태를 확인하지 못했습니다.")
                os.replace(staged, PATH)
                (backup / "motors-after.json").write_text(json.dumps(after, indent=2), encoding="utf-8")
                print(json.dumps({"applied": True, "backup": str(backup), "limits": document["limits"],
                                  "calibration_file_unchanged": Path(cfg["follower"]["calibration"]).read_bytes() == base_bytes,
                                  "torque_enabled": False}, ensure_ascii=False), flush=True)
            except Exception:
                # Restore just the two old wrist limit registers; do not alter
                # homing, goals, torque, or other joints.
                if bus.read("Torque_Enable", "wrist_flex", normalize=False) == 0:
                    bus.write("Min_Position_Limit", "wrist_flex", before["wrist_flex"]["range_min"], normalize=False)
                    bus.write("Max_Position_Limit", "wrist_flex", before["wrist_flex"]["range_max"], normalize=False)
                if PATH.exists():
                    PATH.unlink()
                raise
            finally:
                if staged.exists():
                    staged.unlink()
        finally:
            if bus.is_connected:
                bus.disconnect(disable_torque=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
