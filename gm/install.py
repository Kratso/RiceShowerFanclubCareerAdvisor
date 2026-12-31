"""Install / uninstall the desktop app for the current user (Milestone 10). Windows only.

`GM-Advisor-Setup.exe` (packaging/setup_main.py) carries the app as app.zip and calls install();
the installed app runs uninstall() for Settings > Apps > Rice Shower Advisor > Uninstall
("Rice Shower Advisor.exe" --uninstall). No admin rights, no script host:

* program: %LOCALAPPDATA%\\Programs\\GM Advisor (replaced on every update)
* Start menu and desktop shortcuts, an entry under HKCU ... \\Uninstall\\GMAdvisor
* the user's files (%LOCALAPPDATA%\\GM Advisor: captures, reports, settings) are never touched.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from gm.version import APP_NAME as NAME, LEGACY_NAME
EXE = f"{NAME}.exe"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\GMAdvisor"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOCAL = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
DEST = LOCAL / "Programs" / LEGACY_NAME
DATA = LOCAL / LEGACY_NAME
SETUP_LNK = f"{NAME} - set up CarrotBlender.lnk"


def startup_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, NAME)
        return True
    except FileNotFoundError:
        return False


def set_startup(enabled: bool, exe: Path = DEST / EXE) -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, f'"{exe}" --tray')
        else:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass


def configure_startup(key, exe: Path) -> None:
    """Default on once, including upgrades from versions without a tray.
    Once configured, a missing Run value means the user opted out."""
    import winreg
    try:
        winreg.QueryValueEx(key, "StartupConfigured")
    except FileNotFoundError:
        set_startup(True, exe)
        winreg.SetValueEx(key, "StartupConfigured", 0, winreg.REG_DWORD, 1)


def message(text: str, flags: int = 0x40) -> int:
    """A Windows message box (0x40 information, 0x10 error, 0x21 OK/Cancel question)."""
    return ctypes.windll.user32.MessageBoxW(None, text, NAME, flags | 0x10000)   # MB_SETFOREGROUND


def folders() -> list[Path]:
    """Start menu (Programs) and desktop."""
    from win32com.shell import shell, shellcon
    return [Path(shell.SHGetFolderPath(0, c, None, 0)) for c in (shellcon.CSIDL_PROGRAMS, shellcon.CSIDL_DESKTOPDIRECTORY)]


def stop_running(keep_pid: int | None = None) -> None:
    flt = ["/FI", f"PID ne {keep_pid}"] if keep_pid else []
    for image in (EXE, f"{LEGACY_NAME}.exe"):
        subprocess.run(["taskkill", "/IM", image, "/F", *flt], capture_output=True, creationflags=NO_WINDOW)
    time.sleep(0.8)


def install(app_zip: Path, version: str, dest: Path = DEST, shortcuts: bool = True, register: bool = True,
            start: bool = True) -> Path:
    """Unpack the app into `dest`, add shortcuts and the Apps entry, start it. Returns the exe."""
    if dest == DEST:
        stop_running()
    for _ in range(10):                                  # a just-stopped exe can hold its files briefly
        try:
            if dest.exists():
                shutil.rmtree(dest)
            break
        except OSError:
            time.sleep(0.5)
    with zipfile.ZipFile(app_zip) as z:
        z.extractall(dest)
    exe = dest / EXE
    if shortcuts:
        import win32com.client
        sh = win32com.client.Dispatch("WScript.Shell")
        for folder in folders():
            lnk = sh.CreateShortcut(str(folder / f"{NAME}.lnk"))
            lnk.TargetPath, lnk.WorkingDirectory, lnk.IconLocation = str(exe), str(dest), f"{exe},0"
            lnk.Description = "Advice overlay for Umamusume Grand Masters"
            lnk.Save()
        lnk = sh.CreateShortcut(str(folders()[0] / SETUP_LNK))           # Start menu only (gm/gamesetup.py)
        lnk.TargetPath, lnk.Arguments, lnk.WorkingDirectory = str(exe), "--setup-game", str(dest)
        lnk.IconLocation, lnk.Description = f"{exe},0", "Set up CarrotBlender and the optional Rice Setup Probe in Hachimi"
        lnk.Save()
        if dest == DEST:
            for folder in folders():
                for old in (f"{LEGACY_NAME}.lnk", f"{LEGACY_NAME} - set up CarrotBlender.lnk"):
                    path = folder / old
                    if path.is_file() and Path(sh.CreateShortcut(str(path)).TargetPath) == dest / f"{LEGACY_NAME}.exe":
                        path.unlink()
    if register:
        import winreg
        size = sum(p.stat().st_size for p in dest.rglob("*") if p.is_file()) // 1024
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
            for name, value in {"DisplayName": NAME, "DisplayVersion": version, "Publisher": NAME,
                                "DisplayIcon": f"{exe},0", "InstallLocation": str(dest),
                                "UninstallString": f'"{exe}" --uninstall'}.items():
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
            for name, value in {"EstimatedSize": size, "NoModify": 1, "NoRepair": 1}.items():
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)
            configure_startup(k, exe)
    if start:
        launch(exe)
    return exe


def launch(exe: Path) -> None:
    subprocess.Popen([str(exe), "--tray"], cwd=str(exe.parent), close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def uninstall(dest: Path = DEST, ask: bool = True, shortcuts: bool = True, register: bool = True) -> bool:
    """Remove the program, its shortcuts and its Apps entry (keeps DATA). Run from the installed exe:
    the folder it runs from is deleted by a helper a moment after it exits."""
    if ask and message(f"Remove {NAME}?\n\nYour captures, reports and settings stay in\n{DATA}", 0x21) != 1:
        return False
    if dest == DEST:
        stop_running(keep_pid=os.getpid())
    if shortcuts:
        for folder in folders():
            (folder / f"{NAME}.lnk").unlink(missing_ok=True)
            (folder / SETUP_LNK).unlink(missing_ok=True)
    if register:
        import winreg
        set_startup(False)
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
        except OSError:
            pass
    running_from = Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False) and running_from == dest.resolve():
        subprocess.Popen(f'cmd.exe /d /c ping -n 3 127.0.0.1 >nul & rmdir /s /q "{dest}"', cwd=os.environ.get("TEMP", "C:\\"),
                         creationflags=NO_WINDOW | subprocess.DETACHED_PROCESS, close_fds=True)
    else:
        shutil.rmtree(dest, ignore_errors=True)
    if ask:
        message(f"{NAME} was removed.")
    return True
