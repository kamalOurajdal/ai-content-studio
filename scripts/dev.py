"""Run both local services; terminate the sibling process when either exits."""

import os
import signal
import subprocess
import sys
import time

processes = []
stopping = False


def stop(*_):
    global stopping
    stopping = True


for sig in (signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, stop)
try:
    for args in [
        [
            "-m",
            "uvicorn",
            "studio.api:app",
            "--host",
            "127.0.0.1",
            "--port",
            os.getenv("STUDIO_PORT", "8000"),
            "--no-access-log",
        ],
        ["-m", "studio.worker"],
    ]:
        processes.append(subprocess.Popen([sys.executable, *args], start_new_session=True))
    while not stopping and all(x.poll() is None for x in processes):
        time.sleep(0.3)
finally:
    for p in processes:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGTERM)
    for p in processes:
        p.wait()
if not stopping:
    raise SystemExit(next((p.returncode for p in processes if p.returncode and p.returncode > 0), 1))
