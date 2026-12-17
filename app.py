"""Februus, the local creator workspace for the CapCut pipeline."""

import os
import re
from html import escape
from pathlib import Path
from shutil import copyfileobj
from subprocess import SubprocessError
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import streamlit as st

from src.schemas.state import AgentState
from src.tools.capcut_ai import AI_HANDOFF_NAME, CapCutAIHandoff
from src.tools.fcpxml import FCPXML_NAME
from src.tools.lyrics import parse_lyrics
from src.tools.run_checkpoint import read_delivery
from src.tools.studio_jobs import ROOT, StudioJobs, bundle_path, checkpoint, router_available

STAGE_LABELS = (
    ("trend_hunter", ("Tìm trend", "Find a trend"), ("Chọn âm thanh và lấy ngữ cảnh", "Select audio and gather context")),
    ("beat_analyzer", ("Phân tích nhịp", "Analyze the beat"), ("Xác định đoạn cao trào và mốc cắt", "Find the peak section and cut points")),
    ("director", ("Lên kịch bản", "Plan the edit"), ("Chọn phong cách, cảnh và hiệu ứng", "Choose the style, scenes and effects")),
    ("critic", ("Rà soát", "Review"), ("Kiểm tra câu chữ và cấu trúc", "Check the wording and structure")),
    ("asset_builder", ("Dựng bản xem trước", "Render the preview"), ("Tạo ảnh, nhạc và timeline", "Build images, audio and the timeline")),
    ("packager_delivery", ("Đóng gói & gửi", "Package and deliver"), ("Tạo ZIP và xác nhận qua Telegram", "Create the ZIP and confirm Telegram delivery")),
)
SOURCES = {"auto": ("Tự động", "Auto"), "link": ("Dán link", "Paste a link")}
SLOT_IMAGE = re.compile(r"(\d+)_slot\.(png|jpe?g)", re.IGNORECASE)
TEMPLATE_TYPES = {"standard": ("Mẫu thường", "Standard template"), "capcut_ai": ("Mẫu AI", "AI template")}
STYLES = {"trend": ("Theo xu hướng", "Trend-based"), "lyrics": ("Lời bài hát", "Lyrics"),
          "lyrics_clip": ("Lyric · 1 video nền", "Lyrics · one background video")}
AI_MEDIA = {"auto": ("Tự động theo trend", "Auto by trend"), "image": ("Ảnh AI", "AI image"),
            "video": ("Video AI từ ảnh", "AI video from photo")}
SUGGESTIONS = {
    "photos": (("Photo dump", "Photo dump"), "Photo dump Sài Gòn sau mưa, nhịp nhanh, chữ chỉ ở cảnh đầu."),
    "transform": (("Biến hình", "Transformation"), "Biến hình thành nhân vật cyberpunk ở cú drop, giữ gương mặt và dáng đứng."),
    "beat": (("Cắt theo beat", "Beat cuts"), "Ghép ảnh theo tiếng trống, thêm whip và zoom ở nhịp nhấn."),
}
JOB_STATES = {"waiting": ("○", ("Đang chờ", "Waiting")), "running": ("◉", ("Đang chạy", "Running")),
              "done": ("✓", ("Hoàn tất", "Done")), "failed": ("!", ("Có lỗi", "Failed"))}
PHOTO_REASONS = {
    "Mẫu lời bài hát": "Lyrics template",
    "Showcase nhiều góc": "Multi-angle showcase",
    "Photo dump hoặc recap": "Photo dump or recap",
    "Ít ảnh, giữ cảnh lâu hơn": "Fewer photos, longer holds",
    "Theo độ dài và nhịp nhạc": "Based on track length and rhythm",
}

st.set_page_config(page_title="Februus — Automated Template Studio", page_icon=":material/movie_edit:", layout="wide")
st.html(ROOT / "src" / "studio.css")


def tr(vi: str, en: str) -> str:
    return en if st.session_state.get("lang") == "en" else vi


@st.cache_resource
def _cached_jobs(implementation_id: int) -> StudioJobs:
    return StudioJobs()


def jobs() -> StudioJobs:
    # A source reload can leave the previous job manager in Streamlit's cache.
    return _cached_jobs(id(StudioJobs))


@st.cache_data(ttl=10, show_spinner=False)
def connected() -> bool:
    return router_available()


