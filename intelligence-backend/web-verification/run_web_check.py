"""Supervise the short-lived public HTTPS test route and its isolated origin."""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path


def main():
    directory = Path(__file__).resolve().parent
    run_id = uuid.uuid4().hex
    binary_name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    cloud_config = directory / "quick-tunnel.yml"
    cloud_config.write_text("{}\n", encoding="utf-8")
    origin_local = "http://127.0.0.1:8521"
    tunnel = subprocess.Popen(
        [
            str(directory / binary_name), "tunnel", "--config", str(cloud_config),
            "--no-autoupdate", "--protocol", os.environ.get("FREEDIUM_WEB_DEMO_TUNNEL_PROTOCOL", "http2"),
            "--url", origin_local,
        ],
        cwd=directory,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        env={name: value for name, value in os.environ.items() if not name.startswith(("TUNNEL_", "CLOUDFLARED_"))},
    )
    service = None
    active = directory / "active-run.json"
    received = queue.Queue()

    def collect():
        with (directory / "quick-tunnel.log").open("w", encoding="utf-8") as log:
            for line in tunnel.stdout:
                log.write(line)
                log.flush()
                received.put(line)
            received.put(None)

    threading.Thread(target=collect, daemon=True).start()
    try:
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            try:
                line = received.get(timeout=max(0.1, deadline - time.monotonic()))
            except queue.Empty as error:
                raise RuntimeError("HTTPS tunnel did not report a hostname.") from error
            if line is None:
                raise RuntimeError("The HTTPS tunnel stopped before reporting a hostname.")
            match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if match:
                origin = match.group()
                break
        else:
            raise RuntimeError("No demo tunnel hostname was reported.")

        with (directory / "web-demo.log").open("w", encoding="utf-8") as log:
            service = subprocess.Popen(
                [sys.executable, str(directory / "serve_web_demo.py")], cwd=directory,
                env={**os.environ, "FREEDIUM_WEB_DEMO_ORIGIN": origin, "FREEDIUM_WEB_DEMO_RUN": run_id},
                stdout=log, stderr=subprocess.STDOUT,
            )
            info = {"origin": origin, "run_id": run_id}
            active.write_text(json.dumps(info), encoding="utf-8")
            print(json.dumps(info), flush=True)
            for _ in range(900):
                if service.poll() is not None or tunnel.poll() is not None:
                    raise RuntimeError("A component of the web validation stopped unexpectedly.")
                if (directory / f"stop-{run_id}").exists():
                    break
                time.sleep(2)
    finally:
        for process in (tunnel, service):
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
        active.unlink(missing_ok=True)
        (directory / f"approve-{run_id}.txt").unlink(missing_ok=True)
        (directory / f"stop-{run_id}").unlink(missing_ok=True)
        print("Temporary HTTPS service closed.", flush=True)


if __name__ == "__main__":
    main()
