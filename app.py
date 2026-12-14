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
from src.tools.fcpxml import FCPXML_NAME
from src.tools.lyrics import parse_lyrics
from src.tools.run_checkpoint import read_delivery
from src.tools.studio_jobs import ROOT, StudioJobs, bundle_path, checkpoint, router_available

STAGE_LABELS = (
    ("trend_hunter", "Tìm trend", "Chọn âm thanh và lấy ngữ cảnh"),
    ("beat_analyzer", "Phân tích nhịp", "Xác định đoạn cao trào và mốc cắt"),
    ("director", "Lên kịch bản", "Chọn phong cách, cảnh và hiệu ứng"),
    ("critic", "Rà soát", "Kiểm tra câu chữ và cấu trúc"),
    ("asset_builder", "Dựng bản xem trước", "Tạo ảnh, nhạc và timeline"),
    ("packager_delivery", "Đóng gói & gửi", "Tạo ZIP và xác nhận qua Telegram"),
)
TEMPLATE_TYPES = ("Mẫu thường", "Mẫu AI")
NATIVE_AI_STATUS = (
    "Chuẩn bị gói tác giả với một ảnh đầu vào và hai cảnh Before/After. "
    "Bản After trong preview là ảnh minh họa. Việc nối slot với AI thực hiện trong CapCut."
)
SUGGESTIONS = {
    "Photo dump": "Photo dump Sài Gòn sau mưa, nhịp nhanh, chữ chỉ ở cảnh đầu.",
    "Biến hình": "Biến hình thành nhân vật cyberpunk ở cú drop, giữ gương mặt và dáng đứng.",
    "Cắt theo beat": "Ghép ảnh theo tiếng trống, thêm whip và zoom ở nhịp nhấn.",
}
JOB_STATES = {"waiting": ("○", "Đang chờ"), "running": ("◉", "Đang chạy"),
              "done": ("✓", "Hoàn tất"), "failed": ("!", "Có lỗi")}

st.set_page_config(page_title="Februus — Automated Template Studio", page_icon=":material/movie_edit:", layout="wide")
st.html(ROOT / "src" / "studio.css")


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
    status = "Đã kết nối" if online else "Mất kết nối"
    st.html(f'<div class="router {"online" if online else "offline"}"><i></i>9router · {status}</div>')


def submit() -> None:
    from src.agents.trend_hunter import _validate_custom_url

    idea = st.session_state.get("idea", "").strip()
    url = st.session_state.get("url", "").strip() if st.session_state.mode == "Dán link" else ""
    if not url and (match := re.search(r"https?://[^\s<>]+", idea)):
        url = match.group().rstrip(".,;!)]")
        idea = idea.replace(match.group(), "", 1).strip()
    try:
        if url:
            try:
                _validate_custom_url(url)
            except ValueError:
                raise ValueError("Dùng link đầy đủ của một video YouTube hoặc TikTok.") from None
        elif st.session_state.mode == "Dán link":
            raise ValueError("Dán link YouTube hoặc TikTok để bắt đầu.")
        request: AgentState = {"custom_url": url, "custom_idea": idea}
        if st.session_state.template_kind == TEMPLATE_TYPES[1]:
            request["template_kind"] = "capcut_ai"
        else:
            request["review_image_count"] = True
        if request.get("review_image_count") and st.session_state.get("standard_style") == "Lời bài hát":
            lyrics = st.session_state.get("lyrics_file")
            request["forced_archetype"] = "lyric_vibe"
            if lyrics is not None:
                if not url:
                    raise ValueError("Khi dùng tệp lời riêng, dán link đúng bản nhạc để giữ khớp thời gian.")
                request["lyric_cues"] = parse_lyrics(lyrics.name, lyrics.getvalue())
            else:
                song = st.session_state.get("lyric_song", "").strip()
                if not song and (match := re.fullmatch(r"(?:bài hát|bài)\s*[:–-]?\s+(.+)", idea, flags=re.I)):
                    song = match[1].strip()
                request.update(auto_lyrics=True, lyric_song=song)
        run = jobs().start(request)
    except (OSError, ValueError, RuntimeError) as exc:
        st.session_state.input_error = str(exc)
        return
    st.session_state.active_run = run
    st.session_state.input_error = ""
    st.session_state.conversation = (idea or "Tìm mẫu theo xu hướng", url)
    st.session_state.idea = ""


def select_run(directory: Path) -> None:
    st.session_state.active_run = directory
    st.session_state.pop("conversation", None)


