"""Hardware-free regression tests for start sequencing and failure cleanup."""

import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

import common
import runner

CFG = json.loads((common.ROOT / "config.json").read_text(encoding="utf-8"))


class FakeBus:
    def __init__(self, fail=None):
        self.is_connected = False
        self.calls = []
        self.fail = fail
        self.goal = {}
        self.port_handler = self

    def record(self, name, *args):
        self.calls.append((name, *args))
        if self.fail == name:
            raise RuntimeError("injected " + name)

    def connect(self):
        self.is_connected = True  # handshake failure can leave open port
        self.record("connect")

    def disable_torque(self, **kwargs):
        self.record("disable")

    def configure_motors(self):
        self.record("configure")

    def write(self, register, motor, value, **kwargs):
        self.record("write", register, motor, value, kwargs.get("normalize", True))
        if register == "Goal_Position":
            self.goal[motor] = value

    def read(self, register, motor, **kwargs):
        self.record("read", register, motor)
        return self.goal[motor]

    def sync_read(self, register, **kwargs):
        self.record("positions", register, kwargs.get("normalize", True))
        return {m: 2000 if kwargs.get("normalize") is False else 0.0 for m in common.MOTORS}

    def enable_torque(self):
        self.record("enable")

    def disconnect(self, **kwargs):
        self.record("disconnect", kwargs.get("disable_torque"))
        self.is_connected = False

    def closePort(self):
        self.calls.append(("close",))
        self.is_connected = False


