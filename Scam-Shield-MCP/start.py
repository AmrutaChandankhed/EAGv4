"""
start.py - start both Scam Shield servers with one command, and stop both with Ctrl+C.

    python start.py

  server.py    -> http://127.0.0.1:8000/mcp   (official MCP SDK: checks and the case file)
  ui_server.py -> http://127.0.0.1:8001/mcp   (FastMCP + Prefab: the dashboard)
                  http://127.0.0.1:8001/dashboard

Then, in a second terminal:   python agent.py samples/scam_sbi.txt
"""

import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
SERVERS = [("server.py", 8000), ("ui_server.py", 8001)]
STARTUP_SECONDS = 20


def port_in_use(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def stop(processes: list) -> None:
    for process in processes:
        if process.poll() is None:
            process.terminate()
    for process in processes:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)   # show each line at once, also when the output goes to a file
    busy =[port for _, port in SERVERS if port_in_use(port)]
    if busy:
        sys.exit(f"Port {', '.join(map(str, busy))} is already in use. Is Scam Shield already running? "
                 "Stop it (Ctrl+C in its terminal) and try again.")

    processes = [subprocess.Popen([sys.executable, str(HERE / script)], cwd=HERE) for script, _ in SERVERS]
    try:
        deadline = time.time() + STARTUP_SECONDS
        while not all(port_in_use(port) for _, port in SERVERS):
            crashed = [script for (script, _), process in zip(SERVERS, processes) if process.poll() is not None]
            if crashed:
                raise RuntimeError(f"{', '.join(crashed)} stopped while starting. Read the error above.")
            if time.time() > deadline:
                raise RuntimeError(f"The servers did not start within {STARTUP_SECONDS} seconds.")
            time.sleep(0.3)

        print("\n✅ Scam Shield is running")
        print("   Case server : http://127.0.0.1:8000/mcp")
        print("   UI server   : http://127.0.0.1:8001/mcp")
        print("   Dashboard   : http://127.0.0.1:8001/dashboard")
        print("   Next, in another terminal:  python agent.py samples/scam_sbi.txt")
        print("   Press Ctrl+C to stop both.\n")

        while all(process.poll() is None for process in processes):   # if one server dies, stop the other too
            time.sleep(0.5)
        print("One server stopped, so the other one is stopped too.")
    except KeyboardInterrupt:
        print("\nStopping...")
    except RuntimeError as error:
        print(f"\n❌ {error}")
    finally:
        stop(processes)


if __name__ == "__main__":
    main()
