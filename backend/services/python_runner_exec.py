"""Run one bounded Docker Python container and cap captured output."""

from __future__ import annotations

import subprocess
import threading
import time
import uuid


def run_container(code: bytes | str, image: str, timeout: float = 8.0) -> dict:
    if isinstance(code, str):
        code = code.encode("utf-8")
    name = f"nyvexa-python-{uuid.uuid4().hex}"
    command = [
        "docker", "run", "--rm", "--pull=never", "-i", "--name", name,
        "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=64", "--memory=128m",
        "--cpus=1", "--user=65534:65534",
        "--tmpfs=/tmp:rw,noexec,nosuid,size=16m", image, "python", "-I", "-",
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    captured = {"stdout": bytearray(), "stderr": bytearray()}
    output_limit = threading.Event()
    deadline = time.monotonic() + timeout

    def drain(pipe, key):
        while True:
            chunk = pipe.read(1024)
            if not chunk:
                return
            remaining = max(0, 6000 - len(captured[key]))
            captured[key].extend(chunk[:remaining])
            if len(chunk) > remaining:
                output_limit.set()

    readers = [
        threading.Thread(target=drain, args=(process.stdout, "stdout"), daemon=True),
        threading.Thread(target=drain, args=(process.stderr, "stderr"), daemon=True),
    ]
    for reader in readers:
        reader.start()
    timed_out = False

    def remove_container():
        try:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass

    try:
        process.stdin.write(code)
        process.stdin.close()
        while process.poll() is None:
            if output_limit.is_set():
                remove_container()
                break
            if time.monotonic() >= deadline:
                timed_out = True
                remove_container()
                break
            time.sleep(0.02)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
    finally:
        for reader in readers:
            reader.join(timeout=2)
        for pipe in (process.stdout, process.stderr):
            if pipe:
                pipe.close()
    if output_limit.is_set():
        return {"error": "Container output exceeded 6000 bytes per stream",
                "stdout": captured["stdout"].decode("utf-8", "replace"),
                "stderr": captured["stderr"].decode("utf-8", "replace"),
                "returncode": process.returncode}
    if timed_out:
        return {"error": "Container execution timed out"}
    return {"stdout": captured["stdout"].decode("utf-8", "replace"),
            "stderr": captured["stderr"].decode("utf-8", "replace"),
            "returncode": process.returncode}
