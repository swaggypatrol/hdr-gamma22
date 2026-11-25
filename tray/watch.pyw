"""The logon task waits for the tray. A clean exit ends the task."""
import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

MAX_RESTARTS = 3
RETRY_SECONDS = 5


def maintenance_active():
    # Install/uninstall holds this named event while draining the two processes.
    # Windows removes it when its last handle closes, even if the script is interrupted.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenEventW.restype = wintypes.HANDLE
    handle = kernel.OpenEventW(0x00100000, False, "Local\\HdrGamma22TrayMaintenance")
    if handle:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        return True
    if ctypes.get_last_error() != 2:  # ERROR_FILE_NOT_FOUND
        raise ctypes.WinError(ctypes.get_last_error())
    return False


def main():
    command = [sys.executable, str(Path(__file__).with_name("tray.py"))]
    for attempt in range(MAX_RESTARTS + 1):
        if maintenance_active():
            return 0
        result = subprocess.run(command).returncode
        if result == 0:
            return 0
        if attempt == MAX_RESTARTS:
            action = f"restart limit reached ({attempt}/{MAX_RESTARTS})"
        else:
            action = f"restart {attempt + 1}/{MAX_RESTARTS} scheduled in {RETRY_SECONDS}s"
        try:
            with Path(__file__).with_name("edge-gamma22.log").open("a", encoding="utf-8") as log:
                stamp = time.strftime("%Y-%m-%d %H:%M:%S")
                log.write(f"{stamp} watch: tray exit code {result}, {action}\n")
        except OSError:
            pass  # a locked log must not prevent recovery
        if attempt == MAX_RESTARTS:
            return result
        time.sleep(RETRY_SECONDS)


if __name__ == "__main__":
    sys.exit(main())