@st.fragment(run_every="12s")
def health() -> None:
    online = connected()
    status = tr("Đã kết nối", "Connected") if online else tr("Mất kết nối", "Offline")
    st.html(f'<div class="router {"online" if online else "offline"}"><i></i>9router · {status}</div>')


def submit() -> None:
    from src.agents.trend_hunter import _validate_custom_url

    idea = st.session_state.get("idea", "").strip()
    url = st.session_state.get("url", "").strip() if st.session_state.mode == "link" else ""
    if not url and (match := re.search(r"https?://[^\s<>]+", idea)):
        url = match.group().rstrip(".,;!)]")
        idea = idea.replace(match.group(), "", 1).strip()
    try:
        if url:
            try:
                _validate_custom_url(url)
            except ValueError:
                raise ValueError(tr("Dùng link đầy đủ của một video YouTube hoặc TikTok.",
                                    "Use a full YouTube or TikTok video link.")) from None
        elif st.session_state.mode == "link":
            raise ValueError(tr("Dán link YouTube hoặc TikTok để bắt đầu.",
                                "Paste a YouTube or TikTok link to begin."))
        request: AgentState = {"custom_url": url, "custom_idea": idea, "review_music": True}
        lyric_upload = None
        style = st.session_state.get("standard_style")
        if st.session_state.template_kind == "capcut_ai":
            request["template_kind"] = "capcut_ai"
            if (media := st.session_state.get("ai_media")) in ("image", "video"):
                request["capcut_ai_media"] = media
        else:
            request["review_image_count"] = style != "lyrics_clip"
        if request.get("template_kind") != "capcut_ai" and style in {"lyrics", "lyrics_clip"}:
            if style == "lyrics_clip":
                background = st.session_state.get("lyric_background")
                if background is None:
                    raise ValueError(tr("Tải lên một video nền MP4 hoặc MOV.", "Upload one MP4 or MOV background video."))
                lyric_upload = (Path(background.name).suffix.lower(), background.getbuffer())
            lyrics = st.session_state.get("lyrics_file")
            request["forced_archetype"] = "lyric_vibe"
            if lyrics is not None:
                if not url:
                    raise ValueError(tr("Khi dùng tệp lời riêng, dán link đúng bản nhạc để giữ khớp thời gian.",
                                        "Paste the link to the matching recording when supplying a lyrics file."))
                request["lyric_cues"] = parse_lyrics(lyrics.name, lyrics.getvalue())
            else:
                song = st.session_state.get("lyric_song", "").strip()
                if not song and (match := re.fullmatch(r"(?:bài hát|bài|song)\s*[:–-]?\s+(.+)", idea, flags=re.I)):
                    song = match[1].strip()
                request.update(auto_lyrics=True, lyric_song=song)
        run = jobs().start(request, lyric_upload=lyric_upload) if lyric_upload else jobs().start(request)
    except (OSError, ValueError, RuntimeError) as exc:
        st.session_state.input_error = str(exc)
        return
    st.session_state.active_run = run
    st.session_state.input_error = ""
    st.session_state.conversation = (idea, url)
    st.session_state.idea = ""


def select_run(directory: Path) -> None:
    st.session_state.active_run = directory
    st.session_state.pop("conversation", None)


@st.cache_data(max_entries=8, show_spinner=False)
def zip_member(path: Path, revision: int, name: str) -> bytes | None:
    with ZipFile(path) as bundle:
        try:
            return bundle.read(name)
        except KeyError:
            return None


@st.cache_data(max_entries=16, show_spinner=False)
def zip_scenes(path: Path, revision: int) -> list[str]:
    with ZipFile(path) as bundle:
        return [name for name in bundle.namelist() if SLOT_IMAGE.fullmatch(name)]


@st.cache_resource(max_entries=2, show_spinner=False)
def zip_bytes(path: Path, revision: int) -> bytes:
    return path.read_bytes()


