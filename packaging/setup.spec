# PyInstaller spec of GM-Advisor-Setup.exe (one file). Build with packaging\build.ps1, which
# writes build\setup\app.zip and build\setup\version.txt first.
from pathlib import Path

ROOT = Path(SPECPATH).parent
STAGE = ROOT / "build" / "setup"
a = Analysis([str(ROOT / "packaging" / "setup_main.py")], pathex=[str(ROOT)],
             datas=[(str(STAGE / "app.zip"), "."), (str(STAGE / "version.txt"), ".")]
                   + [(str(p), "thirdparty") for p in (ROOT / "build" / "thirdparty").iterdir()],   # CarrotBlender
             hiddenimports=["win32com.client", "win32com.shell.shell", "win32com.shell.shellcon"],
             excludes=["tkinter", "yaml", "fastapi", "uvicorn", "webview", "msgpack", "Crypto"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="GM-Advisor-Setup", console=False,
          icon=str(ROOT / "packaging" / "gm_advisor.ico"))
