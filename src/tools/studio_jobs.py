"""Local Streamlit jobs backed by the production LangGraph and run receipts."""

import logging
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Lock, Thread

import requests
from dotenv import load_dotenv

from src.schemas.state import AgentState
from src.tools.run_checkpoint import load_render_checkpoint, new_run_directory, read_delivery

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "output"
STAGES = ("trend_hunter", "beat_analyzer", "director", "critic", "asset_builder", "packager_delivery")
logger = logging.getLogger(__name__)


@dataclass
class StudioJob:
    directory: Path
    request: AgentState = field(default_factory=dict)
    stages: dict[str, str] = field(default_factory=dict)
    running: bool = False
    error: str = ""
    draft_path: Path | None = None


def router_available() -> bool:
    load_dotenv(ROOT / ".env")
    base = os.getenv("OPENAI_BASE_URL", "").strip().rstrip("/")
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not base or not key:
        return False
    try:
        with requests.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"},
                          timeout=(1, 2), allow_redirects=False) as response:
            return 200 <= response.status_code < 300
    except requests.RequestException:
        return False


def checkpoint(directory: Path) -> AgentState:
    try:
        return load_render_checkpoint(directory)
    except (OSError, ValueError):
        return {}


def bundle_path(directory: Path) -> Path | None:
    receipt = read_delivery(directory)
    if receipt:
        output = directory.parent.parent
        for path in (directory / receipt["upload"], output / receipt["upload"], output / receipt["archive"]):
            if path.is_file():
                return path
    return None


class StudioJobs:
    def __init__(self) -> None:
        self._lock = Lock()
        self._jobs: dict[Path, StudioJob] = {}

    def recent(self) -> list[Path]:
        directories = [path for path in (OUTPUT / ".runs").glob("*") if (path / "state.json").is_file()]
        return sorted(directories, key=lambda path: (path / "state.json").stat().st_mtime, reverse=True)[:12]

    def snapshot(self, directory: Path) -> StudioJob:
        with self._lock:
            if job := self._jobs.get(directory):
                return replace(job, stages=job.stages.copy())
        stages = self._saved_stages(directory)
        return StudioJob(directory, stages=stages)

    @staticmethod
    def _saved_stages(directory: Path) -> dict[str, str]:
        state = checkpoint(directory)
        if not state:
            return {}
        stages = dict.fromkeys(STAGES[:4] if state.get("blueprint") else STAGES[:2], "done")
        if receipt := read_delivery(directory):
            stages["asset_builder"] = "done"
            if receipt["message_id"] is not None:
                stages["packager_delivery"] = "done"
        return stages

    def start(
        self, request: AgentState | None = None, *, directory: Path | None = None,
        approve_image_count: int | None = None,
        approve_music: bool = False,
        lyric_upload: tuple[str, memoryview] | None = None,
    ) -> Path:
        with self._lock:
            if any(job.running for job in self._jobs.values()):
                raise RuntimeError("Một lượt đang chạy. Chờ lượt đó kết thúc.")
            if directory is None:
                directory = new_run_directory(OUTPUT)
            if lyric_upload is not None:
                suffix, data = lyric_upload
                if suffix not in {".mp4", ".mov"} or not data:
                    raise ValueError("Chọn một video nền MP4 hoặc MOV.")
                source = directory / f"lyric-source{suffix}"
                source.write_bytes(data)
                request = {**(request or {}), "lyric_background_source": source}
            previous = self._jobs.get(directory)
            job = StudioJob(directory, request or (previous.request if previous else {}),
                            self._saved_stages(directory), running=True)
            self._jobs[directory] = job
        Thread(target=self._run, args=(job, approve_image_count, approve_music), daemon=True,
               name=f"studio-{directory.name}").start()
        return directory

    def _run(self, job: StudioJob, approve_image_count: int | None, approve_music: bool = False) -> None:
        def stage(name: str, status: str) -> None:
            with self._lock:
                job.stages[name] = status

        try:
            from src.graph.workflow import run_workflow

            load_dotenv(ROOT / ".env")
            result = run_workflow(
                {**job.request, "run_dir": job.directory, "open_capcut_after_delivery": True},
                on_stage=stage, approve_image_count=approve_image_count, approve_music=approve_music,
            )
            if (os.name == "nt" and result.get("template_kind") == "capcut_ai"
                    and result.get("telegram_message_id") is not None):
                from src.tools.capcut_draft import open_delivered_bundle

                bundle = result.get("capcut_import_zip")
                if bundle is None:
                    raise RuntimeError("Đã gửi Telegram. Tải ZIP từ Telegram để nhập draft CapCut.")
                try:
                    draft = open_delivered_bundle(bundle)
                except Exception as exc:
                    raise RuntimeError(f"Đã gửi Telegram. Chưa mở được draft CapCut. {exc}") from exc
                with self._lock:
                    job.draft_path = draft
        except Exception as exc:
            with self._lock:
                error = str(exc)
                for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "POLLINATIONS_API_KEY", "TELEGRAM_BOT_TOKEN"):
                    if secret := os.getenv(name):
                        error = error.replace(secret, "[ẩn]")
                job.error = error[:1500] or type(exc).__name__
                logger.warning("Studio run %s failed (%s)", job.directory.name, type(exc).__name__)
        finally:
            with self._lock:
                job.running = False
