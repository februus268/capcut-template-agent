"""Portable edit vocabulary and curves used by each timeline exporter."""

import re
from dataclasses import dataclass
from math import exp, sin, tau
from typing import Literal, get_args
from unicodedata import combining, normalize

from PIL import Image

Transition = Literal[
    "hard_cut", "dissolve", "flash", "dip_to_black", "whip_left", "whip_right",
    "zoom_match", "pull_match", "roll_reveal", "push_up",
    "soft_zoom_blend", "sweep_down", "diagonal_left", "diagonal_right", "spin_out", "amber_wash",
    "slide_left", "slide_right", "drop_away", "lift_away", "sweep_northwest", "sweep_northeast",
    "sweep_southwest", "sweep_southeast", "roll_left", "roll_right", "zoom_through", "recede",
    "gentle_fade", "dip_to_navy", "dip_to_rose", "cream_wash", "cool_wash", "spring_exit",
    "prism_reveal", "shutter_reveal", "film_leak",
]
Motion = Literal[
    "none", "slow_zoom", "punch_in", "beat_pump", "drift_left", "drift_right",
    "tilt_pulse", "pull_back", "snap_pan", "lift",
    "soft_breathe", "detail_push", "arc_left", "arc_right", "glide_down", "impact_recoil",
    "diagonal_rise_left", "diagonal_rise_right", "diagonal_fall_left", "diagonal_fall_right",
    "glide_up", "hero_dolly", "micro_pull", "orbit_left", "orbit_right", "portrait_float",
    "detail_scan_left", "detail_scan_right", "handheld_sway", "bass_bounce", "step_zoom",
    "kick_left", "kick_right", "shutter_jolt",
    "reveal_push", "reveal_float", "reveal_settle",
]
TRANSITIONS = get_args(Transition)
MOTIONS = get_args(Motion)
FLASH_SECONDS = 0.08
BEAT_PUMP_SECONDS = 0.25
BEAT_ACCENT_FRAMES = 8
STANDARD_EDIT_VERSION = 2
TRANSITION_FILLS: dict[Transition, tuple[int, int, int]] = {
    "flash": (255, 255, 255),
    "dip_to_black": (0, 0, 0),
    "amber_wash": (255, 170, 90),
    "dip_to_navy": (15, 24, 43), "dip_to_rose": (54, 26, 39),
    "cream_wash": (255, 234, 200), "cool_wash": (183, 219, 255),
}
REVEAL_GRAPHICS: dict[Transition, tuple[tuple[int, int, int], tuple[int, int, int], float]] = {
    "prism_reveal": ((78, 126, 255), (236, 224, 255), 0.16),
    "shutter_reveal": ((135, 156, 200), (255, 248, 235), 0.085),
    "film_leak": ((255, 102, 50), (255, 220, 154), 0.33),
}
LIGHT_TRANSITIONS = frozenset({"flash", "amber_wash", "cream_wash", "cool_wash"})
ACCENT_TRANSITIONS = frozenset({
    "roll_reveal", "push_up", "sweep_down", "diagonal_left", "diagonal_right", "spin_out",
    "sweep_northwest", "sweep_northeast", "sweep_southwest", "sweep_southeast",
    "roll_left", "roll_right", "zoom_through", "spring_exit",
})