def render_storyboard(state: AgentState) -> None:
    blueprint = state.get("blueprint")
    slots = state.get("slots", [])
    if not blueprint or not slots:
        return
    scenes = {scene.slot_index: scene for scene in blueprint.scenes}
    clip_start = slots[0].start_time
    duration = slots[-1].end_time - clip_start
    minutes, tenths = divmod(round(duration * 10), 600)
    count = tr(f"{len(slots)} cảnh", f"{len(slots)} scenes")
    blocks = "".join(
        f'<i style="flex-grow:{slot.duration:.6f}"></i>' for slot in slots
    )
    st.html(
        f'<div class="section-heading"><h3>Storyboard</h3><span>{count} · {duration:.1f}s</span></div>'
        f'<div class="cut-overview" aria-hidden="true"><div>{blocks}</div>'
        f'<span>0:00</span><span>{minutes}:{tenths / 10:04.1f}</span></div>'
    )
    rows: list[str] = []
    for slot in slots:
        scene = scenes.get(slot.index)
        if scene is None:
            continue
        start, end = slot.start_time - clip_start, slot.end_time - clip_start
        hook = f'<small>{escape(scene.text_hook_vi)}</small>' if scene.text_hook_vi.strip() else ""
        rows.append(
            f'<li><span class="slot-number">{slot.index:02d}</span>'
            f'<div><strong>{escape(scene.description)}</strong>{hook}</div>'
            f'<time>{start:.2f}–{end:.2f}s</time></li>'
        )
    label = tr("Các cảnh theo thứ tự", "Scenes in order")
    st.html(f'<ol class="storyboard" tabindex="0" aria-label="{label}">{"".join(rows)}</ol>')
    if blueprint.seo_titles or blueprint.seo_hashtags:
        with st.expander("CapCut SEO", icon=":material/search:", key="seo_details"):
            st.code("\n".join([*blueprint.seo_titles, " ".join(blueprint.seo_hashtags)]).strip(), language=None,
                    wrap_lines=True)


def open_draft(archive: Path, *, editor: bool = False) -> None:
    from src.tools.capcut_draft import default_draft_root, import_capcut_bundle, open_delivered_bundle

    if os.name != "nt":
        st.info(tr("Mở thư mục draft cần CapCut Desktop trên máy Windows.",
                   "Opening the draft folder requires CapCut Desktop on Windows."))
        return
    try:
        if editor:
            with st.spinner(tr("Đang mở draft trong CapCut…", "Opening the draft in CapCut…")):
                open_delivered_bundle(archive)
            return
        draft, registered = import_capcut_bundle(archive, default_draft_root(), launch=False)
        os.startfile(str(draft))
        if not registered:
            st.info(tr("Đã lưu draft. Đóng CapCut rồi bấm lại để thêm draft vào Projects.",
                       "Draft saved. Close CapCut and click again to add it to Projects."))
    except (OSError, RuntimeError, ValueError, BadZipFile, KeyError, SubprocessError) as exc:
        st.error(f"{tr('Chưa mở được draft.', 'Could not open the draft.')} {exc}")


@st.fragment
def import_draft_panel() -> None:
    with st.expander(tr("Nhập ZIP vào CapCut", "Import ZIP into CapCut"), icon=":material/file_upload:"):
        if os.name != "nt":
            st.info(tr("Mở Februus trên máy Windows có CapCut Desktop để nhập draft.",
                       "Open Februus on a Windows PC with CapCut Desktop to import a draft."))
            return
        st.caption(tr("Chọn hoặc kéo thả ZIP từ Telegram. Đóng CapCut trước khi nhập để draft hiện trong Projects.",
                      "Choose or drop the ZIP from Telegram. Close CapCut before importing so the draft appears in Projects."))
        upload = st.file_uploader(tr("Tệp ZIP của Februus", "Februus ZIP file"), type=["zip"], key="capcut_import_zip")
        submitted = st.button(tr("Nhập draft", "Import draft"), key="import_draft", type="primary", width="stretch",
                              disabled=upload is None)
        if not submitted or upload is None:
            return

        from src.tools.capcut_draft import default_draft_root, import_capcut_bundle

        try:
            with st.spinner(tr("Đang nhập draft vào CapCut…", "Importing draft into CapCut…")), TemporaryDirectory(prefix="februus-import-") as folder:
                bundle = Path(folder) / "bundle.zip"
                upload.seek(0)
                with bundle.open("wb") as destination:
                    copyfileobj(upload, destination)
                _, registered = import_capcut_bundle(bundle, default_draft_root())
        except BadZipFile:
            st.error(tr("Tệp ZIP bị lỗi. Hãy tải lại gói ZIP từ Telegram.",
                        "The ZIP is invalid. Download a fresh copy from Telegram."))
        except (OSError, RuntimeError, ValueError, KeyError, SubprocessError) as exc:
            st.error(f"{tr('Chưa nhập được draft.', 'Could not import the draft.')} {exc}")
        else:
            if registered:
                st.success(tr("Đã thêm draft vào CapCut Desktop → Projects.",
                              "Draft added to CapCut Desktop → Projects."))
            else:
                st.warning(tr("Đã lưu draft. Đóng CapCut rồi bấm Nhập draft lại để thêm vào Projects.",
                              "Draft saved. Close CapCut and click Import draft again to add it to Projects."))