class FakeDevice:
    def __init__(self, bus=None, calibrated=True, token=None):
        self.bus = bus or FakeBus()
        self.is_calibrated = calibrated
        self.token = token
        self.actions = []

    def configure(self):
        self.bus.disable_torque()

    def get_action(self):
        if self.token:
            self.token.request()
        return {m + ".pos": 0.0 for m in common.MOTORS}

    def get_observation(self):
        return {m + ".pos": 0.0 for m in common.MOTORS}

    def send_action(self, action):
        self.actions.append(action)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.token = runner.StopToken()
        limit_patch = patch.object(runner, "read_limit", return_value=None)
        limit_patch.start()
        self.addCleanup(limit_patch.stop)

    def test_goal_acknowledged_before_enable(self):
        bus = FakeBus()
        runner.configure_follower(bus, self.token)
        self.assertEqual(bus.calls[0][0], "disable")
        self.assertEqual(bus.calls[-1][0], "enable")
        goals = [c for c in bus.calls if c[:2] == ("write", "Goal_Position")]
        self.assertEqual(len(goals), 6)
        self.assertTrue(all(c[3] == 2000 and c[4] is False for c in goals))
        self.assertEqual(len([c for c in bus.calls if c[:2] == ("read", "Goal_Position")]), 6)

    def test_failures_never_enable(self):
        for failure in ("disable", "configure", "write", "positions", "read"):
            with self.subTest(failure=failure):
                bus = FakeBus(fail=failure)
                with self.assertRaises(RuntimeError):
                    runner.configure_follower(bus, self.token)
                self.assertNotIn("enable", [c[0] for c in bus.calls])

    def test_stop_before_enable(self):
        bus = FakeBus()
        original_read = bus.read
        def read(*args, **kwargs):
            value = original_read(*args, **kwargs)
            self.token.request()
            return value
        bus.read = read
        with self.assertRaises(runner.StopRequested):
            runner.configure_follower(bus, self.token)
        self.assertNotIn("enable", [c[0] for c in bus.calls])

    def test_initial_pose_mismatch_rejected(self):
        a = {m: 0.0 for m in common.MOTORS}
        b = dict(a, shoulder_lift=50.0)
        with self.assertRaisesRegex(RuntimeError, "시작 자세"):
            runner.check_initial_pose(a, b, CFG)

    def test_invalid_position_rejected(self):
        a = {m: 0.0 for m in common.MOTORS}
        for value in (float("nan"), float("inf"), None, True):
            with self.subTest(value=value):
                with self.assertRaises(RuntimeError):
                    runner.validate_positions(dict(a, gripper=value), common.MOTORS)

    def test_partial_connect_cleanup(self):
        leader = FakeDevice()
        follower = FakeDevice(FakeBus(fail="connect"))
        with self.assertRaisesRegex(RuntimeError, "injected connect"):
            runner.run_hardware(CFG, self.token, lambda _: (leader, follower))
        for device in (leader, follower):
            self.assertFalse(device.bus.is_connected)
            self.assertIn(("disconnect", True), device.bus.calls)

    def test_calibration_mismatch_no_configuration(self):
        leader = FakeDevice(calibrated=False)
        follower = FakeDevice()
        with self.assertRaisesRegex(RuntimeError, "보정값"):
            runner.run_hardware(CFG, self.token, lambda _: (leader, follower))
        self.assertFalse(follower.bus.is_connected)
        self.assertNotIn("enable", [c[0] for c in leader.bus.calls])

    def test_stop_after_action_read_prevents_send(self):
        leader = FakeDevice(token=self.token)
        follower = FakeDevice()
        mode_module = types.SimpleNamespace(OperatingMode=types.SimpleNamespace(POSITION=types.SimpleNamespace(value=0)))
        with patch.dict(sys.modules, {"lerobot.motors.feetech": mode_module}):
            runner.run_hardware(CFG, self.token, lambda _: (leader, follower))
        self.assertEqual(follower.actions, [])
        self.assertFalse(follower.bus.is_connected)

    @unittest.skipUnless(os.name == "posix", "60 Hz timing is verified on Jetson Linux")
    def test_restored_loop_60hz_and_one_feedback_read_per_command(self):
        leader, follower = FakeDevice(), FakeDevice()
        reports = []
        observations = []
        def observe():
            observations.append(time.perf_counter())
            return {m + ".pos": 0.0 for m in common.MOTORS}
        follower.get_observation = observe
        def report(event, **values):
            reports.append((event, values))
            self.token.request()
        with self.assertRaises(runner.StopRequested):
            runner.teleop_loop(CFG, self.token, leader, follower, report)
        self.assertEqual(len(follower.actions), len(observations))
        self.assertEqual(reports[0][0], "stats")
        sample = reports[0][1]
        self.assertEqual(sample["target_hz"], 60)
        self.assertGreater(sample["hz"], 50)
        self.assertLess(sample["hz"], 65)
        self.assertIsNone(CFG["max_relative_target"])

    def test_slow_io_is_reported_as_actual_lower_hz(self):
        leader, follower = FakeDevice(), FakeDevice()
        reports = []
        def observe():
            time.sleep(0.03)
            return {m + ".pos": 0.0 for m in common.MOTORS}
        follower.get_observation = observe
        def report(event, **values):
            reports.append(values)
            self.token.request()
        with self.assertRaises(runner.StopRequested):
            runner.teleop_loop(CFG, self.token, leader, follower, report)
        sample = reports[0]
        self.assertEqual(sample["target_hz"], 60)
        self.assertGreater(sample["hz"], 20)
        self.assertLess(sample["hz"], 40)
        self.assertGreater(sample["overruns"], 0)
        self.assertGreater(sample["work_ms"], 29)
        self.assertEqual(sample["max_joint_error_deg"], 0)

    @unittest.skipUnless(os.name == "posix", "Jetson configuration paths")
    def test_config_accepts_original_unrestricted_target(self):
        cfg = common.load_config()
        self.assertEqual(cfg["fps"], 60)
        self.assertIsNone(cfg["max_relative_target"])

    def test_cleanup_failure_is_not_success(self):
        bus = FakeBus(fail="disconnect")
        bus.is_connected = True
        with self.assertRaisesRegex(RuntimeError, "전원을 차단"):
            runner.cleanup(None, FakeDevice(bus))
        self.assertFalse(bus.is_connected)

    @unittest.skipUnless(os.name == "posix", "Linux file locks")
    def test_duplicate_runner_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "runner.lock"
            with runner.acquire_lock(path):
                with self.assertRaisesRegex(RuntimeError, "이미"):
                    runner.acquire_lock(path)

    def test_preflight_never_constructs_robot(self):
        with patch.object(runner, "make_hardware", side_effect=AssertionError("hardware accessed")):
            result = common.preflight(CFG)
        self.assertIn("checks", result)

    @unittest.skipUnless(os.name == "posix", "select on pipe")
    def test_watchdog_eof_stops(self):
        read_fd, write_fd = os.pipe()
        os.close(write_fd)
        with os.fdopen(read_fd, "rb") as stream:
            runner.monitor_controller(self.token, 0.4, None, stream)
        self.assertTrue(self.token.event.is_set())

    @unittest.skipUnless(os.name == "posix", "select on pipe")
    def test_watchdog_expiry_stops(self):
        read_fd, write_fd = os.pipe()
        try:
            with os.fdopen(read_fd, "rb") as stream:
                before = time.monotonic()
                runner.monitor_controller(self.token, 0.25, None, stream)
                self.assertLess(time.monotonic() - before, 1)
        finally:
            os.close(write_fd)
        self.assertTrue(self.token.event.is_set())


@unittest.skipUnless(os.name == "posix", "Linux supervisor integration")
class SupervisorTests(unittest.TestCase):
    def spawn(self):
        return subprocess.Popen([sys.executable, "-u", str(common.ROOT / "runner.py"), "--run", "--simulate", "--parent-pid", str(os.getpid())],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_simulated_start_stop_and_duplicate(self):
        child = self.spawn()
        try:
            child.stdin.write("ping\n")
            child.stdin.flush()
            time.sleep(0.7)
            duplicate = self.spawn()
            output2, _ = duplicate.communicate("ping\n", timeout=5)
            self.assertNotEqual(duplicate.returncode, 0)
            self.assertIn("이미", output2)
            output, errors = child.communicate("stop\n", timeout=5)
            self.assertEqual(child.returncode, 0, errors)
            self.assertIn('"state": "running"', output)
            self.assertIn('"state": "stopped"', output)
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)

    def test_no_heartbeat_stops_without_motor_import(self):
        child = self.spawn()
        try:
            child.stdin.close()
            child.stdin = None
            output, errors = child.communicate(timeout=5)
            self.assertEqual(child.returncode, 0, errors)
            self.assertNotIn('"state": "running"', output)
            self.assertIn('"state": "stopped"', output)
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
