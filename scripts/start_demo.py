"""Get the synthetic IndoFlow demo ready to present or record, with one command.

    .venv\\Scripts\\python.exe scripts\\start_demo.py

It builds the frontend when its sources changed, starts the API on a NEW temporary
SQLite database, loads the compact synthetic profile, serves the built frontend with
"vite preview" and prints the address. Press Ctrl+C to stop both servers and delete
the temporary database. Run it again for a fresh demo; it never opens an existing
database and stops only the processes it started.

Every solve uses the repeatable search, so each run shows the same plans unless a very busy
computer reaches the search's safety stop. The app says so when that happens.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
VITE = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
HOST = "127.0.0.1"
BUILD_INPUTS = ("index.html", "package.json", "package-lock.json", "vite.config.ts",
                "tsconfig.json", "tsconfig.app.json", "tsconfig.node.json")


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex((HOST, port)) == 0:
            return False
    with socket.socket() as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def api_python() -> str:
    """The project's own environment when it exists, otherwise the Python running this script."""
    for candidate in (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "bin" / "python"):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def demo_environment(database: Path, api_url: str) -> dict[str, str]:
    # Settings from the presenter's own shell (tokens, feeds, solver limits, a real database) must not leak in.
    env = {name: value for name, value in os.environ.items()
           if not name.upper().startswith(("INDOFLOW_", "VITE_")) and name.upper() != "DATABASE_URL"}
    env.update(
        APP_ENV="development",
        DATABASE_URL=f"sqlite+aiosqlite:///{database.as_posix()}",
        ENABLE_DEMO_SEED="true",
        INDOFLOW_API_URL=api_url,
        INDOFLOW_DETERMINISTIC_SEARCH="true",
        INDOFLOW_SOLVE_DEADLINE_SECONDS="120",
    )
    return env


def build_is_current() -> bool:
    built = FRONTEND / "dist" / "index.html"
    if not built.is_file():
        return False
    sources = [FRONTEND / name for name in BUILD_INPUTS]
    for folder in ("src", "public"):
        sources += [path for path in (FRONTEND / folder).rglob("*") if path.is_file()]
    return all(path.stat().st_mtime <= built.stat().st_mtime for path in sources if path.exists())


def build(env: dict[str, str]) -> None:
    # Python 3.12.0 finds npm's shell script first on Windows, which cannot be started directly.
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if npm is None:
        raise SystemExit("npm was not found. Install Node.js 20.19+ or 22.12+.")
    # Without input, Ctrl+C ends npm at once instead of asking "Terminate batch job (Y/N)?".
    if subprocess.run([npm, "run", "build"], cwd=FRONTEND, env=env, stdin=subprocess.DEVNULL).returncode:
        raise SystemExit("The frontend build failed. The messages above say why.")


def fetch(url: str, method: str = "GET", timeout: float = 5) -> bytes:
    # An empty proxy map keeps a company web proxy out of these local calls.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url, method=method), timeout=timeout) as response:
        return response.read()


def wait_for(url: str, process: subprocess.Popen, log: Path, seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            fetch(url)
            return
        except (urllib.error.URLError, OSError):
            time.sleep(0.25)
    raise SystemExit(f"No answer from {url}.\n{log.read_text(encoding='utf-8', errors='replace')[-3000:]}")


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=15)


def delete(folder: Path, seconds: float = 10) -> bool:
    """Windows can keep the database open for a moment after the API stops, so try again before giving up."""
    deadline = time.monotonic() + seconds
    while folder.exists() and time.monotonic() < deadline:
        shutil.rmtree(folder, ignore_errors=True)
        time.sleep(0.1)
    return not folder.exists()


