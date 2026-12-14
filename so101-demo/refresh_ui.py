"""Refresh the idle UI while holding the runner lock; never starts hardware."""
import os
from pathlib import Path
import signal
import sys
import time

from common import ROOT, preflight, load_config
from runner import acquire_lock

with acquire_lock():
    result = preflight(load_config())
    if not result["ok"]:
        raise RuntimeError("기기 사용 중이거나 점검이 필요하여 화면 재시작을 보류합니다: " + str(result))
    matches = []
    for path in Path("/proc").iterdir():
        if not path.name.isdigit() or int(path.name) == os.getpid():
            continue
        try:
            command = (path / "cmdline").read_bytes().split(b"\x00")
            if str(ROOT / "app.py").encode() in command:
                matches.append(int(path.name))
        except (OSError, PermissionError):
            pass
    for pid in matches:
        os.kill(pid, signal.SIGTERM)
    for _ in range(30):
        remaining = [pid for pid in matches if Path(f"/proc/{pid}").exists()
                     and (Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].split()[0] != "Z")]
        if not remaining:
            print("Idle UI closed for update.")
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("기존 화면이 종료되지 않아 업데이트 검증을 중단합니다.")