@st.cache_data(max_entries=8, show_spinner=False)
def music_preview(source: Path, revision: int, start: float, end: float) -> tuple[bytes, str]:
    from src.tools.asset_builder import _prepare_audio

    with TemporaryDirectory(prefix="februus-music-review-") as temporary:
        audio = _prepare_audio(source, Path(temporary), start, end)
        return audio.read_bytes(), "audio/wav" if audio.suffix == ".wav" else "audio/mpeg"


def review_music_excerpt(state: AgentState) -> bool:
    slots = state["slots"]
    start, end = slots[0].start_time, slots[-1].end_time
    source = Path(state["audio_path"])
    track = state.get("trend_track")
    title = track.title if track else source.name
    st.text(title)
    details = [tr(f"Đoạn gốc {start:.2f}–{end:.2f} giây", f"Source excerpt {start:.2f}–{end:.2f} seconds")]
    if bpm := state.get("bpm"):
        details.append(f"{bpm:.0f} BPM")
    drop = state.get("main_drop_timestamp")
    if drop is not None and start <= drop < end:
        details.append(tr(f"Điểm nhấn ở {drop - start:.2f} giây", f"Beat accent at {drop - start:.2f} seconds"))
    if origin := state.get("trend_source"):
        details.append(origin)
    st.caption(" · ".join(details))
    try:
        preview, mime = music_preview(source, source.stat().st_mtime_ns, start, end)
    except (OSError, RuntimeError, ValueError):
        st.error(tr("Không phát được đoạn nhạc đã lưu. Hãy phân tích lại nguồn ở phần cấu hình.",
                    "The saved excerpt could not be played. Analyze the source again in the setup panel."))
        return False
    st.audio(preview, format=mime, alt=tr(f"Nghe đoạn sẽ dùng của {title}", f"Listen to the selected excerpt of {title}"))
    if url := state.get("trend_url"):
        st.link_button(tr("Mở nguồn nhạc", "Open recording source"), url)
    st.caption(tr("Nghe để xác nhận đúng bài, đúng bản phối và đúng đoạn. Nếu chưa đúng, đổi nguồn ở bên trái và phân tích lại.",
                  "Listen to confirm the song, version, and excerpt. To change it, pick another source in the setup panel and analyze again."))
    return True


def choose_photo_count(directory: Path, state: AgentState, *, running: bool) -> int:
    from src.tools.beat_analyzer import suggest_image_count

    suggested, reason = suggest_image_count(state)
    count = st.selectbox(
        tr("Số ảnh", "Photo count"), [0, *range(2, len(state["slots"]) + 1)],
        format_func=lambda option: (tr(f"Tự động · {suggested} ảnh", f"Auto · {suggested} photos")
                                    if option == 0 else tr(f"{option} ảnh", f"{option} photos")),
        key=f"photo-count-{directory.name}", disabled=running, required=True,
    )
    detail = tr(reason, PHOTO_REASONS.get(reason, reason)) if not count else tr("Số ảnh bạn chọn", "Your photo count")
    photo_count = count or suggested
    st.caption(tr(f"{photo_count} ô thay ảnh · {detail}", f"{photo_count} replaceable slots · {detail}"))
    return photo_count


def review_inputs(directory: Path, state: AgentState, *, music: bool, photos: bool, running: bool) -> None:
    with st.container(key="photo_review", gap="small"):
        st.subheader(tr("Duyệt nhạc", "Review music") if music else tr("Duyệt số ảnh", "Review photo count"))
        preview_ready = review_music_excerpt(state) if music else True
        if not music and (theme := state.get("theme")):
            st.text(theme)
        photo_count = choose_photo_count(directory, state, running=running) if photos else None
        label = tr("Xác nhận nhạc và dựng", "Confirm music and render") if music else tr("Xác nhận và dựng", "Confirm and render")
        if st.button(label, key=f"approve-photos-{directory.name}", type="primary",
                     width="stretch", disabled=running or not preview_ready):
            try:
                jobs().start(directory=directory, approve_image_count=photo_count, approve_music=music)
                st.rerun()
            except (OSError, RuntimeError, ValueError) as exc:
                st.error(str(exc))


