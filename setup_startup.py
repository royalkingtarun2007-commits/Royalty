"""
setup_startup.py — Reversible Windows Startup registration for ROYALTY.

Creates `launch_royalty.vbs` (runs `pythonw.exe royalty_service.py` silently
with no console window) and manages `ROYALTY.lnk` in the user's Windows
Startup folder (`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`).
"""

import os
import sys
import argparse
import subprocess

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VBS_PATH = os.path.join(BASE_DIR, "launch_royalty.vbs")
STOP_VBS_PATH = os.path.join(BASE_DIR, "stop_royalty.vbs")
SERVICE_PATH = os.path.join(BASE_DIR, "royalty_service.py")
STARTUP_DIR = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")),
    "Microsoft",
    "Windows",
    "Start Menu",
    "Programs",
    "Startup",
)
SHORTCUT_PATH = os.path.join(STARTUP_DIR, "ROYALTY.lnk")


def find_pythonw() -> str:
    """Locate pythonw.exe alongside the active Python interpreter."""
    exe_dir = os.path.dirname(sys.executable)
    candidate = os.path.join(exe_dir, "pythonw.exe")
    if os.path.exists(candidate):
        return candidate
    return sys.executable


def write_vbs_launcher() -> str:
    """Create/update the silent VBScript launcher for ROYALTY."""
    pythonw = find_pythonw()
    # Escape quotes for VBScript (`""`)
    cmd = f'""{pythonw}"" ""{SERVICE_PATH}""'
    vbs = (
        "' Silent launcher for ROYALTY Sovereign AI Service\n"
        'Set WshShell = CreateObject("WScript.Shell")\n'
        f'WshShell.CurrentDirectory = "{BASE_DIR}"\n'
        f'WshShell.Run "{cmd}", 0, False\n'
    )
    with open(VBS_PATH, "w", encoding="utf-8") as f:
        f.write(vbs)
    write_stop_vbs()
    return VBS_PATH


def write_stop_vbs() -> str:
    """Create/update a silent VBScript to turn OFF the ROYALTY background server anytime."""
    ps_cmd = (
        "powershell -NoProfile -WindowStyle Hidden -Command "
        "\"Get-CimInstance Win32_Process | Where-Object { "
        "$_.Name -match '^python' -and ($_.CommandLine -match 'royalty_service\\.py|web_app\\.py|wake_hud\\.py') "
        "} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }\""
    )
    vbs = (
        "' Silent stopper for ROYALTY Sovereign AI Service\n"
        'Set WshShell = CreateObject("WScript.Shell")\n'
        f'WshShell.Run "{ps_cmd.replace(chr(34), chr(34)*2)}", 0, True\n'
    )
    with open(STOP_VBS_PATH, "w", encoding="utf-8") as f:
        f.write(vbs)
    return STOP_VBS_PATH


def _create_shortcut(target_exe: str, arguments: str, shortcut_path: str, work_dir: str):
    os.makedirs(os.path.dirname(shortcut_path), exist_ok=True)
    try:
        import win32com.client  # type: ignore

        shell = win32com.client.Dispatch("WScript.Shell")
        sc = shell.CreateShortcut(shortcut_path)
        sc.TargetPath = target_exe
        sc.Arguments = arguments
        sc.WorkingDirectory = work_dir
        sc.Description = "ROYALTY Background Voice Core (Say 'Arise' to wake, 'Fall' to hide)"
        sc.Save()
        return
    except Exception:
        pass

    # Fallback via PowerShell WScript.Shell COM object
    ps = (
        "$s=(New-Object -COM WScript.Shell).CreateShortcut("
        f"'{shortcut_path.replace(chr(39), chr(39)*2)}');"
        f"$s.TargetPath='{target_exe.replace(chr(39), chr(39)*2)}';"
        f"$s.Arguments='{arguments.replace(chr(39), chr(39)*2)}';"
        f"$s.WorkingDirectory='{work_dir.replace(chr(39), chr(39)*2)}';"
        "$s.Description='ROYALTY Silent Background Watcher';"
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


def get_status() -> dict:
    """Return current Windows Startup installation status."""
    return {
        "installed": os.path.exists(SHORTCUT_PATH),
        "shortcut_path": SHORTCUT_PATH,
        "vbs_path": VBS_PATH,
        "vbs_exists": os.path.exists(VBS_PATH),
        "pythonw": find_pythonw(),
    }


def install() -> dict:
    """Write silent VBS launcher and register ROYALTY.lnk in Windows Startup."""
    vbs = write_vbs_launcher()
    wscript = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wscript.exe")
    if not os.path.exists(wscript):
        wscript = find_pythonw()
        args = f'"{SERVICE_PATH}"'
    else:
        args = f'"{vbs}"'
    _create_shortcut(wscript, args, SHORTCUT_PATH, BASE_DIR)
    return get_status()


def uninstall() -> dict:
    """Remove ROYALTY.lnk from Windows Startup."""
    if os.path.exists(SHORTCUT_PATH):
        os.remove(SHORTCUT_PATH)
    return get_status()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Manage ROYALTY Windows Startup registration.")
    parser.add_argument("action", choices=["install", "uninstall", "status"], nargs="?", default="status")
    args = parser.parse_args()
    if args.action == "install":
        res = install()
    elif args.action == "uninstall":
        res = uninstall()
    else:
        res = get_status()
    import json
    print(json.dumps(res, indent=2))