@st.cache_data(max_entries=8, show_spinner=False)
def zip_member(path: Path, revision: int, name: str) -> bytes | None:
    with ZipFile(path) as bundle:
        names = bundle.namelist()
        if name == "first_slot":
            name = next((entry for entry in sorted(names) if re.fullmatch(r"\d+_slot\.(png|jpe?g)", entry)), "")
        return bundle.read(name) if name in names else None


@st.cache_resource(max_entries=2, show_spinner=False)
def zip_bytes(path: Path, revision: int) -> bytes:
    return path.read_bytes()


def render_storyboard(state: AgentState) -> None:
    blueprint = state.get("blueprint")
    slots = state.get("slots", [])
    st.html('<div class="section-heading"><h3>CapCut SEO</h3></div>')
    if blueprint and (blueprint.seo_titles or blueprint.seo_hashtags):
        titles = "".join(f"<li>{escape(title)}</li>" for title in blueprint.seo_titles)
        tags = " ".join(escape(tag) for tag in blueprint.seo_hashtags)
        st.html(f'<div class="seo"><ul>{titles}</ul><p>{tags}</p></div>')
    else:
        st.caption("Tiêu đề và hashtag sẽ hiện khi kịch bản có gợi ý SEO.")

    st.html('<div class="section-heading"><h3>Storyboard</h3></div>')
    if not blueprint or not slots:
        st.caption("Các cảnh sẽ hiện sau bước rà soát.")
        return
    scenes = {scene.slot_index: scene for scene in blueprint.scenes}
    clip_start = slots[0].start_time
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
    st.html(f'<ol class="storyboard" tabindex="0" aria-label="Các cảnh theo thứ tự">{"".join(rows)}</ol>')


def open_draft(archive: Path) -> None:
    from src.tools.capcut_draft import default_draft_root, import_capcut_bundle

    if os.name != "nt":
        st.info("Mở thư mục draft cần CapCut Desktop trên máy Windows.")
        return
    try:
        draft, registered = import_capcut_bundle(archive, default_draft_root(), launch=False)
        os.startfile(str(draft))
        if not registered:
            st.info("Đã lưu draft. Đóng CapCut rồi bấm lại để thêm draft vào Projects.")
    except (OSError, RuntimeError, ValueError, BadZipFile, KeyError, SubprocessError) as exc:
        st.error(f"Chưa mở được draft. {exc}")


@st.fragment
def import_draft_panel() -> None:
    with st.expander("Nhập ZIP vào CapCut", icon=":material/file_upload:"):
        if os.name != "nt":
            st.info("Mở Februus trên máy Windows có CapCut Desktop để nhập draft.")
            return
        st.caption("Chọn hoặc kéo thả ZIP từ Telegram. Đóng CapCut trước khi nhập để draft hiện trong Projects.")
        upload = st.file_uploader("Tệp ZIP của Februus", type=["zip"], key="capcut_import_zip")
        submitted = st.button("Nhập draft", key="import_draft", type="primary", width="stretch",
                              disabled=upload is None)
        if not submitted or upload is None:
            return

        from src.tools.capcut_draft import default_draft_root, import_capcut_bundle

        try:
            with st.spinner("Đang nhập draft vào CapCut…"), TemporaryDirectory(prefix="februus-import-") as folder:
                bundle = Path(folder) / "bundle.zip"
                upload.seek(0)
                with bundle.open("wb") as destination:
                    copyfileobj(upload, destination)
                _, registered = import_capcut_bundle(bundle, default_draft_root())
        except BadZipFile:
            st.error("Tệp ZIP bị lỗi. Hãy tải lại gói ZIP từ Telegram.")
        except (OSError, RuntimeError, ValueError, KeyError, SubprocessError) as exc:
            st.error(f"Chưa nhập được draft. {exc}")
        else:
            if registered:
                st.success("Đã thêm draft vào CapCut Desktop → Projects.")
            else:
                st.warning("Đã lưu draft. Đóng CapCut rồi bấm Nhập draft lại để thêm vào Projects.")