@st.fragment(run_every="2s")
def production() -> None:
    directory = st.session_state.get("active_run")
    job = jobs().snapshot(directory) if directory else None
    state: AgentState = checkpoint(directory) if directory else {}
    receipt = read_delivery(directory) if directory else None
    complete = bool(receipt and receipt["message_id"] is not None)
    music_pending = bool(state.get("review_music") and state.get("slots") and not state.get("approved_music"))
    photos_pending = bool(state.get("review_image_count") and state.get("slots")
                          and not state.get("approved_image_count"))
    review_pending = music_pending or photos_pending
    stage_states = job.stages if job else {}
    statuses = ["done" if complete else stage_states.get(stage, "waiting") for stage, _, _ in STAGE_LABELS]
    finished = statuses.count("done")
    running = bool(job and job.running)
    if complete:
        phase, summary = "complete", tr("Đã gửi ZIP qua Telegram", "ZIP sent to Telegram")
    elif job and job.error:
        phase, summary = "failed", tr("Lượt chạy cần xử lý", "Run needs attention")
    elif review_pending and not running:
        phase = "review"
        summary = (tr("Chờ bạn duyệt nhạc", "Awaiting music approval") if music_pending else
                   tr("Chờ bạn duyệt số ảnh", "Awaiting photo count approval"))
    elif running:
        phase, summary = "running", tr("Đang tạo mẫu", "Creating the template")
    else:
        phase = "waiting"
        summary = tr("Sẵn sàng tạo mẫu", "Ready to create") if directory is None else tr("Đang chờ tiếp tục", "Waiting to resume")
    signature = (directory, phase, tuple(statuses))
    changed = st.session_state.get("pipeline_signature") != signature
    st.session_state.pipeline_signature = signature
    entrance = " phase-enter" if changed else ""
    with st.container(key="production", gap="medium"):
        st.html(f'<div class="panel-heading"><h2>{tr("Tiến trình tạo mẫu", "Template progress")}</h2></div>')
        segments = "".join(f'<i class="{status}"></i>' for status in statuses)
        progress = f"{finished}/{len(statuses)} {tr('bước', 'steps')}"
        st.html(
            f'<div class="pipeline-status {phase}{entrance}">'
            f'<div class="pipeline-meta" role="status"><strong>{summary}</strong>'
            f'<span>{progress}</span></div>'
            f'<div class="pipeline-meter" aria-hidden="true">{segments}</div></div>'
        )
        if job and job.error:
            st.error(job.error)
        if directory and review_pending:
            review_inputs(directory, state, music=music_pending, photos=photos_pending, running=running)
        rows: list[str] = []
        for (_, label, description), status in zip(STAGE_LABELS, statuses, strict=True):
            icon, status_text = JOB_STATES[status]
            active = entrance if status == "running" else ""
            detail = f"<small>{tr(*description)}</small>" if status == "running" else ""
            current = ' aria-current="step"' if status == "running" else ""
            rows.append(f'<li class="stage {status}{active}"{current}><b class="stage-icon" aria-hidden="true">{icon}</b>'
                        f'<div><strong>{tr(*label)}</strong>{detail}</div><span>{tr(*status_text)}</span></li>')
        steps_label = tr("Các bước tạo mẫu", "Template creation steps")
        st.html(f'<ol class="stepper" aria-label="{steps_label}">{"".join(rows)}</ol>')
        if job and not review_pending and not job.running and not complete and (job.error or state):
            action = (tr("Thử lại từ bước lỗi", "Retry from failed step") if job.error
                      else tr("Tiếp tục lượt chạy", "Resume run"))
            if st.button(action, icon=":material/refresh:", key="retry", type="primary"):
                try:
                    jobs().start(directory=directory)
                    st.rerun()
                except (OSError, RuntimeError, ValueError) as exc:
                    st.error(str(exc))
        if count := state.get("approved_image_count"):
            st.caption(tr(f"Đã xác nhận {count} ô thay ảnh.", f"Confirmed {count} replaceable slots."))
        if state.get("approved_music"):
            st.caption(tr("Đã xác nhận đoạn nhạc.", "Music excerpt confirmed."))
        if selection := state.get("edit_selection"):
            names = {
                "director": tr("Bản Director", "Director's edit"),
                "beat_accents": tr("Nhấn theo beat", "Beat accents"),
                "clean_holds": tr("Giữ cảnh, ít hiệu ứng", "Clean holds"),
            }
            st.caption(tr(f"Phương án dựng · {names[selection.profile]}", f"Selected edit · {names[selection.profile]}"))
        render_storyboard(state)


