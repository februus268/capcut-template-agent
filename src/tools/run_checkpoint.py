"""Store the inputs required to resume rendering or delivery."""

import json
import re
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory, mkdtemp
from typing import NotRequired, TypedDict

from pydantic import TypeAdapter

from src.schemas.state import AgentState

STATE = TypeAdapter(AgentState)


class DeliveryRecord(TypedDict):
    archive: str
    upload: str
    caption: str
    message_id: int | None
    ai_prompt_reply: NotRequired[str]
    ai_prompt_message_id: NotRequired[int]


RECORD = TypeAdapter(DeliveryRecord)


def delivery_complete(record: DeliveryRecord | None) -> bool:
    return bool(record and record["message_id"] is not None and (
        not record.get("ai_prompt_reply") or record.get("ai_prompt_message_id") is not None
    ))


def atomic_text(path: Path, value: str) -> None:
    with TemporaryDirectory(dir=path.parent, prefix=".save-") as temp:
        stage = Path(temp) / path.name
        stage.write_text(value, encoding="utf-8")
        stage.replace(path)


def new_run_directory(output: Path) -> Path:
    runs = output / ".runs"
    runs.mkdir(parents=True, exist_ok=True)
    return Path(mkdtemp(dir=runs, prefix="run-"))


def save_render_checkpoint(state: AgentState, default_output: Path) -> AgentState:
    output = Path(state.get("output_dir", default_output)).resolve()
    runs = output / ".runs"
    runs.mkdir(parents=True, exist_ok=True)
    directory = state.get("run_dir") or new_run_directory(output)
    directory.mkdir(exist_ok=True)
    path = directory / "state.json"
    audio_snapshot = directory / "source.mp3"
    if Path(state["audio_path"]).resolve() != audio_snapshot:
        copyfile(state["audio_path"], audio_snapshot)
    asset_dir = state.get("asset_dir")
    created_asset_dir = asset_dir is None
    if asset_dir is None:
        asset_dir = Path(mkdtemp(dir=output, prefix="capcut_"))
    update: AgentState = {
        "audio_path": audio_snapshot, "run_dir": directory, "asset_dir": asset_dir, "output_dir": output,
    }
    if source := state.get("lyric_background_source"):
        snapshot = directory / f"lyric-source{source.suffix.lower()}"
        if source.resolve() != snapshot:
            with TemporaryDirectory(dir=directory, prefix=".video-source-") as temp:
                staged_video = Path(temp) / snapshot.name
                copyfile(source, staged_video)
                staged_video.replace(snapshot)
        update["lyric_background_source"] = snapshot
    value = {**state, **update}
    try:
        atomic_text(path, STATE.dump_json(value, indent=2).decode("utf-8"))
    except OSError:
        if created_asset_dir:
            asset_dir.rmdir()
        raise
    return update


def load_render_checkpoint(directory: Path) -> AgentState:
    state = STATE.validate_json((directory / "state.json").read_bytes())
    output = directory.parent.parent
    asset_dir = state.get("asset_dir")
    video_source = state.get("lyric_background_source")
    if (
        directory.parent.name != ".runs"
        or state.get("run_dir") != directory
        or Path(state.get("output_dir", "")) != output
        or Path(state.get("audio_path", "")) != directory / "source.mp3"
        or (video_source is not None and (video_source.parent != directory or
                                        video_source.name not in {"lyric-source.mp4", "lyric-source.mov"}))
        or asset_dir is None or asset_dir.parent != output or asset_dir.resolve() != asset_dir
        or not re.fullmatch(r"capcut_[a-z0-9_]{8}", asset_dir.name)
    ):
        raise ValueError(f"Invalid render checkpoint paths in {directory}.")
    return state


def read_delivery(directory: Path) -> DeliveryRecord | None:
    path = directory / "delivery.json"
    if not path.is_file():
        return None
    record = RECORD.validate_json(path.read_bytes(), strict=True)
    if any(not name.endswith(".zip") or Path(name).name != name
           for name in (record["archive"], record["upload"])):
        raise ValueError(f"Invalid delivery archive names in {directory}.")
    return record


def save_delivery(directory: Path, record: DeliveryRecord) -> None:
    atomic_text(directory / "delivery.json", json.dumps(record, ensure_ascii=False, indent=2) + "\n")
