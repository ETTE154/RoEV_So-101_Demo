from dataclasses import dataclass
import json
import tempfile
from pathlib import Path
import unittest

from wrist_limits import calibrated_with_limit, check_present_within_limit, constrain_action, ensure_physical_limit, make_limit_document, read_limit

CFG = {"follower": {"port": "/dev/serial/by-id/verified-follower", "id": "my_follower"}}
BASE = {"id": 4, "drive_mode": 0, "homing_offset": -1839, "range_min": 879, "range_max": 2913}
RAW = json.dumps({"wrist_flex": BASE}).encode()


class Bus:
    def __init__(self):
        self.registers = {"Min_Position_Limit": 879, "Max_Position_Limit": 2913, "Torque_Enable": 0}
        self.writes = []

    def read(self, register, motor, **kwargs):
        return self.registers[register]

    def write(self, register, motor, value, **kwargs):
        self.writes.append((register, motor, value))
        self.registers[register] = value


class WristLimitsTests(unittest.TestCase):
    def test_measured_downward_endpoint_extends_only_upper_boundary(self):
        doc = make_limit_document(CFG, RAW, 3226)
        self.assertEqual(doc["limits"], {"min": 879, "max": 3203})
        self.assertEqual(doc["base"], BASE)
        self.assertEqual(doc["capture"]["boundary"], "max")

    def test_lower_encoder_endpoint_extends_only_lower_boundary(self):
        doc = make_limit_document(CFG, RAW, 650)
        self.assertEqual(doc["limits"], {"min": 673, "max": 2913})

    def test_unverified_large_or_inside_endpoint_rejected(self):
        for position in (2000, 2915, 4000, -1, 4096, True):
            with self.subTest(position=position), self.assertRaises(ValueError):
                make_limit_document(CFG, RAW, position)

    def test_only_upper_register_written_and_torque_unchanged(self):
        bus = Bus()
        ensure_physical_limit(bus, make_limit_document(CFG, RAW, 3226))
        self.assertEqual(bus.writes, [("Max_Position_Limit", "wrist_flex", 3203)])
        self.assertEqual(bus.registers["Torque_Enable"], 0)

    def test_torque_on_refuses_any_write(self):
        bus = Bus()
        bus.registers["Torque_Enable"] = 1
        with self.assertRaises(RuntimeError):
            ensure_physical_limit(bus, make_limit_document(CFG, RAW, 3226))
        self.assertEqual(bus.writes, [])

    def test_unexpected_hardware_limit_refuses_write(self):
        bus = Bus()
        bus.registers["Min_Position_Limit"] = 777
        with self.assertRaises(RuntimeError):
            ensure_physical_limit(bus, make_limit_document(CFG, RAW, 3226))
        self.assertEqual(bus.writes, [])

    def test_goal_bounds_keep_old_zero_and_other_joints(self):
        doc = make_limit_document(CFG, RAW, 3226)
        neutral = {"wrist_flex.pos": 0.0, "elbow_flex.pos": 50.0}
        self.assertEqual(constrain_action(neutral, doc), neutral)
        limited = constrain_action(dict(neutral, **{"wrist_flex.pos": 200.0}), doc)
        self.assertAlmostEqual(limited["wrist_flex.pos"], (3203 - 1896) * 360 / 4095)
        self.assertEqual(limited["elbow_flex.pos"], 50.0)
        target = 107.95
        self.assertEqual(constrain_action({"wrist_flex.pos": target}, doc)["wrist_flex.pos"], target)

    def test_capture_pose_outside_margin_refuses_enable(self):
        doc = make_limit_document(CFG, RAW, 3226)
        with self.assertRaisesRegex(RuntimeError, "범위 밖"):
            check_present_within_limit({"wrist_flex": 3226}, doc)
        check_present_within_limit({"wrist_flex": 3124}, doc)

    def test_tampered_or_wrong_calibration_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            calibration = Path(directory) / "cal.json"
            calibration.write_bytes(RAW)
            cfg = {"follower": dict(CFG["follower"], calibration=str(calibration))}
            document = make_limit_document(cfg, RAW, 3226)
            path = Path(directory) / "limit.json"
            path.write_text(json.dumps(document))
            self.assertEqual(read_limit(cfg, path)["limits"]["max"], 3203)
            document["limits"]["min"] = 0
            path.write_text(json.dumps(document))
            with self.assertRaises(ValueError):
                read_limit(cfg, path)

    def test_calibration_comparison_restores_normalization_midpoint(self):
        @dataclass
        class Cal:
            range_min: int
            range_max: int
        class Device:
            def __init__(self):
                self.bus = Bus()
                self.bus.calibration = {"wrist_flex": Cal(879, 2913)}
            @property
            def is_calibrated(self):
                return self.bus.calibration["wrist_flex"].range_max == 3203
        device = Device()
        original = device.bus.calibration
        self.assertTrue(calibrated_with_limit(device, make_limit_document(CFG, RAW, 3226)))
        self.assertIs(device.bus.calibration, original)
        self.assertEqual(device.bus.calibration["wrist_flex"].range_max, 2913)


if __name__ == "__main__":
    unittest.main(verbosity=2)
