"""The desktop app's overlay window on top of the game (Milestone 10). Windows only (ctypes).

* Frameless, always on top, see-through (opacity 30-100 %, `Api.set_opacity`).
* Placed relative to the game window (UmamusumePrettyDerby.exe) and moved with it; dragging or
  resizing the overlay changes its place relative to the game. When the game closes it goes
  back to the tray. Opening it manually without the game gives a floating window.
* Shown while the game or the overlay is the active window, hidden when the game is minimised or
  another program is in front, so it never covers other programs.
* A global hotkey (default Ctrl+Shift+G, `hotkey` in overlay.json) hides / shows it.
* Folded ("compact"): the top bar (turn, energy, mood, SP, goddess cards) and the suggestion; the page sets the window's height to its content.
* Starting the app a second time shows the running overlay instead of opening another one.

Every size and place here is in physical pixels (GetWindowRect / SetWindowPos), the page sends
its sizes multiplied by devicePixelRatio. Settings live in GM_HOME\\overlay.json.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import json
import threading
import time
from pathlib import Path

GAME_EXE = "umamusumeprettyderby.exe"
DEFAULTS = {"opacity": 0.9, "compact": True, "hotkey": "Ctrl+Shift+G", "rel": None, "free": None}
MUTEX, SHOW_EVENT = "Local\\GMAdvisorOverlay", "Local\\GMAdvisorOverlayShow"

u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
HWND, LP = W.HWND, ctypes.c_ssize_t
for name, res, args in [
    ("GetWindowRect", W.BOOL, [HWND, ctypes.POINTER(W.RECT)]),
    ("SetWindowPos", W.BOOL, [HWND, HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]),
    ("ShowWindowAsync", W.BOOL, [HWND, ctypes.c_int]),
    ("IsWindow", W.BOOL, [HWND]), ("IsWindowVisible", W.BOOL, [HWND]), ("IsIconic", W.BOOL, [HWND]),
    ("GetForegroundWindow", HWND, []), ("GetAsyncKeyState", ctypes.c_short, [ctypes.c_int]), ("SetForegroundWindow", W.BOOL, [HWND]),
    ("GetAncestor", HWND, [HWND, ctypes.c_uint]),
    ("GetWindowThreadProcessId", W.DWORD, [HWND, ctypes.POINTER(W.DWORD)]),
    ("GetWindowLongPtrW", LP, [HWND, ctypes.c_int]), ("SetWindowLongPtrW", LP, [HWND, ctypes.c_int, LP]),
    ("SetLayeredWindowAttributes", W.BOOL, [HWND, W.COLORREF, ctypes.c_ubyte, W.DWORD]),
    ("RegisterHotKey", W.BOOL, [HWND, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]),
    ("GetMessageW", W.BOOL, [ctypes.POINTER(W.MSG), HWND, ctypes.c_uint, ctypes.c_uint]),
]:
    f = getattr(u32, name)
    f.restype, f.argtypes = res, args
EnumWindowsProc = ctypes.WINFUNCTYPE(W.BOOL, HWND, W.LPARAM)
u32.EnumWindows.argtypes = [EnumWindowsProc, W.LPARAM]
k32.OpenProcess.restype = W.HANDLE
k32.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
k32.CreateMutexW.restype = k32.CreateEventW.restype = k32.OpenEventW.restype = W.HANDLE
k32.CreateMutexW.argtypes = [ctypes.c_void_p, W.BOOL, W.LPCWSTR]
k32.CreateEventW.argtypes = [ctypes.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR]
k32.OpenEventW.argtypes = [W.DWORD, W.BOOL, W.LPCWSTR]
k32.SetEvent.argtypes = [W.HANDLE]
k32.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]

GWL_EXSTYLE, WS_EX_LAYERED, LWA_ALPHA = -20, 0x80000, 2
HWND_TOPMOST = HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE = 0x1, 0x2, 0x4, 0x10
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
GA_ROOT, WM_HOTKEY = 2, 0x0312
MODS = {"alt": 1, "ctrl": 2, "control": 2, "shift": 4, "win": 8}
MOD_NOREPEAT = 0x4000


def rect(h) -> tuple[int, int, int, int] | None:
    r = W.RECT()
    return (r.left, r.top, r.right, r.bottom) if u32.GetWindowRect(h, ctypes.byref(r)) else None


def pid_of(h) -> int:
    pid = W.DWORD()
    u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return pid.value


def exe_of(pid: int) -> str:
    hp = k32.OpenProcess(0x1000, False, pid)                  # PROCESS_QUERY_LIMITED_INFORMATION
    if not hp:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(520), W.DWORD(520)
        return buf.value.rsplit("\\", 1)[-1].lower() if k32.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(n)) else ""
    finally:
        k32.CloseHandle(hp)


def find_game():
    """The game's main window: the largest visible top-level window of UmamusumePrettyDerby.exe."""
    found, names = [], {}

    def cb(h, _):
        if u32.IsWindowVisible(h):
            pid = pid_of(h)
            if pid not in names:
                names[pid] = exe_of(pid)
            r = rect(h)
            if names[pid] == GAME_EXE and r and r[2] - r[0] > 100:
                found.append(((r[2] - r[0]) * (r[3] - r[1]), h))
        return True
    u32.EnumWindows(EnumWindowsProc(cb), 0)
    return max(found)[1] if found else None