def render_monitor(
    archive: Path | None, revision: int, asset_dir: Path | None, *, video: bool, run_key: str,
) -> None:
    media: bytes | None = None
    scene_number: int | None = None
    try:
        if video:
            media = zip_member(archive, revision, "preview_video.mp4") if archive else None
            if media is None and asset_dir and (local := asset_dir / "preview_video.mp4").is_file():
                media = local.read_bytes()
        else:
            local_scenes = {}
            archive_scenes = {}
            if asset_dir and asset_dir.is_dir():
                for path in sorted(asset_dir.glob("*_slot.*")):
                    if (match := SLOT_IMAGE.fullmatch(path.name)) and path.is_file():
                        local_scenes[int(match[1])] = path
            if archive:
                archive_scenes = {int(name.split("_", 1)[0]): name for name in zip_scenes(archive, revision)}
            scenes = sorted(local_scenes.keys() | archive_scenes.keys())
            if scenes:
                scene_number = st.selectbox(
                    tr("Cảnh xem trước", "Preview scene"), scenes,
                    format_func=lambda number: tr(f"Cảnh {number:02d}", f"Scene {number:02d}"),
                    key=f"preview_scene_{run_key}",
                )
                if archive and scene_number in archive_scenes:
                    media = zip_member(archive, revision, archive_scenes[scene_number])
                elif scene_number in local_scenes:
                    media = local_scenes[scene_number].read_bytes()
    except (OSError, BadZipFile, ValueError) as exc:
        st.warning(f"{tr('Chưa đọc được bản xem trước.', 'Could not read the preview.')} {exc}")
    with st.container(key="monitor_frame", gap=None):
        if media and video:
            st.video(media, width="stretch",
                     alt=tr("Bản dựng theo nhạc của mẫu CapCut đang chọn", "Preview of the selected CapCut template with audio"))
        elif media:
            st.image(media, width="stretch",
                     alt=tr(f"Cảnh {scene_number} của mẫu CapCut đang chọn",
                            f"Scene {scene_number} of the selected CapCut template"))
        else:
            label = tr("Chưa có video", "No video yet") if video else tr("Chưa có ảnh", "No image yet")
            st.html(f'<div class="preview-empty"><div class="monitor-guide" aria-hidden="true"></div>'
                    f'<span>{label}</span></div>')


def show_ai_handoff(handoff: CapCutAIHandoff) -> None:
    with st.expander(tr("Prompt & model CapCut AI", "CapCut AI prompt and model"), expanded=True):
        mode = "Image to video" if handoff.media_kind == "video" else "AI image"
        st.text(f"{mode} · {handoff.aspect_ratio}")
        st.caption(tr("Model gợi ý, tùy danh sách trong CapCut", "Suggested models, subject to CapCut availability"))
        st.text(" / ".join(handoff.suggested_models))
        st.caption(tr(f"After · {handoff.after_start_frame / handoff.fps:.2f}s · Dài {handoff.after_duration:.2f}s",
                      f"After · {handoff.after_start_frame / handoff.fps:.2f}s · Duration {handoff.after_duration:.2f}s"))
        st.code(handoff.prompt, language=None, wrap_lines=True)
        st.caption(tr("Chưa xác minh CapCut tự tạo lại After khi thay ảnh.",
                      "Regeneration after replacing the photo has not been verified in CapCut."))