def end_children_with_this_process() -> None:
    """Windows: if this window is closed or this process is ended by force, the servers end with it."""
    if os.name != "nt":
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    kernel.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION is 144 bytes (112 on 32-bit); LimitFlags is at byte 16.
    limits = ctypes.create_string_buffer(144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112)
    ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    job = kernel.CreateJobObjectW(None, None)  # Left open on purpose: Windows closes it when this process ends.
    if not (job and kernel.SetInformationJobObject(job, 9, limits, len(limits))
            and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        print("Note: stop the demo with Ctrl+C. Ending this process by force can leave its servers running.", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--web-port", type=int, default=4173)
    parser.add_argument("--rebuild", action="store_true", help="Build the frontend even if it looks current.")
    args = parser.parse_args()
    if args.api_port == args.web_port:
        parser.error("--api-port and --web-port must differ")
    for port, option in ((args.api_port, "--api-port"), (args.web_port, "--web-port")):
        if not port_is_free(port):
            raise SystemExit(f"Port {port} is already in use. Close the program that uses it, or choose another "
                             f"port with {option}. Nothing was started.")
    if not VITE.is_file():
        raise SystemExit("Frontend packages are missing. Run: cd frontend; npm ci")

    api_url, web_url = f"http://{HOST}:{args.api_port}", f"http://{HOST}:{args.web_port}"
    if shutil.which("node") is None:
        raise SystemExit("Node.js was not found. Install Node.js 20.19+ or 22.12+.")
    end_children_with_this_process()
    processes: list[subprocess.Popen] = []
    # delete() below removes the folder and says so when it cannot; this setting only prevents an error on exit.
    with tempfile.TemporaryDirectory(prefix="indoflow-demo-", ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary)
        env = demo_environment(folder / "demo.db", api_url)
        if args.rebuild or not build_is_current():
            print("Building the frontend...", flush=True)
            build(env)
        api_log, web_log = folder / "api.log", folder / "web.log"
        try:
            with api_log.open("w", encoding="utf-8") as api_out, web_log.open("w", encoding="utf-8") as web_out:
                print("Starting the API on a new temporary database...", flush=True)
                processes.append(subprocess.Popen(
                    [api_python(), "-m", "uvicorn", "main:app", "--host", HOST, "--port", str(args.api_port)],
                    cwd=ROOT, env=env, stdout=api_out, stderr=subprocess.STDOUT))
                wait_for(f"{api_url}/health", processes[-1], api_log)
                fetch(f"{api_url}/api/seed?only_safe=true&profile=compact", method="POST", timeout=60)
                processes.append(subprocess.Popen(
                    ["node", str(VITE), "preview", "--host", HOST, "--port", str(args.web_port), "--strictPort"],
                    cwd=FRONTEND, env=env, stdout=web_out, stderr=subprocess.STDOUT))
                wait_for(web_url, processes[-1], web_log)
                # Read through the web address, so this also proves the preview proxy.
                metadata = json.loads(fetch(f"{web_url}/api/factory/metadata"))
                if (metadata["dataset_type"], metadata["dataset_profile"]) != ("synthetic", "compact"):
                    raise SystemExit(f"Unexpected dataset, so the demo was stopped: {metadata}")
                print(f"\nThe demo is ready: {web_url}\n"
                      "Data: synthetic, compact profile. Search: repeatable.\n"
                      "Keep this window open. Press Ctrl+C here to stop the demo and delete its database.", flush=True)
                while all(process.poll() is None for process in processes):
                    time.sleep(0.5)
                raise SystemExit("A server stopped by itself.\n"
                                 + "\n".join(log.read_text(encoding="utf-8", errors="replace")[-1500:]
                                             for log in (api_log, web_log)))
        except KeyboardInterrupt:
            print("\nStopping the demo...", flush=True)
        finally:
            for process in reversed(processes):
                stop(process)
            deleted = delete(folder)
    print("The demo is stopped and its database is deleted." if deleted else
          f"The demo is stopped, but another program still uses its files. Delete this folder yourself: {folder}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit("\nStopped before the demo was ready. Nothing is running.") from None
