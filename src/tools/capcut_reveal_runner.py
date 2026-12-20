"""Drive the English CapCut Windows editor using local screen recognition."""

import ctypes as ct
import json
import os
import re
import subprocess
import sys
from ctypes import wintypes as wt
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Callable
from unicodedata import normalize

from filelock import FileLock
from PIL import ImageGrab

from src.tools.capcut_desktop import CapCutDesktop

ROOT = Path(__file__).resolve().parents[2]
EDITOR_SIZE = (1280, 720)
SUPPORTED_RELEASE = "10.0.7.4325"
FOCUS_WAIT_SECONDS = 90
WINDOW_CHANGE_SECONDS = 30
RECEIPT = "desktop_delivery.json"
Region = tuple[int, int, int, int]


class _CapCutFocusLost(RuntimeError):
    """No supported CapCut window is receiving foreground input."""


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _receipt(directory: Path, **values: object) -> dict:
    temporary = directory / ".desktop_delivery.tmp"
    temporary.write_text(json.dumps(values, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(directory / RECEIPT)
    return values


def _micros(frame: int) -> int:
    return round(frame * 1_000_000 / 30)


def verify_native_reveal(content: dict, plan: dict, directory: Path) -> None:
    """Check saved CapCut material references and timings before any cloud action."""
    canvas = content.get("canvas_config", {})
    if (canvas.get("width"), canvas.get("height"), content.get("fps")) != (1080, 1920, 30):
        raise ValueError("The CapCut draft is not 1080×1920 at 30 fps.")

    materials = content["materials"]
    tracks = content["tracks"]
    expected = {"video": plan["portrait_segments"], "audio": [plan["audio"]]}
    clips = {}
    for kind, segments in expected.items():
        clips[kind] = [segment for track in tracks if track["type"] == kind for segment in track["segments"]]
        if len(clips[kind]) != len(segments):
            raise ValueError(f"Unexpected number of {kind} clips in the Desktop draft.")
        sources = {item["id"]: item for item in materials[f"{kind}s"]}
        expected_path = (directory / (plan["replaceable_photo"] if kind == "video" else plan["audio"]["file"])).resolve()
        for clip, spec in zip(clips[kind], segments, strict=True):
            timing = clip["target_timerange"]
            start, end = _micros(spec["start_frame"]), _micros(spec["end_frame"])
            if abs(timing["start"] - start) > 2 or abs(timing["start"] + timing["duration"] - end) > 2:
                raise ValueError(f"CapCut did not preserve the exact {kind} timing.")
            actual_path = Path(sources[clip["material_id"]]["path"]).resolve()
            if actual_path != expected_path:
                raise ValueError(f"The Desktop draft references unexpected {kind} media.")

    transition = {item["id"] for item in materials.get("transitions", [])
                  if item.get("name") == "Flash White" and item.get("duration") == 200_000}
    if not transition.intersection(clips["video"][0].get("extra_material_refs", [])):
        raise ValueError("The saved Before clip lacks the 0.2-second Flash White transition.")
    animations = {item["id"] for item in materials.get("material_animations", [])
                  if any(animation.get("name") == "Zoom In" for animation in item.get("animations", []))}
    if not animations.intersection(clips["video"][1].get("extra_material_refs", [])):
        raise ValueError("The saved After clip lacks Zoom In.")


def _text(value: str) -> str:
    return "".join(char.lower() for char in normalize("NFKD", value) if char.isalnum())


def _find(lines: list[dict], label: str, region: Region | None = None) -> tuple[int, int] | None:
    """Locate one exact word sequence, accepting accents and punctuation changes."""
    matches: set[tuple[int, int]] = set()
    target = _text(label)
    for line in lines:
        words = line["words"]
        for index in range(len(words)):
            value = ""
            for last in range(index, len(words)):
                value += _text(words[last]["text"])
                if not target.startswith(value):
                    break
                if value != target:
                    continue
                first, end = words[index], words[last]
                x = round((first["x"] + end["x"] + end["w"]) / 2)
                y = round(first["y"] + first["h"] / 2)
                if region is None or region[0] <= x < region[2] and region[1] <= y < region[3]:
                    matches.add((x, y))
                break
    return next(iter(matches)) if len(matches) == 1 else None


class DesktopReveal(CapCutDesktop):
    """Run the verified editor recipe. A missing or ambiguous label stops the run."""

    def __init__(self, installation: Path, capture: Path) -> None:
        super().__init__(installation)
        import uiautomation

        self.uia = uiautomation
        self.capture = capture
        self.ocr = ROOT / "scripts" / "windows" / "capcut_ocr.ps1"
        self.powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"

    def _front(self) -> int:
        hwnd = self.user32.GetForegroundWindow()
        if not hwnd or (exe := self._process_path(hwnd)) is None or (
            exe.name.casefold() != "capcut.exe" or not exe.is_relative_to(self.installation)
        ):
            raise _CapCutFocusLost("CapCut mất quyền điều khiển cửa sổ trong lúc agent đang chạy.")
        if exe.parent.name != SUPPORTED_RELEASE:
            raise RuntimeError(f"The open CapCut editor is not version {SUPPORTED_RELEASE}.")
        return hwnd

    def wait_for_foreground(
        self, stage: Callable[[str], None], *, timeout: float = FOCUS_WAIT_SECONDS,
    ) -> int:
        """Request focus, then wait for the user if Windows denies the request."""
        deadline = monotonic() + timeout
        attempted: set[int] = set()
        flashing: set[int] = set()
        announced: str | None = None
        found_window = False
        try:
            while True:
                foreground = self.user32.GetForegroundWindow()
                if foreground and self._is_capcut(foreground):
                    return self._front()
                if monotonic() >= deadline:
                    break
                windows = self._windows()
                found_window = found_window or bool(windows)
                if len(windows) == 1 and (hwnd := windows[0]) not in attempted:
                    attempted.add(hwnd)
                    if self._activate(hwnd):
                        return self._front()
                    self._flash_taskbar(hwnd)
                    flashing.add(hwnd)
                if windows:
                    message = (
                        f"Đã tìm thấy CapCut. Trong {timeout:g} giây, bấm biểu tượng CapCut trên thanh tác vụ "
                        "hoặc dùng Alt+Tab để đưa cửa sổ CapCut lên trước. Agent tự chạy khi cửa sổ nhận điều khiển."
                    )
                else:
                    message = f"Chưa thấy cửa sổ CapCut trong phiên Windows này. Đang chờ tối đa {timeout:g} giây."
                if message != announced:
                    stage(message)
                    announced = message
                sleep(0.25)
        finally:
            for hwnd in flashing:
                self._flash_taskbar(hwnd, stop=True)
        if not found_window:
            raise RuntimeError(
                "Februus không tìm thấy cửa sổ CapCut trong cùng phiên Windows. "
                "Mở CapCut và Februus trực tiếp trong cùng phiên đăng nhập Windows."
            )
        raise RuntimeError(
            f"Februus đã thấy CapCut nhưng cửa sổ chưa nhận điều khiển sau {timeout:g} giây. "
            "Bấm chạy lại rồi chuyển sang CapCut ngay khi hiện dòng chờ."
        )

    def _bounds(self, hwnd: int) -> Region:
        rect = wt.RECT()
        if not self.user32.GetWindowRect(hwnd, ct.byref(rect)):
            raise RuntimeError("Could not read CapCut window bounds.")
        return rect.left, rect.top, rect.right, rect.bottom

    def _wait_for_window_change(self, previous: int, screen: str) -> int:
        """Wait for the new Projects/editor window after CapCut replaces its handle."""
        deadline = monotonic() + WINDOW_CHANGE_SECONDS
        activation_requested: set[int] = set()
        while monotonic() < deadline:
            windows = [hwnd for hwnd in self._windows() if hwnd != previous]
            foreground = self.user32.GetForegroundWindow()
            if foreground in windows:
                try:
                    return self._front()
                except _CapCutFocusLost:
                    pass
            if len(windows) == 1 and (hwnd := windows[0]) not in activation_requested:
                activation_requested.add(hwnd)
                self._activate(hwnd)
            sleep(0.25)
        raise RuntimeError(f"CapCut chưa mở cửa sổ {screen} sau {WINDOW_CHANGE_SECONDS} giây.")

    def _screen(self) -> tuple[int, Region, list[dict]]:
        hwnd = self._front()
        bounds = self._bounds(hwnd)
        with ImageGrab.grab(bbox=bounds, all_screens=True) as picture:
            picture.save(self.capture)
        result = subprocess.run(
            [str(self.powershell), "-NoProfile", "-NonInteractive", "-File", str(self.ocr), str(self.capture)],
            check=True, capture_output=True, encoding="utf-8", timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if self._front() != hwnd or self._bounds(hwnd) != bounds:
            raise _CapCutFocusLost("Cửa sổ CapCut đã đổi trong lúc đọc giao diện.")
        return hwnd, bounds, json.loads(result.stdout)

    def point(self, label: str, region: Region | None = None, *, timeout: float = 20) -> tuple[int, int]:
        deadline = monotonic() + timeout
        focus_lost = False
        while monotonic() < deadline:
            try:
                _, _, lines = self._screen()
            except _CapCutFocusLost:
                focus_lost = True
            else:
                focus_lost = False
                match = _find(lines, label, region)
                if match:
                    return match
            sleep(0.5)
        if focus_lost:
            raise _CapCutFocusLost(f"CapCut chưa nhận lại điều khiển khi agent đang đợi mục '{label}'.")
        raise RuntimeError(f"CapCut did not show a unique '{label}' control.")

    def click(self, x: int, y: int, *, right: bool = False) -> None:
        foreground = self._front()
        left, top, width_bound, height_bound = self._bounds(foreground)
        if not 0 <= x < width_bound - left or not 0 <= y < height_bound - top:
            raise RuntimeError("CapCut control is outside the foreground window.")
        absolute = (left + x, top + y)
        window = self.user32.WindowFromPoint(wt.POINT(*absolute))
        root = self.user32.GetAncestor(window, 2)
        if (self.user32.GetForegroundWindow() != foreground
                or (root != foreground and (not root or self.user32.GetWindow(root, 4) != foreground
                                             or not self._is_capcut(root)))):
            raise RuntimeError("CapCut lost focus or another window is covering the control.")
        if right:
            self.user32.SetCursorPos(*absolute)
            self.user32.mouse_event(8, 0, 0, 0, 0)
            self.user32.mouse_event(16, 0, 0, 0, 0)
        elif root == foreground:
            if not self._click(foreground, *absolute):
                raise RuntimeError("CapCut did not receive the click.")
        elif self.user32.SetCursorPos(*absolute):
            self.user32.mouse_event(2, 0, 0, 0, 0)
            self.user32.mouse_event(4, 0, 0, 0, 0)
        sleep(0.35)

    def label(self, title: str, region: Region | None = None, *, timeout: float = 20) -> None:
        self.click(*self.point(title, region, timeout=timeout))

    def key(self, value: str) -> None:
        self._front()
        self.uia.SendKeys(value)
        sleep(0.25)

    def input(self, value: str) -> None:
        hwnd = self._front()
        clipboard = self.uia.GetClipboardText()
        if not self.uia.SetClipboardText(value):
            raise RuntimeError("Could not set the local clipboard for CapCut.")
        try:
            if self._front() != hwnd:
                raise RuntimeError("CapCut lost focus before text entry.")
            self.key("{Ctrl}a")
            self.key("{Ctrl}v")
        finally:
            self.uia.SetClipboardText(clipboard)

    def drag(self, x: int, y: int, end_x: int, end_y: int) -> None:
        hwnd = self._front()
        left, top, _, _ = self._bounds(hwnd)
        if self.user32.GetAncestor(self.user32.WindowFromPoint(wt.POINT(left + x, top + y)), 2) != hwnd:
            raise RuntimeError("CapCut timeline is covered.")
        self.user32.SetCursorPos(left + x, top + y)
        self.user32.mouse_event(2, 0, 0, 0, 0)
        try:
            for step in range(1, 17):
                if self._front() != hwnd:
                    raise RuntimeError("CapCut lost focus during the edit.")
                self.user32.SetCursorPos(left + x + round((end_x - x) * step / 16),
                                         top + y + round((end_y - y) * step / 16))
                sleep(0.025)
        finally:
            self.user32.mouse_event(4, 0, 0, 0, 0)
        sleep(0.5)

    def enter_editor(self) -> None:
        home = self._front()
        self.label("Create project")
        self._wait_for_window_change(home, "trình dựng")
        self.point("Player-Timeline", (425, 25, 865, 90))
        hwnd = self._front()
        if self.user32.GetDpiForWindow(hwnd) != 96:
            raise RuntimeError("This Desktop recipe requires a Windows display at 100% scaling.")
        self.user32.ShowWindow(hwnd, 9)
        self.user32.SetWindowPos(hwnd, None, 0, 0, *EDITOR_SIZE, 0x14)
        sleep(0.5)
        left, top, right, bottom = self._bounds(hwnd)
        if (right - left, bottom - top) != EDITOR_SIZE:
            raise RuntimeError("CapCut did not fit the supported 1280×720 editor layout.")
        self.point("Import", (125, 90, 425, 265))

    def import_media(self, directory: Path, plan: dict) -> None:
        self.label("Import", (125, 90, 425, 265))
        self.label("From device", (140, 125, 430, 270))
        self.label("File name")
        self.key("{Alt}n")
        photo = directory / plan["replaceable_photo"]
        audio = directory / plan["audio"]["file"]
        self.input(f'"{photo}" "{audio}"')
        self.key("{Enter}")
        photo_x, photo_y = self.point(photo.name, (128, 150, 426, 360))
        audio_x, audio_y = self.point(audio.name, (128, 150, 426, 360))
        # The media panel uses 136-pixel tiles in the supported editor geometry.
        self.click(248 if photo_x < 270 else 384, photo_y - 24)
        self.point("00:00:05:00", (140, 510, 430, 615))
        self.click(248 if audio_x < 270 else 384, audio_y - 24)

    def set_timing(self, plan: dict) -> int:
        self.click(1111, 418)  # Zoom out once from the native five-second photo view.
        self.point("00:05", (350, 428, 420, 460))
        end_frame = plan["audio"]["end_frame"]
        cut_frame = plan["after"]["start_frame"]
        end_x = round(182 + end_frame * 584 / 450)
        cut_x = round(182 + cut_frame * 584 / 450)
        if end_x > 990:
            raise RuntimeError("The timeline scale does not fit the supported window.")
        self.drag(375, 557, end_x, 557)
        self.click(cut_x, 442)
        self.click(207, 418)
        return cut_x

    def add_effects(self, cut_x: int) -> None:
        self.label("Transitions", (247, 36, 320, 79))
        self.click(221, 102)
        self.input("Flash White")
        self.key("{Enter}")
        x, y = self.point("Flash White", (130, 120, 425, 389))
        self.click(x, y - 45)
        # Preview/download the card first. Add at the playhead using the card's plus control.
        sleep(1)
        x, y = self.point("Flash White", (130, 120, 425, 389))
        self.click(215 if x < 240 else 319, y - 23)
        try:
            self.point("Create duplicate frames for transition", timeout=4)
        except RuntimeError:
            pass
        else:
            self.label("OK", (475, 275, 806, 453))
        self.click(cut_x, 567)
        self.point("Duration", (867, 80, 1150, 240))
        self.click(1212, 193)
        self.input("0.2")
        self.key("{Enter}")
        self.click(cut_x + 60, 559)
        self.label("Animation", (924, 34, 1009, 80))
        self.click(980, 137)
        self.input("Zoom In")
        self.key("{Enter}")
        x, y = self.point("Zoom In", (878, 176, 1265, 394))
        self.click(x, y - 35)

    def name_and_size(self, name: str) -> None:
        self.click(990, 490)
        self.label("Modify", (1130, 345, 1274, 394))
        self.point("Project settings")
        self.click(680, 171)
        self.input(name)
        self.click(846, 574)
        self.label("Custom", (580, 545, 863, 657))
        self.click(630, 587)
        self.input("1080")
        self.click(810, 587)
        self.input("1920")
        self.label("Save", (393, 641, 637, 720))

    def close_editor(self) -> None:
        editor = self._front()
        if not self.user32.PostMessageW(editor, 0x0010, 0, 0):
            raise RuntimeError("CapCut did not close the newly created editor.")
        self._wait_for_window_change(editor, "Projects")
        self.point("Projects")

    def _go_to_space(self, space: str) -> None:
        region = (0, 540, 235, 950)
        try:
            position = self.point(space, region, timeout=4)
        except RuntimeError:
            self.label("Spaces", (0, 540, 230, 810))
            position = self.point(space, region)
        self.click(*position)

    def verify_space(self, name: str, space: str) -> None:
        self._go_to_space(space)
        self.point(name, (225, 140, 1900, 1000), timeout=60)

    def upload(self, title: str, space: str, on_submit: Callable[[], object]) -> None:
        x, y = self.point(title, (230, 650, 1900, 1000))
        self.click(x, y - 35, right=True)
        self.label("Upload")
        target = self.point(space)
        on_submit()
        self.click(*target)
        self.verify_space(title, space)


def run_desktop_reveal(directory: Path, space: str, *, stage: Callable[[str], None] = lambda _: None) -> dict:
    """Import and edit an existing zero-credit run, then confirm it in the chosen Space."""
    if sys.platform != "win32":
        raise RuntimeError("CapCut Desktop automation needs Windows.")
    directory = directory.resolve()
    plan = _read(directory / "desktop_plan.json")
    space = space.strip()
    if not space:
        raise ValueError("Enter the exact name of the target CapCut Space.")
    if (plan.get("max_credits"), plan.get("width"), plan.get("height"), plan.get("fps")) != (0, 1080, 1920, 30):
        raise ValueError("This runner accepts zero-credit 1080×1920, 30 fps plans only.")
    audio = plan["audio"]
    cut = plan["after"]["start_frame"]
    length = audio["end_frame"]
    if length > 600:
        raise ValueError("The Desktop UI runner supports up to 20 seconds. The prepared timeline keeps the full "
                         "recording. Use the Februus ZIP workflow to import a full-length CapCut draft.")
    if not (300 <= length and 30 <= cut <= length - 30 and audio["start_frame"] == 0):
        raise ValueError("The plan must have continuous audio from time zero and an interior beat drop.")
    if plan["after"].get("optional_background"):
        raise ValueError("The zero-credit runner currently supports single-portrait reveals.")
    for name in (plan["replaceable_photo"], audio["file"]):
        if Path(name).name != name or not (directory / name).is_file():
            raise ValueError("Required import media is missing or outside the run folder.")
    installation = Path(os.environ["LOCALAPPDATA"]) / "CapCut"
    if not (installation / "Apps" / SUPPORTED_RELEASE / "CapCut.exe").is_file():
        raise RuntimeError(f"This Desktop recipe supports CapCut {SUPPORTED_RELEASE}.")
    projects = installation / "User Data" / "Projects" / "com.lveditor.draft"
    title = f"Februus {directory.name.rsplit('_', 1)[-1]}"
    run_draft = projects / title
    delivery_path = directory / RECEIPT
    with FileLock(directory / ".desktop.lock", timeout=0), TemporaryDirectory() as temp:
        if delivery_path.is_file():
            recorded = _read(delivery_path)
            if recorded.get("status") == "READY_TO_PUBLISH" and recorded.get("space") == space:
                return recorded
        desktop = DesktopReveal(installation, Path(temp) / "capcut.png")
        previous = desktop.user32.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
        try:
            desktop.wait_for_foreground(stage)
            if not (run_draft / "draft_content.json").is_file():
                stage("Đang mở draft mới trong CapCut")
                desktop.enter_editor()
                stage("Đang nhập ảnh và nhạc")
                desktop.import_media(directory, plan)
                stage("Đang cắt theo nhịp và áp hiệu ứng")
                cut_x = desktop.set_timing(plan)
                desktop.add_effects(cut_x)
                desktop.name_and_size(title)
                desktop.close_editor()
            stage("Verifying saved CapCut timeline")
            verify_native_reveal(_read(run_draft / "draft_content.json"), plan, directory)
            if delivery_path.is_file() and _read(delivery_path).get("status") in {"UPLOAD_STARTED", "READY_TO_PUBLISH"}:
                if _read(delivery_path).get("space") != space:
                    raise ValueError("This run is already associated with another Space.")
                stage("Checking existing cloud upload")
                desktop.verify_space(title, space)
            else:
                stage("Uploading to CapCut Space")
                desktop.upload(title, space,
                               lambda: _receipt(directory, status="UPLOAD_STARTED", space=space, project=title))
            return _receipt(directory, status="READY_TO_PUBLISH", space=space, project=title)
        finally:
            if previous:
                desktop.user32.SetThreadDpiAwarenessContext(previous)
