"""Read motor-4 registers without changing torque, goals, or EEPROM."""
import json
from pathlib import Path

from common import load_config, preflight
from runner import acquire_lock, make_hardware
from wrist_limits import calibrated_with_limit, read_limit

cfg = load_config()
with acquire_lock():
    result = preflight(cfg)
    if not result["ok"]:
        raise RuntimeError("Read-only diagnosis requires unused ports: " + str(result))
    leader, follower = make_hardware(cfg)
    results = {}
    for role, device in (("leader", leader), ("follower", follower)):
        try:
            device.bus.connect()
            values = {}
            for key in ("Present_Position", "Goal_Position", "Min_Position_Limit", "Max_Position_Limit", "Homing_Offset", "Torque_Enable", "Operating_Mode", "Present_Temperature", "Present_Load", "Present_Current"):
                try:
                    values[key] = device.bus.read(key, "wrist_flex", normalize=False)
                except Exception as error:
                    values[key] = "read error: " + str(error)
            values["calibration"] = json.loads(Path(cfg[role]["calibration"]).read_text())["wrist_flex"]
            values["position_degrees"] = device.bus.read("Present_Position", "wrist_flex")
            values["calibration_matches_motors"] = device.is_calibrated
            if role == "follower":
                values["demo_calibration_matches_motors"] = calibrated_with_limit(device, read_limit(cfg))
            results[role] = values
        finally:
            if device.bus.is_connected:
                device.bus.disconnect(disable_torque=False)
    print(json.dumps(results, ensure_ascii=False, indent=2))