def review_photo_slots(directory: Path, state: AgentState, *, running: bool) -> None:
    from src.tools.beat_analyzer import suggest_image_count

    suggested, reason = suggest_image_count(state)
    theme = state.get("theme", "")
    with st.container(border=True, gap="small"):
        st.subheader("Duyệt số ảnh")
        if theme:
            st.text(theme)
        if state.get("auto_lyrics") and (track := state.get("trend_track")):
            st.caption("Đã lấy lời có mốc từ bản nhạc đã chọn.")
            st.text(track.title)
        count = st.selectbox(
            "Số ảnh", [0, *range(2, len(state["slots"]) + 1)],
            format_func=lambda option: f"Tự động · {suggested} ảnh" if option == 0 else f"{option} ảnh",
            key=f"photo-count-{directory.name}", disabled=running, required=True,
        )
        st.caption(f"{count or suggested} ô thay ảnh · {reason if not count else 'Số ảnh bạn chọn'}")
        if st.button("Xác nhận và dựng", key=f"approve-photos-{directory.name}", type="primary",
                     width="stretch", disabled=running):
            try:
                jobs().start(directory=directory, approve_image_count=count or suggested)
                st.rerun(scope="fragment")
            except (OSError, RuntimeError, ValueError) as exc:
                st.error(str(exc))


@st.fragment(run_every="2s")
def production() -> None:
    directory = st.session_state.get("active_run")
    job = jobs().snapshot(directory) if directory else None
    state: AgentState = checkpoint(directory) if directory else {}
    receipt = read_delivery(directory) if directory else None
    complete = bool(receipt and receipt["message_id"] is not None)
    with st.container(key="production", gap="medium"):
        st.html('<div class="panel-heading"><h2>Tiến trình tạo mẫu</h2></div>')
        rows: list[str] = []
        for stage, label, description in STAGE_LABELS:
            status = job.stages.get(stage, "waiting") if job else "waiting"
            icon, status_text = JOB_STATES[status]
            rows.append(f'<li class="stage {status}"><b class="stage-icon" aria-hidden="true">{icon}</b>'
                        f'<div><strong>{label}</strong><small>{description}</small></div><span>{status_text}</span></li>')
        st.html(f'<ol class="stepper" aria-label="Các bước tạo mẫu">{"".join(rows)}</ol>')
        if job and job.error:
            st.error(job.error)
        if directory and state.get("review_image_count") and state.get("slots") and not state.get("approved_image_count"):
            review_photo_slots(directory, state, running=bool(job and job.running))
        elif job and not job.running and not complete and (job.error or state):
            if st.button("Thử lại từ bước lỗi", icon=":material/refresh:", key="retry", type="primary"):
                try:
                    jobs().start(directory=directory)
                    st.rerun()
                except (OSError, RuntimeError, ValueError) as exc:
                    st.error(str(exc))
        if count := state.get("approved_image_count"):
            st.caption(f"Đã xác nhận {count} ô thay ảnh.")
        render_storyboard(state)


def render_monitor(archive: Path | None, revision: int, asset_dir: Path | None, *, video: bool) -> None:
    media: bytes | None = None
    try:
        if archive:
            media = zip_member(archive, revision, "preview_video.mp4" if video else "first_slot")
        if media is None and asset_dir and asset_dir.is_dir():
            local = asset_dir / "preview_video.mp4" if video else next(
                (path for path in sorted(asset_dir.glob("*_slot.*"))
                 if path.suffix.lower() in {".png", ".jpg", ".jpeg"}), None
            )
            if local and local.is_file():
                media = local.read_bytes()
    except (OSError, BadZipFile, ValueError) as exc:
        st.warning(f"Chưa đọc được bản xem trước. {exc}")
    with st.container(key="monitor_frame", gap=None):
        if media and video:
            st.video(media, width="stretch", alt="Bản dựng theo nhạc của mẫu CapCut đang chọn")
        elif media:
            st.image(media, width="stretch", alt="Cảnh đầu tiên của mẫu CapCut đang chọn")
        else:
            label = "Chưa có video" if video else "Chưa có ảnh"
            st.html(f'<div class="preview-empty"><span>{label}</span></div>')


@st.fragment(run_every="2s")
def monitor() -> None:
    directory = st.session_state.get("active_run")
    state: AgentState = checkpoint(directory) if directory else {}
    receipt = read_delivery(directory) if directory else None
    message_id = receipt["message_id"] if receipt else None
    archive = bundle_path(directory) if directory else None
    asset_dir = state.get("asset_dir")
    with st.container(key="preview", gap="medium"):
        st.html('<div class="panel-heading"><h2>Bản xem trước</h2><span>9:16</span></div>')
        if theme := state.get("theme"):
            st.html(f'<p class="sample-title">{escape(theme)}</p>')
        if state.get("template_kind") == "capcut_ai":
            st.caption("Gói soạn Mẫu AI · Preview minh họa")
        xml: bytes | None = None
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
        except (OSError, BadZipFile, ValueError) as exc:
            st.warning(f"Chưa đọc được tệp xuất. {exc}")
        video_tab, image_tab = st.tabs(("Video", "Ảnh"), key="media_type", on_change="rerun")
        if video_tab.open:
            with video_tab:
                render_monitor(archive, revision, asset_dir, video=True)
        if image_tab.open:
            with image_tab:
                render_monitor(archive, revision, asset_dir, video=False)
        first, second = st.columns(2, gap="small")
        first.download_button("Tải .fcpxml", data=xml or b"", file_name=FCPXML_NAME,
                              disabled=not xml, mime="application/xml", on_click="ignore", width="stretch")
        second.download_button("Tải .zip", data=archive_data,
                               file_name=archive.name if archive else "capcut.zip", disabled=not archive_data,
                               mime="application/zip", on_click="ignore", width="stretch", type="primary")
        if archive and st.button("Mở thư mục Draft", icon=":material/folder_open:", width="stretch"):
            open_draft(archive)
        if message_id is not None:
            st.caption(f"Telegram đã nhận · Tin nhắn #{message_id}")