@st.fragment(run_every="2s")
def monitor() -> None:
    directory = st.session_state.get("active_run")
    state: AgentState = checkpoint(directory) if directory else {}
    receipt = read_delivery(directory) if directory else None
    message_id = receipt["message_id"] if receipt else None
    archive = bundle_path(directory) if directory else None
    asset_dir = state.get("asset_dir")
    native_ai = state.get("template_kind") == "capcut_ai"
    with st.container(key="preview", gap="medium"):
        st.html(f'<div class="panel-heading"><h2>{tr("Bản xem trước", "Preview")}</h2><span>9:16</span></div>')
        if theme := state.get("theme"):
            st.html(f'<p class="sample-title">{escape(theme)}</p>')
        if native_ai:
            st.caption(tr("Gói soạn Mẫu AI · Preview minh họa", "AI template authoring kit · Illustrative preview"))
        xml: bytes | None = None
        handoff: CapCutAIHandoff | None = None
        archive_data = b""
        revision = 0
        try:
            if archive:
                revision = archive.stat().st_mtime_ns
                archive_data = zip_bytes(archive, revision)
                xml = zip_member(archive, revision, FCPXML_NAME)
            if xml is None and asset_dir:
                xml_path = asset_dir / FCPXML_NAME
                if xml_path.is_file():
                    xml = xml_path.read_bytes()
            if native_ai:
                spec = zip_member(archive, revision, AI_HANDOFF_NAME) if archive else None
                if spec is None and asset_dir and (asset_dir / AI_HANDOFF_NAME).is_file():
                    spec = (asset_dir / AI_HANDOFF_NAME).read_bytes()
                if spec:
                    handoff = CapCutAIHandoff.model_validate_json(spec)
        except (OSError, BadZipFile, ValueError) as exc:
            st.warning(f"{tr('Chưa đọc được tệp xuất.', 'Could not read the export.')} {exc}")
        first, second = st.columns(2, gap="small")
        first.download_button("FCPXML", data=xml or b"", file_name=FCPXML_NAME, icon=":material/download:",
                              key="download_fcpxml",
                              disabled=not xml, mime="application/xml", on_click="ignore", width="stretch")
        second.download_button(tr("Tải ZIP", "Download ZIP"), data=archive_data, key="download_zip", icon=":material/download:",
                               file_name=archive.name if archive else "capcut.zip", disabled=not archive_data,
                               mime="application/zip", on_click="ignore", width="stretch", type="primary")
        video_tab, image_tab = st.tabs(("Video", tr("Ảnh", "Image")), key="media_type", on_change="rerun")
        if video_tab.open:
            with video_tab:
                render_monitor(archive, revision, asset_dir, video=True, run_key=directory.name if directory else "empty")
        if image_tab.open:
            with image_tab:
                render_monitor(archive, revision, asset_dir, video=False, run_key=directory.name if directory else "empty")
        if handoff:
            show_ai_handoff(handoff)
        if archive:
            job = jobs().snapshot(directory) if native_ai and directory else None
            if job and job.draft_path:
                st.caption(tr("Đã mở draft trong CapCut Desktop.", "Draft opened in CapCut Desktop."))
            action = (tr("Mở draft trong CapCut", "Open draft in CapCut") if native_ai
                      else tr("Mở thư mục Draft", "Open draft folder"))
            if st.button(action, key="open_draft", icon=":material/folder_open:", width="stretch",
                         disabled=bool(job and job.running)):
                open_draft(archive, editor=native_ai)
        if message_id is not None:
            st.caption(tr(f"Telegram đã nhận · Tin nhắn #{message_id}", f"Delivered to Telegram · Message #{message_id}"))


with st.container(key="studio_header"):
    heading, connection, preferences = st.columns([4, 1.35, .8], vertical_alignment="center")
    with preferences:
        st.selectbox("Ngôn ngữ / Language", ("vi", "en"), format_func=str.upper,
                     key="lang", label_visibility="collapsed", bind="query-params")
    with heading:
        subtitle = tr("KHÔNG GIAN SÁNG TẠO", "CREATOR WORKSPACE")
        st.html('<div class="studio-brand"><span class="brand-mark" aria-hidden="true">F</span>'
                f'<div><h1>Februus</h1><p>{subtitle}</p></div></div>')
    with connection:
        health()

saved_runs = jobs().recent()
if "active_run" not in st.session_state and saved_runs:
    st.session_state.active_run = saved_runs[0]

