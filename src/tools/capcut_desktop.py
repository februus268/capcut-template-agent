"""Open the registered local draft in CapCut's Windows project library."""

import ctypes as ct
import json
from ctypes import wintypes as wt
from pathlib import Path
from time import monotonic, sleep

from PIL import Image, ImageGrab


class _FlashWindowInfo(ct.Structure):
    _fields_ = (
        ("cbSize", wt.UINT),
        ("hwnd", wt.HWND),
        ("dwFlags", wt.DWORD),
        ("uCount", wt.UINT),
        ("dwTimeout", wt.DWORD),
    )


def find_project_cover(screen: Image.Image, cover: Image.Image) -> tuple[int, int] | None:
    """Find a unique match for the middle of the cover, across Windows UI scales."""
    import cv2
    import numpy as np

    with screen.convert("L") as gray, cover.convert("L") as reference:
        gray.thumbnail((960, 960))
        canvas = np.asarray(gray)
        w, h = reference.size
        with reference.crop((w // 5, h * 2 // 5, w * 4 // 5, h * 3 // 5)) as center:
            patch = np.asarray(center)
    if patch.std() < 8:
        return None
    candidates: list[tuple[float, int, int, int]] = []
    for width in range(20, min(canvas.shape[1] - 1, 216), 3):
        height = round(width * patch.shape[0] / patch.shape[1])
        if height >= canvas.shape[0]:
            break
        sample = cv2.resize(patch, (width, height), interpolation=cv2.INTER_AREA)
        scores = cv2.matchTemplate(canvas, sample, cv2.TM_CCOEFF_NORMED)
        for _ in range(2):
            _, score, _, (x, y) = cv2.minMaxLoc(scores)
            if score < 0.87:
                break
            candidates.append((score, x + width // 2, y + height // 2, width))
            margin = width // 2
            scores[max(0, y - margin):y + margin + 1, max(0, x - margin):x + margin + 1] = -1
    if not candidates:
        return None
    score, x, y, width = max(candidates)
    if score < 0.92:
        return None
    if any(other >= score - 0.035 and (abs(x - px) > width // 2 or abs(y - py) > width // 2)
           for other, px, py, _ in candidates):
        return None
    return round(x * screen.width / canvas.shape[1]), round(y * screen.height / canvas.shape[0])


class CapCutDesktop:
    """Use normal close and project-selection actions on the installed app only."""

    def __init__(self, installation: Path) -> None:
        self.installation = installation.resolve()
        self.user32 = ct.WinDLL("user32", use_last_error=True)
        self.kernel32 = ct.WinDLL("kernel32", use_last_error=True)
        self._callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        signatures = {
            "EnumWindows": (wt.BOOL, self._callback, wt.LPARAM),
            "GetWindow": (wt.HWND, wt.HWND, wt.UINT),
            "GetAncestor": (wt.HWND, wt.HWND, wt.UINT),
            "GetForegroundWindow": (wt.HWND,),
            "GetWindowTextW": (ct.c_int, wt.HWND, wt.LPWSTR, ct.c_int),
            "GetClassNameW": (ct.c_int, wt.HWND, wt.LPWSTR, ct.c_int),
            "GetWindowThreadProcessId": (wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD)),
            "GetWindowRect": (wt.BOOL, wt.HWND, ct.POINTER(wt.RECT)),
            "GetDpiForWindow": (wt.UINT, wt.HWND),
            "SetWindowPos": (wt.BOOL, wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT),
            "IsWindowVisible": (wt.BOOL, wt.HWND),
            "IsWindowEnabled": (wt.BOOL, wt.HWND),
            "IsIconic": (wt.BOOL, wt.HWND),
            "ShowWindow": (wt.BOOL, wt.HWND, ct.c_int),
            "SetForegroundWindow": (wt.BOOL, wt.HWND),
            "FlashWindowEx": (wt.BOOL, ct.POINTER(_FlashWindowInfo)),
            "WindowFromPoint": (wt.HWND, wt.POINT),
            "PostMessageW": (wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM),
            "SetCursorPos": (wt.BOOL, ct.c_int, ct.c_int),
            "mouse_event": (None, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ct.c_size_t),
            "SetThreadDpiAwarenessContext": (ct.c_void_p, ct.c_void_p),
        }
        for name, (result, *args) in signatures.items():
            func = getattr(self.user32, name)
            func.restype, func.argtypes = result, args
        self.kernel32.OpenProcess.restype = wt.HANDLE
        self.kernel32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
        self.kernel32.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
        self.kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
        self.kernel32.CloseHandle.argtypes = (wt.HANDLE,)

    def _process_path(self, hwnd: int) -> Path | None:
        pid = wt.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        handle = self.kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            image = ct.create_unicode_buffer(1024)
            size = wt.DWORD(len(image))
            if not self.kernel32.QueryFullProcessImageNameW(handle, 0, image, ct.byref(size)):
                return None
            return Path(image.value)
        finally:
            self.kernel32.CloseHandle(handle)

    def _is_capcut(self, hwnd: int) -> bool:
        exe = self._process_path(hwnd)
        return exe is not None and exe.name.casefold() == "capcut.exe" and exe.is_relative_to(self.installation)

    def _title(self, hwnd: int) -> str:
        title = ct.create_unicode_buffer(256)
        self.user32.GetWindowTextW(hwnd, title, len(title))
        return title.value

    def _native_class(self, hwnd: int) -> str:
        name = ct.create_unicode_buffer(256)
        self.user32.GetClassNameW(hwnd, name, len(name))
        return name.value

    def _windows(self) -> list[int]:
        windows: list[int] = []

        @self._callback
        def select(hwnd: int, _data: int) -> bool:
            if (self.user32.IsWindowVisible(hwnd) and not self.user32.GetWindow(hwnd, 4)
                    and self._title(hwnd) and self._is_capcut(hwnd)):
                windows.append(hwnd)
            return True

        self.user32.EnumWindows(select, 0)
        return windows

    def close(self, timeout: float = 18) -> None:
        """Ask the editor to save and close normally, including its Home window."""
        closed: set[tuple[int, str]] = set()
        empty_since = None
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            windows = self._windows()
            if not windows:
                if empty_since is None:
                    empty_since = monotonic()
                elif monotonic() - empty_since >= 2:
                    return
            else:
                empty_since = None
                if len(windows) == 1:
                    hwnd = windows[0]
                    window = (hwnd, self._native_class(hwnd))
                    if window not in closed and len(closed) < 2 and self.user32.IsWindowEnabled(hwnd):
                        if self.user32.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE
                            closed.add(window)
            sleep(0.4)
        raise RuntimeError("CapCut is still open. Finish any save dialog and close it, then resume this run.")

    def open_project(self, project: Path, title: str, timeout: float = 55) -> bool:
        """Select the matching project card and wait for the editor window."""
        previous = self.user32.SetThreadDpiAwarenessContext(ct.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        try:
            return self._open_project(project, title, timeout)
        finally:
            if previous:
                self.user32.SetThreadDpiAwarenessContext(previous)

    def _open_project(self, project: Path, title: str, timeout: float) -> bool:
        import uiautomation as uia
        from comtypes import COMError

        deadline = monotonic() + timeout
        home = None
        index = json.loads((project.parent / "root_meta_info.json").read_text(encoding="utf-8-sig"))
        titles = [str(entry.get("draft_name", "")).casefold() for entry in index["all_draft_store"]]
        unique_title = titles.count(title.casefold()) == 1
        editor_titles = {title.casefold(), f"{title} - CapCut".casefold(), f"CapCut - {title}".casefold()}
        editor_titles.discard("capcut")
        with Image.open(project / "draft_cover.jpg") as cover:
            while monotonic() < deadline:
                windows = self._windows()
                if unique_title and any(self._title(hwnd).casefold() in editor_titles for hwnd in windows):
                    return True
                if home is not None:
                    try:
                        if len(windows) == 1:
                            hwnd = windows[0]
                            control = uia.ControlFromHandle(hwnd)
                            accessible = control.ClassName if control else ""
                            if "mainwindow" in f"{self._native_class(hwnd)} {accessible}".casefold():
                                return True
                    except COMError:
                        pass  # CapCut can replace the window while UI Automation reads it.
                elif len(windows) == 1:
                    hwnd = windows[0]
                    if self._activate(hwnd) and ((unique_title and self._select_named_card(hwnd, title))
                                                  or self._select_cover(hwnd, cover)):
                        home = hwnd
                sleep(0.75)
        return False

    def _activate(self, hwnd: int) -> bool:
        if not self.user32.IsWindowEnabled(hwnd):
            return False
        if self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        if self.user32.GetForegroundWindow() != hwnd:
            self.user32.SetForegroundWindow(hwnd)
        return self.user32.GetForegroundWindow() == hwnd

    def _flash_taskbar(self, hwnd: int, *, stop: bool = False) -> None:
        if self._is_capcut(hwnd):
            # Flash the taskbar button until CapCut receives focus or the caller cancels.
            flags = 0 if stop else 0x02 | 0x0C
            notice = _FlashWindowInfo(ct.sizeof(_FlashWindowInfo), hwnd, flags, 0, 0)
            self.user32.FlashWindowEx(ct.byref(notice))

    def _select_named_card(self, hwnd: int, title: str) -> bool:
        import uiautomation as uia
        from comtypes import COMError

        description = f"HomePageDraftTitle:{title}".casefold()
        try:
            root = uia.ControlFromHandle(hwnd)
            if root is None:
                return False
            matches = [control for control, _ in uia.WalkControl(root, includeTop=False, maxDepth=5)
                       if not control.IsOffscreen and control.ControlTypeName == "TextControl"
                       and str(control.GetPropertyValue(30159)).casefold() == description]
            if len(matches) == 1:
                rect = matches[0].BoundingRectangle
                return self._click(hwnd, int((rect.left + rect.right) / 2), int((rect.top + rect.bottom) / 2))
        except COMError:
            pass  # The visual path also works with builds that omit the UIA project title.
        return False

    def _select_cover(self, hwnd: int, cover: Image.Image) -> bool:
        rect = wt.RECT()
        if not self.user32.GetWindowRect(hwnd, ct.byref(rect)) or rect.right <= rect.left or rect.bottom <= rect.top:
            return False
        with ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom), all_screens=True) as screen:
            position = find_project_cover(screen, cover)
        if position is None:
            return False
        return self._click(hwnd, rect.left + position[0], rect.top + position[1])

    def _click(self, hwnd: int, x: int, y: int) -> bool:
        target = self.user32.WindowFromPoint(wt.POINT(x, y))
        if self.user32.GetForegroundWindow() != hwnd or self.user32.GetAncestor(target, 2) != hwnd:
            return False
        if not self.user32.SetCursorPos(x, y):
            return False
        self.user32.mouse_event(0x0002, 0, 0, 0, 0)  # left down
        self.user32.mouse_event(0x0004, 0, 0, 0, 0)  # left up
        return True