Edit = tuple[Transition, Motion]
THEME_EDITS: tuple[tuple[str, tuple[Edit, ...], tuple[Edit, ...]], ...] = (
    (r"khoe xe|sieu xe|o to|oto|xe hoi|xe may|review xe|car edits?|sneakers?|san pham|product",
     (("hard_cut", "detail_push"), ("soft_zoom_blend", "arc_right"), ("hard_cut", "arc_left"),
      ("slide_left", "detail_scan_right"), ("recede", "hero_dolly")),
     (("zoom_match", "impact_recoil"), ("zoom_through", "step_zoom"), ("diagonal_right", "arc_right"),
      ("dip_to_navy", "shutter_jolt"), ("slide_right", "kick_left"))),
    (r"the thao|bong da|bong ro|gym|workout|sports?|fitness|skate|dance|vu dao|dieu nhay|remix|edm|giat giat",
     (("hard_cut", "arc_left"), ("hard_cut", "detail_push"), ("slide_right", "diagonal_rise_left")),
     (("diagonal_left", "impact_recoil"), ("sweep_southeast", "bass_bounce"),
      ("spring_exit", "step_zoom"), ("roll_left", "kick_right"), ("sweep_northwest", "shutter_jolt"))),
    (r"thoi trang|outfit|ootd|streetwear|fashion|makeup|trang diem|lookbook",
     (("slide_left", "detail_scan_right"), ("lift_away", "glide_up"), ("hard_cut", "portrait_float"),
      ("drop_away", "diagonal_fall_left"), ("slide_right", "detail_scan_left")),
     (("roll_right", "step_zoom"), ("sweep_northeast", "kick_left"),
      ("cream_wash", "shutter_jolt"), ("sweep_southwest", "orbit_right"))),
    (r"du lich|di choi|road trip|travel|photo dump|vlogs?|recap|ca phe|quan cafe",
     (("soft_zoom_blend", "arc_left"), ("hard_cut", "glide_down"), ("dissolve", "arc_right"),
      ("slide_right", "handheld_sway"), ("lift_away", "diagonal_rise_right")),
     (("sweep_down", "lift"), ("cool_wash", "orbit_left"), ("soft_zoom_blend", "glide_down"))),
    (r"ky niem|dam cuoi|chill|tam trang|ballad|portrait|chan dung|weddings?|lyric",
     (("soft_zoom_blend", "soft_breathe"), ("hard_cut", "glide_down"), ("dissolve", "arc_left"),
      ("gentle_fade", "portrait_float"), ("dip_to_rose", "micro_pull")),
     (("dissolve", "soft_breathe"), ("hard_cut", "detail_push"), ("soft_zoom_blend", "glide_down"))),
)


@dataclass(frozen=True)
class Pose:
    scale: float = 1.0
    x: float = 0.0  # Fraction of half the canvas width, positive right.
    angle: float = 0.0
    opacity: float = 1.0
    y: float = 0.0  # Fraction of half the canvas height, positive up.


GLIDES: dict[Motion, tuple[Pose, Pose]] = {
    "reveal_push": (Pose(), Pose(1.06)),
    "reveal_float": (Pose(1.03, y=-0.012), Pose(1.06, y=0.024)),
    "reveal_settle": (Pose(1.035), Pose()),
    "diagonal_rise_left": (Pose(1.17, 0.07, y=-0.08), Pose(1.17, -0.07, y=0.08)),
    "diagonal_rise_right": (Pose(1.17, -0.07, y=-0.08), Pose(1.17, 0.07, y=0.08)),
    "diagonal_fall_left": (Pose(1.17, 0.07, y=0.08), Pose(1.17, -0.07, y=-0.08)),
    "diagonal_fall_right": (Pose(1.17, -0.07, y=0.08), Pose(1.17, 0.07, y=-0.08)),
    "glide_up": (Pose(1.14, y=-0.09), Pose(1.14, y=0.09)),
    "hero_dolly": (Pose(1.05, y=-0.02), Pose(1.24, y=0.09)),
    "micro_pull": (Pose(1.07), Pose(1.01)),
    "orbit_left": (Pose(1.20, 0.06, -1.7), Pose(1.20, -0.06, 1.7)),
    "orbit_right": (Pose(1.20, -0.06, 1.7), Pose(1.20, 0.06, -1.7)),
    "detail_scan_left": (Pose(1.24, 0.15), Pose(1.24, -0.15)),
    "detail_scan_right": (Pose(1.24, -0.15), Pose(1.24, 0.15)),
}
HIT_MOTIONS: dict[Motion, Pose] = {
    "bass_bounce": Pose(1.24, y=-0.09), "step_zoom": Pose(1.29),
    "kick_left": Pose(1.20, -0.15), "kick_right": Pose(1.20, 0.15),
    "shutter_jolt": Pose(1.23, 0.05, -2.8, y=0.08),
}
QUICK_MOTIONS = frozenset({"beat_pump", "tilt_pulse", "punch_in", "snap_pan", "impact_recoil", *HIT_MOTIONS})
ACCENT_MOTIONS = frozenset({"snap_pan", "impact_recoil", *HIT_MOTIONS})
ZOOM_MOTIONS = frozenset({"slow_zoom", "beat_pump", "punch_in", "step_zoom", "detail_push", "hero_dolly"})

