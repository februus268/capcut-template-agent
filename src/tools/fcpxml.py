"""Write a portable, frame-aligned Final Cut Pro interchange timeline."""

from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote
from xml.etree.ElementTree import Element, SubElement, indent, tostring

from src.tools.edit_effects import QUICK_MOTIONS, Pose, motion_pose
from src.tools.timeline import Timeline, TimelineSlot

FCPXML_NAME = "timeline.fcpxml"


def _time(frame: int, fps: int) -> str:
    return f"{Fraction(frame, fps)}s"


def _keyframes(
    clip: Element, slot: TimelineSlot, fps: int, aspect: float,
) -> None:
    if slot.motion == "none":
        return
    length = slot.end_frame - slot.start_frame
    frames = {0, length // 4, length // 2, 3 * length // 4, length - 1}
    if slot.motion in QUICK_MOTIONS:
        frames.update(range(min(length, round(0.25 * fps) + 1)))
    poses = [(frame, motion_pose(slot.motion, frame / fps, length / fps)) for frame in sorted(frames)]
    transform = SubElement(clip, "adjust-transform")
    parameters: dict[str, Callable[[Pose], str]] = {"scale": lambda pose: f"{pose.scale:.5f} {pose.scale:.5f}"}
    if slot.motion in {"drift_left", "drift_right", "snap_pan", "lift"}:
        parameters["position"] = lambda pose: f"{pose.x * aspect * 50:.5f} {pose.y * 50:.5f}"
    if slot.motion == "tilt_pulse":
        parameters["rotation"] = lambda pose: f"{-pose.angle:.5f}"
    for name, format_value in parameters.items():
        parameter = SubElement(transform, "param", name=name)
        animation = SubElement(parameter, "keyframeAnimation")
        for frame, pose in poses:
            SubElement(animation, "keyframe", time=_time(frame, fps), value=format_value(pose), interp="linear")


def write_fcpxml(path: Path, timeline: Timeline) -> None:
    """Export replaceable slides and audio with motion and transition cues."""
    fps = timeline.fps
    duration = _time(timeline.slots[-1].end_frame, fps)
    root = Element("fcpxml", version="1.10")
    resources = SubElement(root, "resources")
    SubElement(resources, "format", id="r1", frameDuration=f"1/{fps}s", width=str(timeline.width),
               height=str(timeline.height), colorSpace="1-1-1 (Rec. 709)")
    audio = SubElement(resources, "asset", id="r2", name=timeline.audio, start="0s", duration=duration,
                       hasAudio="1")
    SubElement(audio, "media-rep", kind="original-media", src=f"./{quote(timeline.audio)}")
    library = SubElement(root, "library")
    event = SubElement(library, "event", name="CapCut Templates")
    project = SubElement(event, "project", name=timeline.theme)
    sequence = SubElement(project, "sequence", format="r1", duration=duration, tcStart="0s", tcFormat="NDF")
    spine = SubElement(sequence, "spine")
    for slot in timeline.slots:
        ref = f"r{slot.index + 2}"
        name = f"Slot {slot.index:02d}"
        still = SubElement(resources, "asset", id=ref, name=name, start="0s", hasVideo="1", format="r1")
        SubElement(still, "media-rep", kind="original-media", src=f"./{quote(slot.image)}")
        clip = SubElement(spine, "asset-clip", ref=ref, name=name, offset=_time(slot.start_frame, fps),
                          start="0s", duration=_time(slot.end_frame - slot.start_frame, fps))
        _keyframes(clip, slot, fps, timeline.width / timeline.height)
        if slot.index == 1:
            SubElement(clip, "asset-clip", ref="r2", lane="-1", offset="0s", start="0s",
                       duration=duration, name=timeline.audio, audioRole="music")
        if slot.transition_frames:
            SubElement(clip, "marker", start="0s", duration=_time(slot.transition_frames, fps),
                       value=slot.transition.replace("_", " "))
    indent(root)
    path.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
                    + tostring(root, encoding="unicode") + "\n", encoding="utf-8")
