"""The replay's own camera lock, pressed on the keyboard of the game window.

The Replay API accepts `selectionName` + `cameraAttached` but the camera does
not follow (measured on 05/12: selecting Lux or Viktor gave the same camera
path). The replay's hotkeys do: 1–5 select the blue team's players and
Q W E R T the red team's, in the order of /liveclientdata/playerlist; pressed
twice, the camera locks on that player.

SendInput with scan codes (the game reads scan codes, not virtual keys); the
game window is brought to the front first. Windows only.
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

# Set 1 scan codes.
SCAN = {"1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06,
        "q": 0x10, "w": 0x11, "e": 0x12, "r": 0x13, "t": 0x14, "space": 0x39,
        **{f"f{i}": 0x3A + i for i in range(1, 11)}}
TEAM_KEYS = {"ORDER": "12345", "CHAOS": "qwert"}
GAME_TITLE = "League of Legends (TM) Client"

KEYEVENTF_SCANCODE = 0x0008
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


def _norm(text: str) -> str:
    return "".join(c for c in (text or "").lower() if c.isalnum())


def find_player(player_list: list[dict], champion: str, riot_name: str = "",
                team: str | None = None) -> tuple[str, int, dict]:
    """(team, position in the team, entry) of the player in the replay's list:
    by the Riot ID name; if it is not there (a name change since the game), by
    champion, inside `team` when given (ORDER / CHAOS)."""
    teams: dict[str, list[dict]] = {"ORDER": [], "CHAOS": []}
    for p in player_list:
        teams.setdefault(p.get("team", ""), []).append(p)
    if riot_name:
        for t, members in teams.items():
            for i, p in enumerate(members[:5]):
                if _norm(p.get("riotIdGameName")) == _norm(riot_name):
                    return t, i, p
    for t, members in teams.items():
        if team and t != team:
            continue
        for i, p in enumerate(members[:5]):
            if _norm(p.get("championName")) == _norm(champion):
                return t, i, p
    raise ValueError(f"No encuentro a {riot_name or champion} ({champion}) en la lista de jugadores de la repetición.")


def key_for(player_list: list[dict], champion: str, riot_name: str = "", team: str | None = None) -> str:
    """The replay hotkey the list order suggests: its position inside its team."""
    t, i, _ = find_player(player_list, champion, riot_name, team)
    return TEAM_KEYS[t][i]


def candidate_keys(player_list: list[dict], champion: str, riot_name: str = "",
                   team: str | None = None) -> list[str]:
    """The suggested key first and then the other four of the team: the order of
    the hotkeys does not always follow the list (Seraphine, 06/12: T was wrong)."""
    t, i, _ = find_player(player_list, champion, riot_name, team)
    keys = TEAM_KEYS[t]
    return [keys[i]] + [k for k in keys if k != keys[i]]


def focus_game(wait: float = 1.5) -> bool:
    """Brings the game window to the front and says if it really is there.
    Windows may refuse to change the foreground window while the user works in
    another one; then nothing must be typed (it would land in that window)."""
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, GAME_TITLE)
    if not hwnd:
        return False
    if user32.GetForegroundWindow() == hwnd:
        return True                     # already in front: touch nothing (attaching to its own
                                        # input thread broke the keys, Akali 06/12)
    user32.ShowWindow(hwnd, 9)          # SW_RESTORE
    # Windows refuses SetForegroundWindow from a background process while the
    # user works in another window (Seraphine, 06/12). Attaching to the input
    # thread of the window in front lets the change through, without typing.
    kernel32 = ctypes.windll.kernel32
    front = user32.GetForegroundWindow()
    front_thread = user32.GetWindowThreadProcessId(front, None) if front else 0
    mine = kernel32.GetCurrentThreadId()
    attached = bool(front_thread and front_thread != mine and user32.AttachThreadInput(mine, front_thread, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetActiveWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(mine, front_thread, False)
    t0 = time.time()
    while time.time() - t0 < wait:
        if user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.05)
    return False


def _send(scan: int, up: bool) -> None:
    flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)
    inp = INPUT(type=INPUT_KEYBOARD, u=_UNION(ki=KEYBDINPUT(0, scan, flags, 0, None)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def press(key: str, times: int = 1, gap: float = 0.12) -> None:
    scan = SCAN[key]
    for _ in range(times):
        _send(scan, False)
        time.sleep(0.04)
        _send(scan, True)
        time.sleep(gap)


def lock_camera(key: str) -> bool:
    """Front window + the player's key twice: select and lock. Types nothing
    (returns False) if the game window is not the one in front."""
    if not focus_game():
        return False
    time.sleep(0.3)
    if ctypes.windll.user32.GetForegroundWindow() != ctypes.windll.user32.FindWindowW(None, GAME_TITLE):
        return False
    press(key, times=2)
    return True


# ----------------------------------------------------------- parked cursor
# A cursor at the edge of the screen pans the replay camera towards that edge,
# and that wins over the lock and over cameraPosition (06/12: the cursor on the
# taskbar left the camera stuck at the bottom border of the map, z = -769).
class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


def park_point(rect: tuple[int, int, int, int]) -> tuple[int, int]:
    """Where the cursor waits inside the game (left, top, right, bottom): far
    from every edge and above the centre, so it does not hover the locked player."""
    left, top, right, bottom = rect
    return left + (right - left) // 2, top + (bottom - top) * 3 // 10


def _game_rect() -> tuple[int, int, int, int] | None:
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, GAME_TITLE)
    if not hwnd:
        return None
    r = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    origin = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    if r.right <= 0 or r.bottom <= 0:
        return None
    return origin.x, origin.y, origin.x + r.right, origin.y + r.bottom


class ParkedCursor:
    """Context manager: the cursor in the middle of the game and confined to a
    small square there (re-applied every 0.3 s: Windows drops ClipCursor when
    the focus changes); on exit it is released and put back where it was."""

    def __init__(self, half: int = 20, every: float = 0.3):
        self.half, self.every = half, every
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._before = wintypes.POINT()

    def _apply(self) -> None:
        rect = _game_rect()
        if not rect:
            return
        x, y = park_point(rect)
        user32 = ctypes.windll.user32
        clip = RECT(x - self.half, y - self.half, x + self.half, y + self.half)
        user32.ClipCursor(ctypes.byref(clip))
        pos = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pos))
        if abs(pos.x - x) > self.half or abs(pos.y - y) > self.half:
            user32.SetCursorPos(x, y)

    def _loop(self) -> None:
        while not self._stop.wait(self.every):
            self._apply()

    def __enter__(self):
        ctypes.windll.user32.GetCursorPos(ctypes.byref(self._before))
        self._apply()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread:
            self._thread.join(2)
        ctypes.windll.user32.ClipCursor(None)
        ctypes.windll.user32.SetCursorPos(self._before.x, self._before.y)
        return False


# ------------------------------------------------------------------ mouse
MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE = 0x0001, 0x8000
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
INPUT_MOUSE = 0


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _MUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]


class MINPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _MUNION)]


def _mouse(flags: int, x: int = 0, y: int = 0) -> None:
    inp = MINPUT(type=INPUT_MOUSE, u=_MUNION(mi=MOUSEINPUT(x, y, 0, flags, 0, None)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(MINPUT))


def click(x: int, y: int, times: int = 2, screen: tuple[int, int] = (1920, 1080)) -> bool:
    """Clicks `times` at pixel (x, y) of the game, only if it is the window in front."""
    if not focus_game():
        return False
    ax, ay = int(x * 65535 / (screen[0] - 1)), int(y * 65535 / (screen[1] - 1))
    _mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, ax, ay)
    time.sleep(0.08)
    for _ in range(times):
        _mouse(MOUSEEVENTF_LEFTDOWN)
        time.sleep(0.04)
        _mouse(MOUSEEVENTF_LEFTUP)
        time.sleep(0.09)
    return True