with st.container(key="studio_grid"):
    left, center, right = st.columns([1.1, 1.5, 1.1], gap="medium")
    with left, st.container(key="brief", gap="medium"):
        st.html(f'<div class="panel-heading"><h2>{tr("Cấu hình mẫu", "Template settings")}</h2></div>')
        source = st.segmented_control(tr("Nguồn âm thanh", "Audio source"), SOURCES, default="auto",
                                      format_func=lambda option: tr(*SOURCES[option]), key="mode", required=True)
        if source == "link":
            st.text_input(tr("Link YouTube hoặc TikTok", "YouTube or TikTok link"), key="url", placeholder="https://…")
        template_kind = st.selectbox(tr("Thể loại mẫu", "Template type"), TEMPLATE_TYPES, key="template_kind",
                                     format_func=lambda option: tr(*TEMPLATE_TYPES[option]))
        native_ai = template_kind == "capcut_ai"
        if native_ai:
            st.selectbox(tr("Cảnh After", "After scene"), AI_MEDIA, key="ai_media",
                         format_func=lambda option: tr(*AI_MEDIA[option]))
            st.info(tr(
                "Chuẩn bị gói tác giả với một ảnh đầu vào và hai cảnh Before/After. "
                "Có prompt, model gợi ý và draft tự mở trên Windows sau khi gửi Telegram. "
                "After trong preview là ảnh minh họa.",
                "Prepare an authoring kit with one input photo and two Before/After scenes. "
                "Includes a prompt and model suggestions. On Windows, the draft opens after Telegram delivery. "
                "The preview uses an illustrative After frame.",
            ))
        else:
            style = st.selectbox(tr("Kiểu mẫu thường", "Standard template style"), STYLES, key="standard_style",
                                 format_func=lambda option: tr(*STYLES[option]))
            if style in {"lyrics", "lyrics_clip"}:
                if source == "auto":
                    st.text_input(tr("Tên bài hát (tuỳ chọn)", "Song title (optional)"),
                                  key="lyric_song", placeholder="Gái Tây Gốc Việt")
                st.caption(tr("Februus tự tìm lời tiếng Việt có mốc từ video. Có thể tải tệp riêng khi đã dán link.",
                              "Februus can find timed Vietnamese lyrics for the video. Paste a link to use your own file."))
                if source == "link":
                    st.file_uploader(tr("Tệp lời LRC hoặc SRT (tuỳ chọn)", "LRC or SRT lyrics file (optional)"),
                                     type=["lrc", "srt"], key="lyrics_file")
                if style == "lyrics_clip":
                    st.file_uploader(tr("Video nền thay được", "Replaceable background video"),
                                     type=["mp4", "mov"], key="lyric_background")
                    st.caption(tr("Một clip xuyên suốt. Video ngắn sẽ lặp để vừa đoạn nhạc.",
                                  "One clip throughout. Short footage loops to fit the chosen audio."))
        if conversation := st.session_state.get("conversation"):
            with st.chat_message("user", avatar=":material/person:"):
                st.text(conversation[0] or tr("Tìm mẫu theo xu hướng", "Find a trending template"))
                if conversation[1]:
                    st.caption(conversation[1])
        st.text_area(tr("Ý tưởng cho mẫu", "Template idea"),
                     placeholder=tr("Ví dụ: Ảnh chill đêm Sài Gòn, chuyển cảnh theo nhạc…",
                                    "Example: A chill Saigon night photo dump with cuts synced to the beat…"),
                     height=120, key="idea")
        with st.container(key="prompt_chips", horizontal=True, gap="xsmall"):
            for name, (label, prompt) in SUGGESTIONS.items():
                st.button(tr(*label), key=f"chip-{name}", on_click=lambda value=prompt: st.session_state.update(idea=value))
        if not native_ai and style != "lyrics_clip":
            st.caption(tr("Số ảnh · Tự động theo chủ đề và nhịp nhạc. Có thể chỉnh sau khi phân tích.",
                          "Photo count follows the theme and beat. You can adjust it after analysis."))
        action = tr("Chuẩn bị mẫu AI", "Prepare AI template") if native_ai else tr("Phân tích & đề xuất", "Analyze and suggest")
        if not native_ai and style == "lyrics_clip":
            action = tr("Dựng lyric một clip", "Build one-clip lyrics")
        st.button(action, key="submit_template", type="primary",
                  icon=":material/play_arrow:", on_click=submit, width="stretch")
        if error := st.session_state.get("input_error"):
            st.error(error)
        with st.expander(tr("Lượt chạy đã lưu", "Saved runs"), icon=":material/history:", key="saved_runs"):
            if saved_runs:
                height = 250 if len(saved_runs) > 5 else "content"
                with st.container(height=height, border=False, gap="xsmall"):
                    for directory in saved_runs:
                        label = checkpoint(directory).get("theme") or directory.name
                        st.button(label, key=f"history-{directory.name}", on_click=select_run, args=(directory,),
                                  disabled=directory == st.session_state.active_run, width="stretch")
            else:
                st.caption(tr("Chưa có lượt chạy đã lưu.", "No saved runs yet."))
    with center:
        production()
    with right:
        monitor()
        import_draft_panel()