def parse_hotkey(text: str) -> tuple[int, int] | None:
    """'Ctrl+Shift+G' -> (modifiers, virtual key); None when it does not parse."""
    mods, vk = 0, None
    for part in [p.strip().lower() for p in text.split("+") if p.strip()]:
        if part in MODS:
            mods |= MODS[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part[:1] == "f" and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        else:
            return None
    return (mods, vk) if vk else None


def already_running(show: bool = True) -> bool:
    """Only explicit launches should bring an existing overlay to the front."""
    k32.CreateMutexW(None, False, MUTEX)                      # kept open for the life of the process
    if ctypes.get_last_error() != 183:                        # ERROR_ALREADY_EXISTS
        return False
    if not show:
        return True
    ev = k32.OpenEventW(0x0002, False, SHOW_EVENT)            # EVENT_MODIFY_STATE
    if ev:
        k32.SetEvent(ev)
        k32.CloseHandle(ev)
    return True


class Overlay:
    """Keeps the overlay window over the game. `attach(hwnd)` once the window exists."""

    def __init__(self, settings_path: Path, *, tray: bool = False):
        self.path = settings_path
        self.s = dict(DEFAULTS)
        try:
            self.s.update(json.loads(settings_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        self.hwnd = None
        self.game = None
        self.free_visible = not tray
        self.user_hidden = False
        self.shown = None                   # what we last told Windows
        self.last_set = None                # the overlay rect we last placed
        self.last_game = None
        self.content_h = None               # folded: height wanted by the page
        self.hotkey_error = ""
        self.stop = threading.Event()
        self._save_at = 0.0
        self._mouse_until = 0.0             # a move up to then is the user's (dragging / resizing)

    # ------------------------------------------------------------ settings
    def save_soon(self) -> None:
        self._save_at = time.time() + 1.0

    def _save(self) -> None:
        try:
            self.path.write_text(json.dumps(self.s, indent=1), encoding="utf-8")
        except OSError as e:
            print(f"overlay settings not saved: {e}")

    # ------------------------------------------------------------ window
    def wait_for_game(self) -> bool:
        """Allow a shortcut or hotkey to wake the app even before the first game."""
        for target in (self._hotkey, self._show_requests):
            threading.Thread(target=target, daemon=True).start()
        while not self.stop.is_set():
            if self.free_visible:
                return True
            self.game = find_game()
            if self.game:
                return True
            self.stop.wait(1)
        return False

    def quit(self) -> None:
        self.stop.set()
        if self.hwnd:
            import win32gui
            win32gui.PostMessage(self.hwnd.value, 0x0010, 0, 0)  # WM_CLOSE

    def set_handle(self, hwnd: int) -> None:
        self.hwnd = HWND(hwnd)
        if self.stop.is_set():
            self.quit()

    def attach(self, hwnd: int) -> None:
        self.set_handle(hwnd)
        if self.stop.is_set():
            return
        ex = u32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        u32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED)
        self.set_opacity(self.s["opacity"])
        threading.Thread(target=self._follow, daemon=True).start()

    def set_opacity(self, v: float) -> None:
        v = min(1.0, max(0.3, float(v)))
        self.s["opacity"] = v
        if self.hwnd:
            u32.SetLayeredWindowAttributes(self.hwnd, 0, int(round(v * 255)), LWA_ALPHA)
        self.save_soon()

    def place(self, x: int, y: int, w: int, h: int) -> None:
        u32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE)
        self.last_set = (x, y, x + w, y + h)

    def resize(self, w: int, h: int | None) -> None:
        r = rect(self.hwnd)
        if r:
            h = h if h else r[3] - r[1]
            self.place(r[0], r[1], max(200, int(w)), max(80, int(h)))
            self._remember(r[0], r[1], max(200, int(w)), max(80, int(h)))

    def fit(self, h: int) -> None:
        """Folded: the page's content height."""
        self.content_h = max(60, int(h))
        r = rect(self.hwnd)
        if r and abs((r[3] - r[1]) - self.content_h) > 1:
            self.place(r[0], r[1], r[2] - r[0], self.content_h)

    def set_compact(self, on: bool) -> None:
        self.s["compact"] = bool(on)
        self.content_h = None
        if not on:                                            # unfold: back to the saved height
            r, rel = rect(self.hwnd), self.s.get("rel") or {}
            if r and rel.get("h"):
                self.place(r[0], r[1], r[2] - r[0], rel["h"])
        self.save_soon()

    def toggle(self, show: bool | None = None, focus: bool = False) -> None:
        """Hotkey / hide button; `focus` (the app started again): also bring it to the front, so it
        shows even when the game is not the active window. The hotkey leaves the game focused."""
        if self.game:
            self.user_hidden = (not self.user_hidden) if show is None else not show
            visible = not self.user_hidden
        else:
            self.free_visible = not self.free_visible if show is None else show
            visible = self.free_visible
        if visible and self.hwnd:
            self.shown = None                                 # re-assert on the next tick
            if focus:
                u32.ShowWindowAsync(self.hwnd, SW_SHOWNOACTIVATE)
                u32.SetForegroundWindow(self.hwnd)

    def _remember(self, x, y, w, h) -> None:
        """The user moved / resized the overlay: keep that place relative to the game."""
        g = rect(self.game) if getattr(self, "game", None) else None
        rel = dict(self.s.get("rel") or {})
        rel["w"] = w
        if not self.s["compact"]:
            rel["h"] = h
        if g:
            rel.update(dx=x - g[0], dy=y - g[1])
        else:
            self.s["free"] = {"x": x, "y": y}
        self.s["rel"] = rel
        self.save_soon()

    def _target(self, g) -> tuple[int, int, int, int]:
        gw, gh = g[2] - g[0], g[3] - g[1]
        rel = self.s.get("rel") or {}
        w = rel.get("w") or min(480, max(320, gw - 20))
        h = rel.get("h") or min(860, max(300, gh - 80))
        if self.s["compact"] and self.content_h:
            h = self.content_h
        dx, dy = rel.get("dx", 10), rel.get("dy", 50)       # default: the game's top-left corner
        return g[0] + dx, g[1] + dy, w, h

    def _follow(self) -> None:
        me, next_find = pid_of(self.hwnd), 0.0
        while not self.stop.is_set():
            try:
                self._tick(me, next_find)
                if time.time() >= next_find:
                    next_find = time.time() + 2.0
            except Exception as e:      # noqa: BLE001  (keep following)
                print(f"overlay: {type(e).__name__}: {e}")
            if self._save_at and time.time() >= self._save_at:
                self._save_at = 0.0
                self._save()
            time.sleep(0.15)

    def _user_moving(self) -> bool:
        """The left button is down (or was a moment ago): the user drags or resizes the overlay.
        Any other move (Windows, the window library placing it as it appears) is undone."""
        if u32.GetAsyncKeyState(0x01) & 0x8000:
            self._mouse_until = time.time() + 0.6
        return time.time() < self._mouse_until

    def _tick(self, me: int, next_find: float) -> None:
        if self.game and not u32.IsWindow(self.game):
            self.game = None
            self.free_visible = self.user_hidden = False
            self.last_game = self.last_set = None
        if not self.game and time.time() >= next_find:
            self.game = find_game()
            self.last_game = None
        g = rect(self.game) if self.game else None
        ours = rect(self.hwnd)
        if g and ours:
            moved = self.last_set and ours != self.last_set
            if moved and g == self.last_game and self.shown and self._user_moving():
                self._remember(ours[0], ours[1], ours[2] - ours[0], ours[3] - ours[1])
                self.last_set = ours
            elif g != self.last_game or self.last_set is None or moved:
                self.place(*self._target(g))
            self.last_game = g
        elif ours and self.last_set and ours != self.last_set and self._user_moving():   # no game: free floating
            self._remember(ours[0], ours[1], ours[2] - ours[0], ours[3] - ours[1])
            self.last_set = ours
        elif ours and self.last_set is None:
            free, rel = self.s.get("free") or {}, self.s.get("rel") or {}
            self.place(free.get("x", ours[0]), free.get("y", ours[1]), rel.get("w") or (ours[2] - ours[0]),
                       rel.get("h") or (ours[3] - ours[1]))

        fg = u32.GetForegroundWindow()
        fg_pid = pid_of(u32.GetAncestor(fg, GA_ROOT) or fg) if fg else 0
        if self.user_hidden:
            want = False
        elif not self.game:
            want = self.free_visible
        elif u32.IsIconic(self.game):
            want = False
        else:
            want = fg_pid in (me, pid_of(self.game)) or not fg
        if want != self.shown:
            u32.ShowWindowAsync(self.hwnd, SW_SHOWNOACTIVATE if want else SW_HIDE)
            if want:
                u32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            self.shown = want

    def _hotkey(self) -> None:
        hk = parse_hotkey(self.s.get("hotkey") or "")
        if not hk:
            self.hotkey_error = f"hotkey {self.s.get('hotkey')!r} not understood"
            return
        if not u32.RegisterHotKey(None, 1, hk[0] | MOD_NOREPEAT, hk[1]):
            self.hotkey_error = f"{self.s['hotkey']} is taken by another program"
            print(f"overlay: {self.hotkey_error}")
            return
        msg = W.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                self.toggle()

    def _show_requests(self) -> None:
        ev = k32.CreateEventW(None, False, False, SHOW_EVENT)
        while ev and not self.stop.is_set():
            if k32.WaitForSingleObject(ev, 1000) == 0:
                self.toggle(show=True, focus=True)

    def close(self) -> None:
        self.stop.set()
        if self._save_at:
            self._save()
