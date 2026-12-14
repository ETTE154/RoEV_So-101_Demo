"""GTK integration test. Always uses simulation; never connects to motor ports."""
from argparse import Namespace
import time
import traceback

import app
from app import DemoWindow, GLib, Gtk

args = Namespace(simulate=True, smoke_test=False, screenshot=None)
window = DemoWindow(args)
window.show_all()
phase = 0
started = time.monotonic()
failure = []
ran_first = False
ran_second = False


def tick():
    global phase, ran_first, ran_second
    try:
        assert time.monotonic() - started < 20, "GUI test timed out"
        if phase == 0 and window.ready:
            assert not window.start_button.get_sensitive(), "start requires operator confirmation"
            window.confirm.set_active(True)
            assert window.start_button.get_sensitive()
            # A missing executable must show an error and clear confirmation.
            python_path = window.cfg["python"]
            window.cfg["python"] = "/nonexistent-so101-test-python"
            window.start()
            assert window.process is None and window.last_outcome == "error"
            assert not window.confirm.get_active()
            window.cfg["python"] = python_path
            window.confirm.set_active(True)
            window.start()
            assert window.process is not None
            assert not window.start_button.get_sensitive()
            phase = 1
        elif phase == 1 and window.badge.get_text() == "시연 중":
            if "60.0 / 60 Hz" not in window.frequency.get_text():
                return True
            assert window.frequency.get_text() == "60.0 / 60 Hz"
            assert window.last_stats_log > 0, "measured Hz must be saved to the log"
            ran_first = True
            assert window.stop_button.get_sensitive()
            window.request_stop()
            phase = 2
        elif phase == 2 and window.process is None:
            assert window.last_outcome == "stopped", window.last_error
            assert not window.confirm.get_active()
            phase = 3
        elif phase == 3 and window.ready:
            window.confirm.set_active(True)
            window.start()
            phase = 4
        elif phase == 4 and window.badge.get_text() == "시연 중":
            ran_second = True
            assert window.on_close() is True
            assert window.process is not None, "close must wait for runner cleanup"
            phase = 5
    except Exception:
        failure.append(traceback.format_exc())
        if window.process is not None:
            window.request_stop()
        else:
            window.destroy()
        return False
    return True


GLib.timeout_add(100, tick)
Gtk.main()
if failure:
    raise AssertionError("\n".join(failure))
assert phase == 5 and ran_first and ran_second
assert window.process is None
print("GUI integration passed: prerequisite confirmation, spawn error, simulated start, stop, restart, close cleanup.")
