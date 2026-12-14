"""Portable edit vocabulary and curves used by each timeline exporter."""

from dataclasses import dataclass
from math import sin, tau
from typing import Literal, get_args

Transition = Literal[
    "hard_cut", "dissolve", "flash", "dip_to_black", "whip_left", "whip_right",
    "zoom_match", "pull_match", "roll_reveal", "push_up",
]
Motion = Literal[
    "none", "slow_zoom", "punch_in", "beat_pump", "drift_left", "drift_right",
    "tilt_pulse", "pull_back", "snap_pan", "lift",
]
TRANSITIONS = get_args(Transition)
MOTIONS = get_args(Motion)
FLASH_SECONDS = 0.08
BEAT_PUMP_SECONDS = 0.25
QUICK_MOTIONS = frozenset({"beat_pump", "tilt_pulse", "punch_in", "snap_pan"})


@dataclass(frozen=True)
class Pose:
    scale: float = 1.0
    x: float = 0.0  # Fraction of half the canvas width, positive right.
    angle: float = 0.0
    opacity: float = 1.0
    y: float = 0.0  # Fraction of half the canvas height, positive up.


def motion_pose(motion: Motion, elapsed: float, duration: float) -> Pose:
    position = min(1.0, elapsed / max(0.001, duration))
    eased = position**2 * (3.0 - 2.0 * position)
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
    punch = 0.09 * max(0.0, 1.0 - elapsed / 0.20)**2 if motion == "punch_in" else 0.0
    return Pose(1.0 + 0.05 * eased + punch)


def transition_pose(transition: Transition, frame: int, frames: int) -> Pose:
    progress = min(1.0, frame / max(1, frames - 1))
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
    opacity = {"dissolve": 0.83, "flash": 0.88, "dip_to_black": 0.84}.get(transition, 0.0)
    return Pose(opacity=opacity * (1.0 - progress))
