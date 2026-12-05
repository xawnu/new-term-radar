"""Run with pytest locally; RUN_DOCKER_TESTS=1 additionally tests Linux PID 1."""
import concurrent.futures
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[2]


def wait_health(url):
    for _ in range(100):
        try:
            with urllib.request.urlopen(url + "/health", timeout=1) as r:
                if r.read() == b"ok":
                    return
        except OSError:
            time.sleep(.1)
    raise AssertionError("server did not become ready")


def test_sigterm_drains_active_response(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    marker = tmp_path / "started"
    code = f"""
import sys, time
sys.path.insert(0, {str(ROOT / 'cloudflare')!r})
import server
from pathlib import Path
class Slow(server.Handler):
    def do_POST(self):
        Path({str(marker)!r}).touch()
        time.sleep(1)
        self._send(200, b'state-response-complete', 'text/plain')
server.serve(('127.0.0.1', {port}), Slow)
"""
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
    url = f"http://127.0.0.1:{port}"
    try:
        wait_health(url)
        def request():
            with urllib.request.urlopen(url + "/run", data=b"", timeout=5) as r:
                return r.read()
        with concurrent.futures.ThreadPoolExecutor() as pool:
            result = pool.submit(request)
            for _ in range(100):
                if marker.exists():
                    break
                time.sleep(.01)
            assert marker.exists()
            proc.send_signal(signal.SIGTERM)
            assert result.result() == b"state-response-complete"
        assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


@pytest.mark.skipif(os.getenv("RUN_DOCKER_TESTS") != "1", reason="requires Docker/Linux")
@pytest.mark.parametrize("ignore_term", [True, False])
def test_linux_pid1_sigterm(ignore_term):
    # Reproduce the original missing handler, then exercise the actual fixed server.
    code = "import sys; sys.path.insert(0, '/src/cloudflare'); import server; "
    if ignore_term:
        code += "server.signal.signal = lambda *args: None; "
    code += "server.serve()"
    cid = subprocess.check_output(["docker", "run", "-d", "--rm", "-v", f"{ROOT}:/src:ro", "python:3.12-slim", "python", "-c", code], text=True).strip()
    try:
        for _ in range(30):
            ready = subprocess.run(["docker", "exec", cid, "python", "-c", "import urllib.request; assert urllib.request.urlopen('http://localhost:8080/health').read()==b'ok'"], capture_output=True)
            if ready.returncode == 0:
                break
            time.sleep(.2)
        assert ready.returncode == 0
        subprocess.run(["docker", "kill", "--signal=TERM", cid], check=True, capture_output=True)
        if ignore_term:
            time.sleep(1)
            assert subprocess.check_output(["docker", "inspect", "-f", "{{.State.Running}}", cid], text=True).strip() == "true"
        else:
            result = subprocess.run(["docker", "wait", cid], capture_output=True, text=True, timeout=10)
            # --rm may remove it before wait attaches; absence also confirms exit.
            if result.returncode == 0:
                assert result.stdout.strip() == "0"
            else:
                assert "No such container" in result.stderr
    finally:
        subprocess.run(["docker", "rm", "-f", cid], capture_output=True)
