"""Restart a real service process using the local SQLite journal adapter."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from test_service import event, payment, RULES


def main():
    with tempfile.TemporaryDirectory() as folder:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(os.environ, PORT=str(port), DATABASE_URL="sqlite:///" + str(Path(folder) / "events.db"))
        base = f"http://127.0.0.1:{port}"
        def start():
            process = subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("server.py"))],
                                       env=env, stderr=subprocess.DEVNULL)
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Server exited during recovery")
                try:
                    with urlopen(base + "/health", timeout=1) as response:
                        if json.load(response) == {"status":"ok"}:
                            return process
                except URLError:
                    time.sleep(.05)
            process.kill()
            process.wait()
            raise RuntimeError("Readiness timeout")

        def send(data):
            req = Request(base + "/decide", json.dumps(data).encode(), {"Content-Type":"application/json"})
            try:
                response = urlopen(req, timeout=5)
            except HTTPError as err:
                response = err
            with response:
                return response.status, json.load(response)

        config = dict(night_start="2026-12-10T22:00:00+06:00",night_end="2026-12-11T04:00:00+06:00",
                      hold_capacity_per_hour=1,gap_timeout_ms=50,
                      accounts=[dict(account_id="A",customer_id="C",balance=100)],rules=RULES)
        process = start()
        try:
            assert send(event(1,"SESSION_START",config=config))[0] == 200
            first = send(payment(3))
            assert first[1]["balance_after"] == 90
            process.kill()
            process.wait()
            process = start()
            assert send(payment(3)) == first
            assert send(payment(2)) == (409,{"error":"STALE_SEQ"})
            assert send(payment(3,11)) == (409,{"error":"PAYLOAD_MISMATCH"})
            assert send(payment(4))[1]["balance_after"] == 80
        finally:
            process.kill()
            process.wait()
    print("PASS: HTTP process restart, duplicate, skipped slot, conflict and continued balance")


if __name__ == "__main__":
    main()
