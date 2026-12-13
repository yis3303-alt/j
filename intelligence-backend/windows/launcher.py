"""Current-user Windows launcher. Only 'install' creates a login shortcut."""

import argparse
import json
import os
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PYTHON = Path(sys.executable).with_name("python.exe")
PYTHONW = PYTHON.with_name("pythonw.exe")
PORTS = {"dashboard": 3000, "http": 8001}
ROLES = (*PORTS, "worker")

# Return only role names, PIDs and a path comparison. Command lines and
# credentials of this or other processes never go to stdout.
SNAPSHOT = r"""
$processes = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'"
$services = foreach ($p in $processes) {
    $role = switch -Regex ($p.CommandLine) {
        '\s-m\s+app\.worker(?:\s|$)' { 'worker' }
        '\s-m\s+app\.mcp_server\s+--local\s*$' { 'http' }
        '\sserve_dashboard\.py\s*$|[\\/]windows[\\/]panel\.py"?\s+--build\s+' { 'dashboard' }
    }
    if ($role) {
        @{ role=$role; pid=$p.ProcessId; parent=$p.ParentProcessId; owned=($p.ExecutablePath -eq $env:FD_PYTHON) }
    }
}
$filter = '(LocalPort=3000 OR LocalPort=8001) AND State=2'
$tcp = Get-CimInstance -Namespace root/StandardCimv2 -ClassName MSFT_NetTCPConnection -Filter $filter
$ports = foreach ($listener in $tcp) {
    @{ port=$listener.LocalPort; address=$listener.LocalAddress; pid=$listener.OwningProcess }
}
@{ processes=@($services); listeners=@($ports) } | ConvertTo-Json -Compress -Depth 3
"""

SHORTCUT = r"""
$path = Join-Path ([Environment]::GetFolderPath('Startup')) 'Freedium Intelligence.lnk'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($path)
$exists = Test-Path -LiteralPath $path
$marker = 'Freedium Intelligence local services v1'
if ($exists -and ($link.Description -ne $marker -or $link.WorkingDirectory -ne $env:FD_HOME)) {
    throw 'Unmanaged shortcut'
}
if ($env:FD_ACTION -eq 'install') {
    $link.TargetPath = $env:FD_TARGET
    $link.Arguments = $env:FD_ARGS
    $link.WorkingDirectory = $env:FD_HOME
    $link.Description = $marker
    $link.Save()
    $saved = $shell.CreateShortcut($path)
    if ($saved.TargetPath -ne $env:FD_TARGET -or $saved.Arguments -cne $env:FD_ARGS) {
        throw 'Could not verify shortcut'
    }
} elseif ($env:FD_ACTION -eq 'uninstall' -and $exists) {
    Remove-Item -LiteralPath $path -ErrorAction Stop
}
if (Test-Path -LiteralPath $path) { 'registered' } else { 'absent' }
"""