with st.container(key="studio_header"):
    heading, connection = st.columns([4, 1.35], vertical_alignment="center")
    with heading:
        st.html('<div class="studio-brand"><span class="brand-mark" aria-hidden="true">F</span>'
                '<div><h1>Februus</h1><p>CREATOR WORKSPACE</p></div></div>')
    with connection:
        health()

saved_runs = jobs().recent()
if "active_run" not in st.session_state and saved_runs:
    st.session_state.active_run = saved_runs[0]

with st.container(key="studio_grid"):
    left, center, right = st.columns([1.1, 1.5, 1.1], gap="medium")
    with left, st.container(key="brief", gap="medium"):
        st.html('<div class="panel-heading"><h2>Cấu hình mẫu</h2></div>')
        st.segmented_control("Nguồn âm thanh", ("Tự động", "Dán link"), default="Tự động", key="mode", required=True)
        if st.session_state.mode == "Dán link":
            st.text_input("Link YouTube hoặc TikTok", key="url", placeholder="https://…")
        template_kind = st.selectbox("Thể loại mẫu", TEMPLATE_TYPES, key="template_kind")
        native_ai = template_kind == TEMPLATE_TYPES[1]
        if native_ai:
            st.info(NATIVE_AI_STATUS)
        else:
            style = st.selectbox("Kiểu mẫu thường", ("Theo xu hướng", "Lời bài hát"), key="standard_style")
            if style == "Lời bài hát":
                if st.session_state.mode == "Tự động":
                    st.text_input("Tên bài hát (tuỳ chọn)", key="lyric_song", placeholder="Gái Tây Gốc Việt")
                st.caption("Februus tự tìm lời tiếng Việt có mốc từ video. Có thể tải tệp riêng khi đã dán link.")
                if st.session_state.mode == "Dán link":
                    st.file_uploader("Tệp lời LRC hoặc SRT (tuỳ chọn)", type=["lrc", "srt"], key="lyrics_file")
        if conversation := st.session_state.get("conversation"):
            with st.chat_message("user", avatar=":material/person:"):
                st.text(conversation[0])
                if conversation[1]:
                    st.caption(conversation[1])
        st.text_area("Ý tưởng cho mẫu", placeholder="Ví dụ: Ảnh chill đêm Sài Gòn, chuyển cảnh theo nhạc…",
                     height=120, key="idea")
        with st.container(key="prompt_chips", horizontal=True, gap="xsmall"):
            for label, prompt in SUGGESTIONS.items():
                st.button(label, key=f"chip-{label}", on_click=lambda value=prompt: st.session_state.update(idea=value))
        if not native_ai:
            st.caption("Số ảnh · Tự động theo chủ đề và nhịp nhạc. Có thể chỉnh sau khi phân tích.")
        st.button("Chuẩn bị mẫu AI" if native_ai else "Phân tích & đề xuất", type="primary",
                  icon=":material/play_arrow:", on_click=submit, width="stretch")
        if error := st.session_state.get("input_error"):
            st.error(error)
        with st.expander("Lượt chạy đã lưu"):
            if saved_runs:
                height = 250 if len(saved_runs) > 5 else "content"
                with st.container(height=height, border=False, gap="xsmall"):
                    for directory in saved_runs:
                        label = checkpoint(directory).get("theme") or directory.name
                        st.button(label, key=f"history-{directory.name}", on_click=select_run, args=(directory,),
                                  disabled=directory == st.session_state.active_run, width="stretch")
            else:
                st.caption("Chưa có lượt chạy đã lưu.")
    with center:
        production()
    with right:
        import_draft_panel()
        monitor()