EXIT_POSES: dict[Transition, Pose] = {
    "slide_left": Pose(1.01, -1.95), "slide_right": Pose(1.01, 1.95),
    "drop_away": Pose(1.04, y=-1.55), "lift_away": Pose(1.04, y=1.55),
    "sweep_northwest": Pose(1.14, -1.48, -5, y=1.14), "sweep_northeast": Pose(1.14, 1.48, 5, y=1.14),
    "sweep_southwest": Pose(1.14, -1.48, 5, y=-1.14), "sweep_southeast": Pose(1.14, 1.48, -5, y=-1.14),
    "roll_left": Pose(1.34, -0.34, -26), "roll_right": Pose(1.34, 0.34, 26),
    "zoom_through": Pose(1.76), "recede": Pose(0.70, y=0.12),
    "spring_exit": Pose(1.12, 1.65, 5, y=-0.24),
}
FADE_STRENGTH: dict[Transition, float] = {
    "dissolve": 0.83, "flash": 0.88, "dip_to_black": 0.84, "amber_wash": 0.42,
    "gentle_fade": 0.66, "dip_to_navy": 0.67, "dip_to_rose": 0.57,
    "cream_wash": 0.48, "cool_wash": 0.43,
}
BEAT_ACCENTS = (
    Pose(1.21), Pose(1.18, -0.12, y=0.04), Pose(1.19, angle=3.0),
    Pose(1.20, y=-0.13), Pose(1.18, 0.12, y=0.04), Pose(1.19, angle=-3.0),
)


def _interpolate(first: Pose, last: Pose, progress: float, *, opacity: float = 1.0) -> Pose:
    return Pose(
        scale=first.scale + (last.scale - first.scale) * progress,
        x=first.x + (last.x - first.x) * progress,
        y=first.y + (last.y - first.y) * progress,
        angle=first.angle + (last.angle - first.angle) * progress,
        opacity=opacity,
    )


def normalized_style(description: str) -> str:
    return "".join(
        char for char in normalize("NFKD", description.casefold().replace("đ", "d"))
        if not combining(char)
    )


def theme_edits(*descriptions: str) -> tuple[tuple[Edit, ...], tuple[Edit, ...]] | None:
    """Find the first matching theme, with the creator's wording checked first."""
    for description in descriptions:
        plain = normalized_style(description)
        for keywords, holds, accents in THEME_EDITS:
            if re.search(rf"\b(?:{keywords})\b", plain):
                return holds, accents
    return None


def reveal_graphic(transition: Transition, size: tuple[int, int]) -> Image.Image:
    """Draw an angled light band with a transparent falloff and no subject pixels."""
    edge, core, spread = REVEAL_GRAPHICS[transition]
    width, height = 135, 240
    pixels = []
    for y in range(height):
        for x in range(width):
            distance = abs(x / width - 0.46 + 0.29 * (y / height - 0.5))
            halo = exp(-0.5 * (distance / spread) ** 2)
            highlight = exp(-0.5 * (distance / (spread * 0.33)) ** 2)
            color = tuple(round(a + (b - a) * highlight) for a, b in zip(edge, core, strict=True))
            pixels.append((*color, round(255 * halo * (0.36 + 0.54 * highlight))))
    with Image.new("RGBA", (width, height)) as graphic:
        graphic.putdata(pixels)
        return graphic.resize(size, Image.Resampling.BICUBIC)


def beat_accent_pose(variation: int, frame: int) -> Pose:
    """Alternate zoom, kick, lift, and roll on a photo without adding cuts."""
    decay = max(0.0, 1 - frame / BEAT_ACCENT_FRAMES)**2
    return _interpolate(Pose(), BEAT_ACCENTS[variation % len(BEAT_ACCENTS)], decay)


