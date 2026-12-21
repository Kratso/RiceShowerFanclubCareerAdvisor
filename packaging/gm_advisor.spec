# PyInstaller spec of the desktop app (Milestone 10). Build with packaging\build.ps1.
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
datas = [(str(p), "web") for p in (ROOT / "web").glob("*.html")]
for group, pattern in (("rank", "*.png"), ("mood", "*.png"), ("grandmasters", "*.webp"), ("grandmasters", "*.png")):
    datas += [(str(p), f"web/img/{group}") for p in (ROOT / "web" / "img" / group).glob(pattern)]
datas += [(str(p), "data") for p in (ROOT / "data").iterdir() if p.is_file()]
# Ship only the two runtime report commands. Local experiments can contain personal data.
datas += [(str(ROOT / "tools" / name), "tools") for name in ("build_event_db.py", "report.py")]
datas += [(str(ROOT / "packaging/gm_advisor.ico"), "packaging")]
datas += [(str(ROOT / "config.yaml"), ".")]
datas += [(str(p), "thirdparty") for p in (ROOT / "build" / "thirdparty").iterdir()]   # CarrotBlender (build.ps1)
hidden = collect_submodules("gm") + collect_submodules("capture") + collect_submodules("web")
hidden += collect_submodules("uvicorn")
hidden += ["win32com.client", "win32com.shell.shell", "win32com.shell.shellcon"]   # --uninstall (gm/install.py)

a = Analysis([str(ROOT / "packaging" / "gm_advisor.py")], pathex=[str(ROOT)], datas=datas,
             hiddenimports=hidden, excludes=["tkinter", "pytest", "unittest.mock"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Rice Shower Advisor", console=False,
          icon=str(ROOT / "packaging" / "gm_advisor.ico"))
coll = COLLECT(exe, a.binaries, a.datas, name="Rice Shower Advisor")