def powershell(script, **values):
    exe = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    result = subprocess.run(
        [
            exe,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$ErrorActionPreference='Stop';" + script,
        ],
        env={**os.environ, **values},
        check=False,
        capture_output=True,
        timeout=60,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise RuntimeError(
            "Windows check failed. Check permissions and shortcut ownership."
        )
    return result.stdout.decode("ascii").strip()


def classify(snapshot, saved_pids):
    """Treat a Windows venv shim and its one same-role child as one service."""
    running = {}
    for role in ROLES:
        group = [p for p in snapshot["processes"] if p["role"] == role]
        pids = {p["pid"] for p in group}
        roots = [p for p in group if p["parent"] not in pids]
        if group:
            if len(roots) != 1 or len(group) > 2 or sum(p["owned"] for p in group) > 1:
                raise RuntimeError(f"Multiple {role} processes.")
            root = roots[0]
            if not root["owned"] or root["pid"] != saved_pids.get(role):
                raise RuntimeError(
                    f"Unrecognized {role} process. Verify the PID file and venv."
                )
            running[role] = root["pid"]
        if role in PORTS:
            listeners = [s for s in snapshot["listeners"] if s["port"] == PORTS[role]]
            if len(listeners) != (1 if group else 0) or any(
                s["address"] != "127.0.0.1" or s["pid"] not in pids for s in listeners
            ):
                raise RuntimeError(
                    f"Port {PORTS[role]} is busy, exposed, or not ready."
                )
    return running


def probe(role):
    conn = HTTPConnection("127.0.0.1", PORTS[role], timeout=4)
    try:
        conn.request(
            "GET", "/api/intelligence/status" if role == "dashboard" else "/mcp"
        )
        response = conn.getresponse()
        if role == "dashboard":
            return (
                response.status == 200
                and json.loads(response.read())["demo_mode"] is False
            )
        return response.status == 401
    finally:
        conn.close()


def inspect(state):
    snapshot = json.loads(powershell(SNAPSHOT, FD_PYTHON=str(PYTHON)))
    saved = {}
    for role in ROLES:
        pid = state / f"{role}.pid"
        if pid.exists():
            saved[role] = int(pid.read_text(encoding="utf-8-sig").strip())
    running = classify(snapshot, saved)
    for role in PORTS:
        if role in running and not probe(role):
            raise RuntimeError(f"{role} health check failed.")
    return running


def start_missing(state, build, running):
    commands = {
        "dashboard": [str(BACKEND / "windows/panel.py"), "--build", str(build)],
        "http": ["-m", "app.mcp_server", "--local"],
        "worker": ["-m", "app.worker"],
    }
    for role, command in commands.items():
        if role in running:
            continue
        process = subprocess.Popen(
            [str(PYTHON), *command],
            cwd=BACKEND,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        (state / f"{role}.pid").write_text(str(process.pid), encoding="ascii")
        for _ in range(45):
            time.sleep(1)
            if process.poll() is not None:
                raise RuntimeError(f"{role} exited during startup.")
            if role == "worker":
                break
            try:
                if probe(role):
                    break
            except OSError:
                continue
        else:
            raise RuntimeError(f"{role} failed to become ready.")
    return inspect(state)


def launch(state, build):
    import msvcrt

    # Serialize concurrent login and manual invocations across Windows sessions.
    with (state / "launcher.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        return start_missing(state, build, inspect(state))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "start", "install", "uninstall"))
    parser.add_argument(
        "--state-dir",
        type=Path,
        help="Existing directory for the three service PID files",
    )
    parser.add_argument("--build", type=Path, default=BACKEND.parent / "website/build")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("This launcher needs Windows.")
    if args.action == "uninstall":
        print(powershell(SHORTCUT, FD_ACTION="uninstall", FD_HOME=str(BACKEND)))
        return
    if not args.state_dir or not args.state_dir.is_dir():
        parser.error("Provide an existing --state-dir.")
    state, build = args.state_dir.resolve(), args.build.resolve()
    if not all(
        p.is_file() for p in (PYTHON, PYTHONW, build / "index.html", BACKEND / ".env")
    ):
        raise RuntimeError("Missing Python, frontend build, or local .env.")
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    from app.config import settings

    if settings.demo_mode or not settings.mcp_bearer_token:
        raise RuntimeError("Live mode and an MCP token are required.")
    running = launch(state, build) if args.action == "start" else inspect(state)
    if args.action != "check" and len(running) != len(ROLES):
        raise RuntimeError("All services must be running before registration.")

    def local_path(path):
        return (
            os.path.relpath(path, BACKEND) if path.drive == BACKEND.drive else str(path)
        )

    launch_args = subprocess.list2cmdline(
        [
            "-B",
            "windows/launcher.py",
            "start",
            "--state-dir",
            local_path(state),
            "--build",
            local_path(build),
        ]
    )
    status = powershell(
        SHORTCUT,
        FD_ACTION=args.action,
        FD_HOME=str(BACKEND),
        FD_TARGET=str(PYTHONW),
        FD_ARGS=launch_args,
    )
    print(
        json.dumps(
            {
                "login_shortcut": status,
                "running": running,
                "missing": sorted(set(ROLES) - running.keys()),
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        # Configuration errors can include secret input values.
        print(f"Launcher failed ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(1)