def motion_pose(motion: Motion, elapsed: float, duration: float) -> Pose:
    position = min(1.0, elapsed / max(0.001, duration))
    eased = position**2 * (3.0 - 2.0 * position)
    if motion in GLIDES:
        first, last = GLIDES[motion]
        return _interpolate(first, last, eased)
    if motion in HIT_MOTIONS:
        attack = min(1.0, elapsed / BEAT_PUMP_SECONDS)
        if motion == "step_zoom":
            attack = int(attack * 4) / 4
        return _interpolate(HIT_MOTIONS[motion], Pose(1.03), 1.0 - (1.0 - attack)**2)
    if motion == "portrait_float":
        return Pose(1.07, y=0.035 * sin(tau * position / 2))
    if motion == "handheld_sway":
        return Pose(1.13, x=0.045 * sin(tau * position), y=0.035 * sin(tau * position / 2),
                    angle=1.4 * sin(tau * position))
    if motion == "none":
        return Pose()
    if motion == "beat_pump":
        decay = max(0.0, 1.0 - elapsed / BEAT_PUMP_SECONDS)
        drift = min(1.0, max(0.0, elapsed - BEAT_PUMP_SECONDS) / max(0.001, duration - BEAT_PUMP_SECONDS))
        return Pose(1.02 + 0.20 * decay**3 + 0.01 * drift)
    if motion in {"drift_left", "drift_right"}:
        direction = 1 if motion == "drift_right" else -1
        return Pose(1.10, direction * (eased - 0.5) * 0.12)
    if motion == "tilt_pulse":
        decay = max(0.0, 1 - elapsed / 0.25)
        return Pose(1.09 + 0.08 * decay, angle=2.3 * sin(tau * elapsed / 0.24) * decay)
    if motion == "pull_back":
        return Pose(1.13 - 0.12 * eased)
    if motion == "snap_pan":
        decay = max(0.0, 1.0 - elapsed / BEAT_PUMP_SECONDS)
        return Pose(1.10 + 0.04 * decay, x=-0.10 * decay**2)
    if motion == "lift":
        return Pose(1.10, y=(eased - 0.5) * 0.12)
    if motion == "soft_breathe":
        return Pose(1.02 + 0.04 * sin(tau * position / 2)**2)
    if motion == "detail_push":
        return Pose(1.03 + 0.12 * eased)
    if motion in {"arc_left", "arc_right"}:
        direction = -1 if motion == "arc_left" else 1
        return Pose(1.13, x=direction * (eased - 0.5) * 0.16, y=0.06 * sin(tau * position / 2))
    if motion == "glide_down":
        return Pose(1.10, y=(0.5 - eased) * 0.14)
    if motion == "impact_recoil":
        pulse = min(1.0, elapsed / BEAT_PUMP_SECONDS)
        return Pose(1.06 + 0.14 * (1.0 - pulse)**2, x=0.05 * sin(tau * pulse) * (1.0 - pulse))
    punch = 0.09 * max(0.0, 1.0 - elapsed / 0.20)**2 if motion == "punch_in" else 0.0
    return Pose(1.0 + 0.05 * eased + punch)


def transition_pose(transition: Transition, frame: int, frames: int) -> Pose:
    progress = min(1.0, frame / max(1, frames - 1))
    fade = 1.0 - progress
    if transition in REVEAL_GRAPHICS:
        travel = 1.0 - (1.0 - progress) ** 2
        if transition == "film_leak":
            return Pose(1.12, x=0.36 * travel, opacity=0.72 * fade)
        if transition == "shutter_reveal":
            return Pose(1.02, x=0.98 * travel, opacity=fade**1.4)
        return Pose(1.10, x=-0.84 * travel, opacity=fade**0.85)
    if transition in EXIT_POSES:
        travel = progress**2
        if transition == "spring_exit":
            travel -= 0.1 * sin(tau * progress)
        return _interpolate(Pose(), EXIT_POSES[transition], travel, opacity=fade**0.75)
    if transition in {"whip_left", "whip_right"}:
        direction = 1 if transition == "whip_right" else -1
        return Pose(1.06, direction * 1.15 * progress, opacity=(1.0 - progress)**0.75)
    if transition == "zoom_match":
        return Pose(1.0 + 0.38 * progress**2, opacity=1.0 - progress)
    if transition == "pull_match":
        return Pose(1.0 - 0.22 * progress**2, opacity=1.0 - progress)
    if transition == "roll_reveal":
        return Pose(1.0 + 0.19 * progress, angle=8.0 * progress, opacity=1.0 - progress)
    if transition == "push_up":
        return Pose(y=1.20 * progress, opacity=1.0 - progress)
    if transition == "soft_zoom_blend":
        return Pose(1.0 + 0.10 * progress**2, opacity=0.92 * fade)
    if transition == "sweep_down":
        return Pose(y=-1.20 * progress, opacity=fade)
    if transition in {"diagonal_left", "diagonal_right"}:
        direction = -1 if transition == "diagonal_left" else 1
        return Pose(1.06, x=direction * 1.05 * progress, y=0.65 * progress, opacity=fade**0.8)
    if transition == "spin_out":
        return Pose(1.0 + 0.25 * progress, angle=-20.0 * progress, opacity=fade)
    opacity = FADE_STRENGTH.get(transition, 0.0)
    return Pose(opacity=opacity * fade)
