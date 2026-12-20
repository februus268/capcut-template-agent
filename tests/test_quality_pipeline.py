"""Offline regression checks for excerpt selection and resumable delivery."""

import json
import subprocess
import unittest
from base64 import b64decode, b64encode
from datetime import UTC, date, datetime
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from xml.etree import ElementTree
from zipfile import ZipFile

import numpy as np
import soundfile as sf
from httpx import Request, Response
from imageio_ffmpeg import get_ffmpeg_exe
from openai import APIStatusError
from PIL import Image
from pydantic import ValidationError

from src.agents import critic, director_agent, trend_hunter
from src.agents.trend_hunter import _trend_score
from src.graph.workflow import run_workflow
from src.schemas.state import AgentState, BeatSlot, EditSelection, LyricCue, SceneBlueprint, TemplateBlueprint, TrendTrack
from src.tools import asset_builder, capcut_learner, llm, packager
from src.tools.audio_excerpt import excerpts_match, fingerprint_excerpt, has_disruptive_audio_gaps
from src.tools.beat_analyzer import _select_clip_cuts, beat_analyzer_node, resize_image_slots, suggest_image_count
from src.tools.capcut_desktop import find_project_cover
from src.tools.capcut_ai import (
    AI_HANDOFF_NAME, CapCutAIHandoff, choose_capcut_ai_media, choose_capcut_ai_model, desktop_ai_source_frames,
    single_photo_slots, write_ai_handoff,
)
from src.tools.edit_effects import (
    MOTIONS, REVEAL_GRAPHICS, STANDARD_EDIT_VERSION, TRANSITIONS, ZOOM_MOTIONS,
    Pose, beat_accent_pose, motion_pose, transition_pose,
)
from src.tools.fcpxml import write_fcpxml
from src.tools.lyrics import align_lyrics, lyric_layout, parse_lyrics, tiktok_lyric_cues, write_lyrics_srt, youtube_lyric_cues
from src.tools.preview_video import _zoom_factor, render_preview
from src.tools.run_checkpoint import delivery_complete, load_render_checkpoint, read_delivery
from src.tools.timeline import FPS, TRANSITION_FRAMES, Timeline, build_timeline, slot_motion_keyframes, slot_pose

SEO_TITLES = ["Photo dump Sài Gòn sau mưa", "8 ảnh chill theo nhạc phố", "Mẫu CapCut đi ăn đêm"]
SEO_TAGS = ["#CapCutViệtNam", "#MẫuCapCut", "#PhotoDump", "#NhạcChill", "#SàiGòn"]


class PublishingTests(unittest.TestCase):
    def test_automatic_lyrics_keep_the_vietnamese_source_timestamps(self):
        manual_url = "https://www.youtube.com/api/timedtext?lang=vi"
        translated_url = "https://www.youtube.com/api/timedtext?lang=en&tlang=vi"
        file = {"events": [
            {"tStartMs": 21039, "dDurationMs": 1900, "segs": [{"utf8": "&gt;&gt; Câu thử [âm nhạc]"}]},
            {"tStartMs": 23500, "dDurationMs": 1000, "segs": [{"utf8": ">> [âm nhạc]"}]},
        ]}
        response = Mock(status_code=200)
        response.iter_content.return_value = [json.dumps(file).encode()]
        with patch("src.tools.lyrics.requests.get") as get:
            get.return_value.__enter__.return_value = response
            cues = youtube_lyric_cues({
                "subtitles": {"vi": [{"ext": "json3", "url": manual_url}]},
                "automatic_captions": {"vi": [{"ext": "json3", "url": translated_url}]},
            })
            self.assertEqual(len(cues), 1)
            self.assertEqual(cues[0].text, "Câu thử")
            self.assertEqual(cues[0].start_ms, 21039)
            self.assertEqual(align_lyrics(cues, 20.0, 44.0, 30, 720)[0].start_frame, 31)
            self.assertEqual(get.call_args.args, (manual_url,))
            self.assertEqual(youtube_lyric_cues({
                "automatic_captions": {"vi-orig": [{"ext": "json3", "url": translated_url}]},
            }), [])
            self.assertEqual(get.call_count, 1)

    def test_lyric_alignment_uses_first_sung_word_and_keeps_overlapping_lines(self):
        response = Mock(status_code=200)
        response.iter_content.return_value = [json.dumps({"events": [
            {"tStartMs": 10000, "dDurationMs": 2500, "segs": [
                {"utf8": "[âm nhạc] ", "tOffsetMs": 0},
                {"utf8": "Câu thử", "tOffsetMs": 800},
            ]},
        ]}).encode()]
        with patch("src.tools.lyrics.requests.get") as get:
            get.return_value.__enter__.return_value = response
            cues = youtube_lyric_cues({"automatic_captions": {"vi-orig": [
                {"ext": "json3", "url": "https://www.youtube.com/api/timedtext?lang=vi&kind=asr"},
            ]}})
        cues.extend([
            LyricCue(start_ms=11500, end_ms=11750, text="[nhạc nền]"),
            LyricCue(start_ms=11900, end_ms=12500, text="Câu thử"),
            LyricCue(start_ms=10800, end_ms=11400, text="Câu"),
            LyricCue(start_ms=12400, end_ms=14000, text="Câu kế tiếp"),
        ])
        aligned = align_lyrics(cues, 10.5, 13.0, 30, 75)
        self.assertEqual([(cue.start_frame, cue.end_frame, cue.text) for cue in aligned], [
            (9, 57, "Câu thử"), (57, 75, "Câu kế tiếp"),
        ])

    def test_studio_photo_review_preserves_music_and_persists_approval(self):
        starts = [20.2, 22.3, 25.0, 27.0, 28.0, 29.0, 30.0, 30.6, 31.2, 31.8,
                  32.4, 33.0, 34.5, 36.0, 37.5, 39.0, 40.5, 41.7, 42.7, 44.2]
        slots = [BeatSlot(index=i, start_time=left, end_time=right, duration=right - left)
                 for i, (left, right) in enumerate(zip(starts, starts[1:]), start=1)]
        analysis = {"slots": slots, "bpm": 128.0, "main_drop_timestamp": 28.0, "cut_timestamps": starts[1:-1]}
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            audio = root / "source.mp3"
            audio.write_bytes(b"test music")
            state: AgentState = {"audio_path": audio, "theme": "Khoe xe độ", "review_image_count": True,
                                 "output_dir": root / "output"}
            with (
                patch("src.graph.workflow.beat_analyzer_node", return_value=analysis) as analyze,
                patch("src.graph.workflow.director_agent_node", side_effect=RuntimeError("Director unavailable")) as direct,
                patch("src.graph.workflow.asset_builder_node") as render,
            ):
                planned = run_workflow(state)
                self.assertEqual(suggest_image_count(planned)[0], 19)
                self.assertEqual(suggest_image_count({**planned, "custom_idea": "Ảnh chill"})[0], 4)
                direct.assert_not_called()
                render.assert_not_called()

                run_dir = planned["run_dir"]
                with self.assertRaisesRegex(RuntimeError, "Director unavailable"):
                    run_workflow({"run_dir": run_dir}, approve_image_count=6)
                approved = load_render_checkpoint(run_dir)
                actual = approved["slots"]
                self.assertEqual(approved["approved_image_count"], 6)
                self.assertEqual(len(actual), 6)
                self.assertEqual((actual[0].start_time, actual[-1].end_time), (20.2, 44.2))
                self.assertIn(28.0, approved["cut_timestamps"])
                self.assertEqual(Path(approved["audio_path"]).read_bytes(), b"test music")
                self.assertEqual(len(direct.call_args.args[0]["slots"]), 6)
                with self.assertRaisesRegex(RuntimeError, "Director unavailable"):
                    run_workflow({"run_dir": run_dir})
                analyze.assert_called_once()
                render.assert_not_called()

    def test_selecting_music_automatically_checkpoints_it_before_director_and_reuses_it(self):
        slots = [BeatSlot(index=1, start_time=0., end_time=4., duration=4.),
                 BeatSlot(index=2, start_time=4., end_time=12., duration=8.)]
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / "music.mp3"
            source.write_bytes(b"selected recording")
            state: AgentState = {"audio_path": source, "theme": "Lyric", "output_dir": root / "output"}
            with (
                patch("src.graph.workflow.beat_analyzer_node", return_value={"slots": slots}) as analyze,
                patch("src.graph.workflow.director_agent_node", side_effect=RuntimeError("Director unavailable")) as direct,
                patch("src.graph.workflow.asset_builder_node") as render,
            ):
                with self.assertRaisesRegex(RuntimeError, "Director unavailable"):
                    run_workflow(state)
                run_dir, = (root / "output" / ".runs").glob("run-*")
                analyzed = load_render_checkpoint(run_dir)
                self.assertEqual(analyzed["slots"], slots)
                self.assertEqual(Path(analyzed["audio_path"]).read_bytes(), b"selected recording")
                checkpoint = run_dir / "state.json"
                saved = json.loads(checkpoint.read_bytes())
                checkpoint.write_text(json.dumps({**saved, "review_music": True, "approved_music": False}), encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "Director unavailable"):
                    run_workflow({"run_dir": run_dir})
                self.assertEqual(direct.call_count, 2)
                analyze.assert_called_once()
                render.assert_not_called()

    def test_standard_trend_prefers_short_source_even_when_first_search_finds_a_longer_clip(self):
        preferred = TrendTrack(video_id="bbbbbbbbbbb", title="Nhạc remix 24 giây", view_count=100, duration=24.0)
        fallback = TrendTrack(video_id="aaaaaaaaaaa", title="Nhạc remix 40 giây", view_count=200, duration=40.0)
        with (
            patch.object(trend_hunter, "_audio_history", return_value={}),
            patch.object(trend_hunter, "_search_tracks", side_effect=[[fallback], [preferred]]) as search,
            patch.object(trend_hunter, "_download_audio",
                         return_value=(Path("short.mp3"), {"id": preferred.video_id})) as download,
            patch.object(trend_hunter.soundfile, "info", return_value=Mock(duration=24.0)),
            patch.object(trend_hunter, "has_disruptive_audio_gaps", return_value=False),
            patch.object(trend_hunter, "fingerprint_excerpt", return_value=[]),
        ):
            result = trend_hunter._find_youtube_trend(set(), "ffmpeg", [], prefer_short=True)
        self.assertEqual(result.track, preferred)
        self.assertEqual(search.call_count, 2)
        self.assertTrue(all(call.kwargs["max_duration"] == 45 for call in search.call_args_list))
        download.assert_called_once_with(trend_hunter._video_url(preferred.video_id), "ffmpeg", short_trend=True)

    def test_standard_trend_falls_back_within_45_seconds_and_checks_real_audio_length(self):
        mismatched = TrendTrack(video_id="aaaaaaaaaaa", title="Nhạc remix 26 giây", view_count=200, duration=26.0)
        fallback = TrendTrack(video_id="bbbbbbbbbbb", title="Nhạc remix 40 giây", view_count=100, duration=40.0)
        with (
            patch.object(trend_hunter, "_audio_history", return_value={}),
            patch.object(trend_hunter, "_search_tracks", side_effect=[[mismatched, fallback], *([[]] * 11)]),
            patch.object(trend_hunter, "_download_audio", side_effect=[
                (Path("long.mp3"), {"id": mismatched.video_id}), (Path("fallback.mp3"), {"id": fallback.video_id}),
            ]),
            patch.object(trend_hunter.soundfile, "info", side_effect=[Mock(duration=61.0), Mock(duration=40.0)]),
            patch.object(trend_hunter, "has_disruptive_audio_gaps", return_value=False),
            patch.object(trend_hunter, "fingerprint_excerpt", return_value=[]),
        ):
            result = trend_hunter._find_youtube_trend(set(), "ffmpeg", [], prefer_short=True)
        self.assertEqual(result.audio_path, Path("fallback.mp3"))

    def test_youtube_login_block_during_metadata_tries_tiktok_without_an_input_link(self):
        blocked = "Sign in to confirm you’re not a bot."
        youtube_ids = ("aaaaaaaaaaa", "bbbbbbbbbbb")
        track_id = "7111111111111111111"
        commercial_id = "7222222222222222222"
        long_id = "7333333333333333333"
        used_id = "7444444444444444444"
        tiktok_urls = [f"https://www.tiktok.com/@example/video/{key}"
                       for key in (commercial_id, long_id, used_id, track_id)]
        tiktok_entry = {"id": track_id, "title": "Nhạc remix 24 giây", "duration": 24.0}
        responses = [
            {"entries": [{"id": key, "title": "Nhạc remix", "duration": 24} for key in youtube_ids]},
            trend_hunter.DownloadError(blocked),
            trend_hunter.DownloadError(blocked),
            {**tiktok_entry, "id": commercial_id, "title": "Nhạc remix quảng cáo"},
            {**tiktok_entry, "id": long_id, "duration": 61},
            tiktok_entry,
        ]
        with (
            patch.object(trend_hunter, "hunt_tiktok_vietnam_trends", return_value=[]),
            patch.object(trend_hunter, "_read_tiktok_pages", return_value=tiktok_urls),
            patch.object(trend_hunter, "_processed_ids", return_value={used_id}),
            patch.object(trend_hunter, "_audio_history", return_value={}),
            patch.object(trend_hunter, "YoutubeDL") as youtube_dl,
            patch.object(trend_hunter, "_download_audio", return_value=(Path("trend.mp3"), tiktok_entry)) as download,
            patch.object(trend_hunter.soundfile, "info", return_value=Mock(duration=24.0)),
            patch.object(trend_hunter, "has_disruptive_audio_gaps", return_value=False),
            patch.object(trend_hunter, "fingerprint_excerpt", return_value=[123]),
        ):
            extract = youtube_dl.return_value.__enter__.return_value.extract_info
            extract.side_effect = responses
            result = trend_hunter._find_trend("ffmpeg", prefer_short=True)
        self.assertEqual((result.source, result.track.video_id, result.fingerprint),
                         (trend_hunter.TIKTOK_FALLBACK, track_id, (123,)))
        self.assertEqual([call.args[0] for call in extract.call_args_list[3:]],
                         [tiktok_urls[0], tiktok_urls[1], tiktok_urls[3]])
        download.assert_called_once_with(tiktok_urls[3], "ffmpeg", short_trend=True)

    def test_youtube_login_block_tries_tiktok_lyrics_only_for_the_requested_song(self):
        good_id = "7111111111111111111"
        wrong_id = "7222222222222222222"
        plain_id = "7333333333333333333"
        urls = [f"https://www.tiktok.com/@example/video/{key}" for key in (wrong_id, plain_id, good_id)]
        clip = {"id": good_id, "title": "Thử lời bài hát", "track": "Bài đã chọn", "duration": 24.0}
        srt = "1\n00:00:02,250 --> 00:00:03,500\n>> Câu thử [âm nhạc]"
        with (
            patch.object(trend_hunter, "_processed_ids", return_value=set()),
            patch.object(trend_hunter, "_find_youtube_trend",
                         side_effect=trend_hunter.YouTubeAccessBlocked(
                             "YouTube yêu cầu đăng nhập.", "YouTube requires sign-in.",
                         )),
            patch.object(trend_hunter, "_read_tiktok_pages", return_value=urls),
            patch.object(trend_hunter, "YoutubeDL") as videos,
            patch.object(trend_hunter, "_download_audio", return_value=(Path("trend.mp3"), clip)) as download,
            patch.object(trend_hunter.soundfile, "info", return_value=Mock(duration=24.0)),
            patch.object(trend_hunter, "has_disruptive_audio_gaps", return_value=False),
            patch.object(trend_hunter, "fingerprint_excerpt", return_value=[]),
        ):
            videos.return_value.__enter__.return_value.extract_info.side_effect = [
                {**clip, "id": wrong_id, "track": "Bài khác", "subtitles": {"vi": [{"ext": "srt", "data": srt}]}},
                {**clip, "id": plain_id},
                {**clip, "subtitles": {"vi-VN": [{"ext": "srt", "data": srt}]}},
            ]
            result = trend_hunter._find_trend("ffmpeg", song_name="Bài đã chọn", require_lyrics=True)
            self.assertEqual(result.lyric_cues, (LyricCue(start_ms=2250, end_ms=3500, text="Câu thử"),))
            self.assertTrue(videos.call_args.args[0]["writesubtitles"])
        download.assert_called_once_with(urls[-1], "ffmpeg", short_trend=False)

    def test_tiktok_webvtt_keeps_cue_timing_and_skips_other_languages(self):
        data = "WEBVTT\n\n1\n00:02.250 --> 00:03.500 align:center\nCâu thử"
        with patch("src.tools.lyrics.requests.get") as get:
            cues = tiktok_lyric_cues({"subtitles": {
                "en": [{"ext": "vtt", "url": "https://www.tiktok.com/en-captions"}],
                "vi": [
                    {"ext": "vtt", "url": "http://127.0.0.1/private"},
                    {"ext": "vtt", "data": data},
                ],
            }})
        get.assert_not_called()
        self.assertEqual(cues, [LyricCue(start_ms=2250, end_ms=3500, text="Câu thử")])

    def test_tiktok_hashtag_discovery_only_accepts_unique_tiktok_video_links(self):
        page = Mock(url="https://www.tiktok.com/tag/nhactrend")
        page.goto.return_value = Mock(status=200)
        video = "https://www.tiktok.com/@example/video/7111111111111111111"
        page.locator.return_value.evaluate_all.return_value = [
            video + "?source=tag",
            video,
            "https://example.com/@other/video/7222222222222222222",
            "https://www.tiktok.com/@example",
        ]
        self.assertEqual(trend_hunter.read_public_tiktok_videos(page, ("nhactrend",)), [video])

    def test_automatic_music_filter_skips_tutorials_before_details_and_download(self):
        tutorial = {
            "id": "rX6Tne6jZao", "duration": 64,
            "title": "6 BƯỚC CÁCH LÀM VIDEO CHẠY CHỮ THEO NHẠC TRÊN TIK TOK CỰC NHANH",
        }
        song = {"id": "RNYT6oY85RY", "title": "Nhạc Cháy TikTok mới nhất #cover", "duration": 45}
        for info in (
            tutorial,
            {**song, "title": "How to Sync Lyrics to Music in CapCut"},
            {**song, "tags": ["Nhạc", "#CapCutTutorial"]},
        ):
            with self.subTest(info=info):
                self.assertIn("tutorial", trend_hunter._automatic_download_filter(info) or "")
        self.assertIsNone(trend_hunter._automatic_download_filter(song))
        self.assertIsNone(trend_hunter._short_video_filter(tutorial))

        with patch.object(trend_hunter, "YoutubeDL") as youtube_dl:
            extract = youtube_dl.return_value.__enter__.return_value.extract_info
            extract.side_effect = [{"entries": [tutorial, song]}, song]
            tracks = trend_hunter._search_tracks("nhạc trend", 2, set(), "ffmpeg")
        self.assertEqual([track.video_id for track in tracks], [song["id"]])
        self.assertEqual(extract.call_count, 2)
        self.assertEqual(extract.call_args.args, (trend_hunter._video_url(song["id"]),))

    def test_automatic_music_filter_skips_compilations_and_keeps_mashups(self):
        compilation = {
            "id": "vZ5KYvEfGqQ", "duration": 233,
            "title": "🔥 TikTok Tháng 8/2026 | Tổng Hợp Top Trend Nhảy TikTok Hot & Thịnh Hành Nhất ❗️",
        }
        self.assertIn("compilation", trend_hunter._automatic_download_filter(compilation) or "")
        self.assertIsNone(trend_hunter._short_video_filter(compilation))
        track_info = {"title": "Nhạc CapCut 30s remix", "duration": 30}
        description = "Tracklist\n00:00 Bài A\n00:15 Bài B"
        chapters = [{"title": "Track 1 — Bài A"}, {"title": "Track 2 — Bài B"}]
        for details in ({"description": description}, {"chapters": chapters}):
            self.assertIsNotNone(trend_hunter._automatic_download_filter({**track_info, **details}))
        self.assertIsNone(trend_hunter._automatic_download_filter({
            **track_info, "title": "Bài A x Bài B | Mash-up",
            "description": description, "chapters": chapters,
        }))
        self.assertIsNone(trend_hunter._automatic_download_filter({
            **track_info, "description": "00:00 Intro\n00:15 Điệp khúc",
            "chapters": [{"title": "Intro"}, {"title": "Chorus"}],
        }))

    def test_director_loads_examples_and_requires_complete_seo(self):
        slot = BeatSlot(index=1, start_time=0.0, end_time=2.0, duration=2.0)
        blueprint = TemplateBlueprint(
            theme="Phố sau mưa", archetype="hook_only", capcut_ai_effect_tip="Cắt ở nhịp đầu.",
            seo_titles=SEO_TITLES, seo_hashtags=SEO_TAGS, scenes=[SceneBlueprint(
                slot_index=1, description="Góc phố", text_hook_vi="Đi ăn không?",
                capcut_effect="None", capcut_transition="None", visual_prompt="A rainy street.",
            )],
        )
        client = Mock()
        invoke = client.with_structured_output.return_value.invoke
        invoke.return_value = blueprint
        state: AgentState = {"theme": blueprint.theme, "slots": [slot], "forced_archetype": "hook_only"}
        benchmark = capcut_learner.TemplateBenchmark(
            template_id="1234567890123456", url="https://www.capcut.com/template-detail/1234567890123456",
            title="Mẫu thử", query="photo dump", duration_seconds=12.0, slot_count=5, usage_count=123,
        )
        with (
            patch.object(llm, "build_9router_client", return_value=client),
            patch.dict("os.environ", {"FALLBACK_MODELS": "", "CLOUDFLARE_CHAT_MODEL": ""}),
            patch.object(director_agent, "load_benchmark_library",
                         return_value=capcut_learner.BenchmarkLibrary(templates=[benchmark])),
        ):
            result = director_agent.director_agent_node(state)
            brief = json.loads(invoke.call_args.args[0][1][1])
            self.assertEqual(brief["winning_template_examples"][0]["archetype"], "hook_only")
            self.assertEqual(brief["Real Viral CapCut Benchmarks"][0]["slot_count"], 5)
            self.assertTrue(result["directed_effects"])
            self.assertEqual(result["edit_plan_version"], STANDARD_EDIT_VERSION)
            self.assertEqual(result["blueprint"].seo_titles, SEO_TITLES)
            invoke.return_value = blueprint.model_copy(update={"seo_hashtags": []})
            with self.assertRaisesRegex(ValueError, "three SEO titles and five SEO hashtags"):
                director_agent.director_agent_node(state)
        with TemporaryDirectory() as scratch:
            path = Path(scratch) / "winning_templates.json"
            with patch.object(director_agent, "WINNING_TEMPLATES_PATH", path):
                self.assertEqual(director_agent._load_winning_examples(""), [])
                path.write_text("[]", encoding="utf-8")
                self.assertEqual(director_agent._load_winning_examples(""), [])
                path.write_text("{", encoding="utf-8")
                with self.assertLogs(director_agent.logger, level="WARNING"):
                    self.assertEqual(director_agent._load_winning_examples(""), [])

    def test_caption_reserves_space_for_seo_and_accepts_legacy_blueprints(self):
        legacy = TemplateBlueprint(theme="Sài Gòn", scenes=[SceneBlueprint(
            slot_index=1, description="Góc phố", text_hook_vi="",
            capcut_effect="None", capcut_transition="None", visual_prompt="A rainy street.",
        )])
        self.assertEqual(TemplateBlueprint.model_validate_json(legacy.model_dump_json()).seo_titles, [])
        caption = packager._summary({"blueprint": legacy}, 1)
        self.assertNotIn("Hashtag gợi ý", caption)
        base = legacy.model_dump()
        with self.assertRaises(ValidationError):
            TemplateBlueprint.model_validate({**base, "seo_hashtags": ["#Mẫu CapCut"] * 5})
        with self.assertRaises(ValidationError):
            TemplateBlueprint.model_validate({**base, "seo_titles": SEO_TITLES[:2]})
        with self.assertRaises(ValidationError):
            TemplateBlueprint.model_validate({**base, "seo_titles": ["Cà phê", "Ca\u0300 phê", "Đi ăn"]})
        seo_titles = [f"{i}{'🎬' * 79}" for i in range(3)]
        seo_tags = [f"#{i}{'𐐀' * 30}" for i in range(5)]
        blueprint = TemplateBlueprint.model_validate({
            **base, "theme": "☕" * 1000, "capcut_ai_effect_tip": "🎬" * 1000,
            "seo_titles": seo_titles, "seo_hashtags": seo_tags,
        })
        caption = packager._summary({"blueprint": blueprint, "trend_source": "📷" * 1000}, 8)
        self.assertLessEqual(len(caption.encode("utf-16-le")) // 2, packager.TELEGRAM_CAPTION_LIMIT)
        self.assertTrue(all(title in caption for title in seo_titles))
        self.assertIn(" ".join(seo_tags), caption)


class CapCutBenchmarkTests(unittest.TestCase):
    def test_public_metadata_and_weekly_fallback(self):
        template_id = "1234567890123456"
        entry = capcut_learner._benchmark(
            {"title": "Mẫu 5 ảnh", "useCount": "12300", "templateDuration": "14516"},
            {"templateId": template_id, "segmentAmount": 5}, template_id,
            f"https://www.capcut.com/vi-vn/template-detail/{template_id}", "photo dump",
        )
        self.assertIsNotNone(entry)
        self.assertEqual(entry.duration_seconds, 14.516)
        self.assertEqual(entry.usage_count, 12300)
        self.assertIsNone(entry.audio_track_name)
        with TemporaryDirectory() as scratch:
            path = Path(scratch) / "capcut_benchmarks.json"
            with (
                patch.object(capcut_learner, "BENCHMARKS_PATH", path),
                patch.object(capcut_learner, "collect_capcut_benchmarks", side_effect=([entry], [])) as collect,
            ):
                self.assertEqual(capcut_learner.refresh_capcut_benchmarks(date(2026, 12, 13)), 1)
                self.assertIsNone(capcut_learner.refresh_capcut_benchmarks(date(2026, 12, 19)))
                collect.assert_called_once()
                with self.assertLogs(capcut_learner.logger, level="WARNING"):
                    self.assertEqual(capcut_learner.refresh_capcut_benchmarks(date(2026, 12, 19), force=True), 0)
                cache = capcut_learner.load_benchmark_library()
                self.assertEqual(cache.templates, [entry])
                self.assertEqual(cache.refreshed_on, date(2026, 12, 13))
                self.assertEqual(cache.last_attempt_on, date(2026, 12, 19))

    def test_partial_public_entry_keeps_edit_cues(self):
        template_id = "1234567890123456"
        entry = capcut_learner._benchmark(
            {"title": "Velocity flash", "kepInfos": [{"keyword": "camera shake"}]},
            {"templateId": template_id}, template_id,
            f"https://www.capcut.com/template-detail/{template_id}", "beat sync",
        )
        self.assertIsNotNone(entry)
        self.assertIsNone(entry.duration_seconds)
        self.assertIsNone(entry.slot_count)
        self.assertEqual(entry.edit_cues(), ["beat_pump", "snap_pan", "flash"])


class RouterFallbackTests(unittest.TestCase):
    def test_four_slot_standard_edit_continues_when_both_text_providers_fail(self):
        slots = [BeatSlot(index=i, start_time=2.0 * (i - 1), end_time=2.0 * i, duration=2.0)
                 for i in range(1, 5)]
        state: AgentState = {"theme": "Sài Gòn sau mưa", "slots": slots, "approved_image_count": 4,
                             "bpm": 105.0, "visual_style": "Soft dusk light"}
        unavailable = Response(503, request=Request("POST", "http://localhost/v1/chat/completions"))
        with (
            patch.dict("os.environ", {"CLOUDFLARE_ACCOUNT_ID": "a" * 32, "CLOUDFLARE_API_TOKEN": "test-token",
                                      "CLOUDFLARE_CHAT_MODEL": llm.DEFAULT_CLOUDFLARE_CHAT_MODEL,
                                      "MODEL_NAME": "gemini/gemini-2.5-flash", "FALLBACK_MODELS": ""}),
            patch.object(llm, "load_dotenv"),
            patch.object(llm, "build_9router_client",
                         side_effect=APIStatusError("Service unavailable", response=unavailable, body=None)) as gateway,
            patch.object(llm.requests, "post") as post,
        ):
            post.return_value.__enter__.return_value.json.return_value = {
                "success": True, "result": {"response": {"theme": state["theme"]}},
            }
            planned = {**state, **director_agent.director_agent_node(state)}
            reviewed = critic.critic_node(planned)["blueprint"]
            self.assertEqual(reviewed.archetype, "pure_beat_sync")
            self.assertEqual([scene.slot_index for scene in reviewed.scenes], [1, 2, 3, 4])
            self.assertEqual(len({scene.visual_prompt for scene in reviewed.scenes}), 4)
            self.assertTrue(all(not scene.text_hook_vi for scene in reviewed.scenes))
            self.assertEqual((len(reviewed.seo_titles), len(reviewed.seo_hashtags)), (3, 5))
            timeline = build_timeline(slots, reviewed, "audio.wav", planned)
            self.assertEqual(timeline.slots[-1].end_frame, 8 * FPS)
            self.assertEqual(post.call_count, 2)
            gateway.assert_called_once()

    def test_native_ai_still_requires_a_model_specific_blueprint(self):
        state: AgentState = {"theme": "Phố", "template_kind": "capcut_ai", "capcut_ai_media": "image",
                             "slots": [BeatSlot(index=1, start_time=0.0, end_time=12.0, duration=12.0)]}
        with patch.object(director_agent, "run_9router_request", side_effect=llm.TextRoutesExhausted("Providers failed")):
            with self.assertRaises(llm.TextRoutesExhausted):
                director_agent.director_agent_node(state)

    def test_cloudflare_blueprint_uses_existing_credentials_and_validates_the_scenes(self):
        scenes = [SceneBlueprint(slot_index=index, description="Ảnh phố", visual_prompt="Rainy Saigon street",
                                 text_hook_vi="", capcut_transition="hard_cut", capcut_effect="none")
                  for index in range(1, 4)]
        expected = TemplateBlueprint(theme="Phố", archetype="pure_beat_sync", capcut_ai_effect_tip="Cắt theo nhịp.",
                                     seo_titles=SEO_TITLES, seo_hashtags=SEO_TAGS, scenes=scenes)
        brief = {"theme": "Phố", "forced_archetype": "pure_beat_sync", "slots": [{"index": i} for i in range(1, 4)]}

        def request(client, use_batches):
            blueprint = director_agent._request_blueprint(client, use_batches, "Plan a template.", brief)
            director_agent._validate_blueprint(blueprint, "Phố", [1, 2, 3], "pure_beat_sync")
            return blueprint

        with (
            patch.dict("os.environ", {"CLOUDFLARE_ACCOUNT_ID": "a" * 32, "CLOUDFLARE_API_TOKEN": "test-token",
                                      "CLOUDFLARE_CHAT_MODEL": llm.DEFAULT_CLOUDFLARE_CHAT_MODEL}),
            patch.object(llm, "load_dotenv"),
            patch.object(llm, "build_9router_client") as router,
            patch.object(llm.requests, "post") as post,
        ):
            response = post.return_value.__enter__.return_value
            response.json.return_value = {"success": True, "result": {"response": expected.model_dump()}}
            self.assertEqual(llm.run_9router_request("blueprint", request), expected)
            post.assert_called_once()
            self.assertTrue(post.call_args.args[0].endswith("/ai/run/" + llm.DEFAULT_CLOUDFLARE_CHAT_MODEL))
            self.assertEqual(post.call_args.kwargs["json"]["response_format"],
                             {"type": "json_schema", "json_schema": TemplateBlueprint.model_json_schema()})
            self.assertEqual(post.call_args.kwargs["json"]["messages"][1]["role"], "user")
            self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-token")
            router.assert_not_called()

    def test_cloudflare_retries_a_four_slot_blueprint_after_validation_error(self):
        scenes = [SceneBlueprint(slot_index=index, description="Ảnh phố", visual_prompt="Rainy Saigon street",
                                 text_hook_vi="", capcut_transition="hard_cut", capcut_effect="none")
                  for index in range(1, 5)]
        expected = TemplateBlueprint(theme="Phố", archetype="pure_beat_sync", capcut_ai_effect_tip="Cắt theo nhịp.",
                                     seo_titles=SEO_TITLES, seo_hashtags=SEO_TAGS, scenes=scenes)
        slots = [BeatSlot(index=index, start_time=float(index - 1), end_time=float(index), duration=1.0)
                 for index in range(1, 5)]
        with (
            patch.dict("os.environ", {"CLOUDFLARE_ACCOUNT_ID": "a" * 32, "CLOUDFLARE_API_TOKEN": "test-token",
                                      "CLOUDFLARE_CHAT_MODEL": llm.DEFAULT_CLOUDFLARE_CHAT_MODEL}),
            patch.object(llm, "load_dotenv"),
            patch.object(llm, "build_9router_client") as router,
            patch.object(llm.requests, "post") as post,
        ):
            response = post.return_value.__enter__.return_value
            response.json.side_effect = [
                {"success": True, "result": {"response": expected.model_dump(exclude={"seo_hashtags"})}},
                {"success": True, "result": {"response": expected.model_dump()}},
            ]
            result = director_agent.director_agent_node({"theme": "Phố", "slots": slots,
                                                         "forced_archetype": "pure_beat_sync"})
            self.assertEqual(result["blueprint"], expected)
            self.assertEqual(post.call_count, 2)
            self.assertIn("Validation feedback from the first attempt", post.call_args.kwargs["json"]["messages"][0]["content"])
            router.assert_not_called()

    def test_cloudflare_retries_in_json_object_mode_if_schema_is_rejected(self):
        client = llm.CloudflareChat("a" * 32, llm.DEFAULT_CLOUDFLARE_CHAT_MODEL, 15, "test-token")
        scene = SceneBlueprint(slot_index=1, description="Ảnh phố", visual_prompt="Rainy Saigon street",
                               text_hook_vi="", capcut_transition="hard_cut", capcut_effect="none")
        expected = director_agent.SceneBatch(scenes=[scene])
        with patch.object(llm.requests, "post") as post:
            post.side_effect = [first := Mock(), second := Mock()]
            first.__enter__ = Mock(return_value=Mock(ok=False, status_code=422))
            first.__exit__ = Mock(return_value=False)
            second.__enter__ = Mock(return_value=Mock(ok=True, status_code=200))
            second.__exit__ = Mock(return_value=False)
            second.__enter__.return_value.json.return_value = {"success": True, "result": {"response": expected.model_dump()}}
            result = client.invoke_structured(director_agent.SceneBatch, [("human", "Plan one scene.")])
            self.assertEqual(result, expected)
            self.assertEqual([call.kwargs["json"]["response_format"]["type"] for call in post.call_args_list],
                             ["json_schema", "json_object"])

    def test_cloudflare_invalid_output_or_rate_limit_falls_back_to_9router(self):
        expected = object()

        def request(client, _):
            if not isinstance(client, llm.CloudflareChat):
                return expected
            return llm.invoke_structured(client, TemplateBlueprint, [("system", "Plan a template.")])

        with (
            patch.dict("os.environ", {"CLOUDFLARE_ACCOUNT_ID": "a" * 32, "CLOUDFLARE_API_TOKEN": "test-token",
                                      "CLOUDFLARE_CHAT_MODEL": llm.DEFAULT_CLOUDFLARE_CHAT_MODEL}),
            patch.object(llm, "load_dotenv"),
            patch.object(llm, "build_9router_client", return_value=Mock()) as router,
            patch.object(llm.requests, "post") as post,
            self.assertLogs(llm.logger, level="WARNING") as logs,
        ):
            response = post.return_value.__enter__.return_value
            response.json.return_value = {"success": True, "result": {"response": '{"theme":"incomplete"}'}}
            self.assertIs(llm.run_9router_request("blueprint", request), expected)
            response.ok = False
            response.status_code = 429
            self.assertIs(llm.run_9router_request("blueprint", request), expected)
            self.assertEqual(router.call_count, 2)
        self.assertTrue(any("invalid structured output" in line for line in logs.output))
        self.assertTrue(any("HTTP 429" in line for line in logs.output))

    def test_unavailable_primary_uses_the_configured_fallback(self):
        response = Response(503, request=Request("POST", "http://localhost/v1"))
        op = Mock(side_effect=[APIStatusError("offline", response=response, body=None), "ready"])
        with (
            patch.dict("os.environ", {"MODEL_NAME": "primary", "FALLBACK_MODELS": "primary, alternate",
                                      "CLOUDFLARE_CHAT_MODEL": ""}),
            patch.object(llm, "build_9router_client", side_effect=["primary client", "alternate client"]) as clients,
            self.assertLogs(llm.logger, level="INFO"),
        ):
            self.assertEqual(llm.run_9router_request("trend brief", op), "ready")
        self.assertEqual([call.kwargs["model"] for call in clients.call_args_list], ["primary", "alternate"])
        self.assertEqual([call.args for call in op.call_args_list], [("primary client", False), ("alternate client", True)])

    def test_fallback_blueprint_keeps_absolute_slots_and_the_selected_style(self):
        scene = SceneBlueprint(slot_index=1, description="Ảnh phố", visual_prompt="Light on a quiet street",
                               text_hook_vi="", capcut_transition="hard_cut", capcut_effect="none")
        scenes = [scene.model_copy(update={"slot_index": i}) for i in range(1, 8)]
        seed = TemplateBlueprint(theme="Phố", archetype="ai_transformation", capcut_ai_effect_tip="Cắt theo nhịp.",
                                 seo_titles=SEO_TITLES, seo_hashtags=SEO_TAGS, scenes=scenes[:4])
        brief = {"theme": "Phố", "forced_archetype": "", "slots": [{"index": i} for i in range(1, 8)]}
        responses = [seed, director_agent.SceneBatch(scenes=scenes[4:])]
        with patch.object(director_agent, "invoke_structured", side_effect=responses) as generate:
            result = director_agent._request_blueprint(Mock(), True, "style guidance", brief)
        self.assertEqual([scene.slot_index for scene in result.scenes], list(range(1, 8)))
        self.assertEqual(result.archetype, seed.archetype)
        second_message = json.loads(generate.call_args.args[2][1][1])
        self.assertEqual(second_message["forced_archetype"], seed.archetype)
        self.assertEqual(second_message["total_slot_count"], 7)


class GeminiBackgroundTests(unittest.TestCase):
    def test_router_gemini_precedes_pollinations_and_disables_direct_gemini(self):
        scene = SceneBlueprint(slot_index=1, description="Night market", visual_prompt="Night market", text_hook_vi="",
                               capcut_transition="hard_cut", capcut_effect="none")
        limited = Response(429, request=Request("POST", "http://localhost/v1/images/generations"))
        error = APIStatusError("limited", response=limited, body=None)
        routed_model = "gemini/gemini-3.1-flash-image-preview"
        with (
            Image.new("RGB", (1080, 1920)) as image,
            patch.object(asset_builder, "_generate_background", side_effect=[error, error]) as router,
            patch.object(asset_builder, "_generate_pollinations_background", return_value=image) as pollinations,
            patch.object(asset_builder, "IMAGE_PAUSE_SECONDS", 0),
            patch.dict("os.environ", {"CLOUDFLARE_ACCOUNT_ID": "", "CLOUDFLARE_API_TOKEN": ""}),
            self.assertLogs(asset_builder.logger),
        ):
            direct = Mock()
            self.assertIs(asset_builder._fetch_background(
                scene, Mock(), "cx/gpt-image-2.5", "pollinations-key", look="Photo dump", reference=None,
                validate=Mock(), gemini=direct, gemini_router_model=routed_model,
            ), image)
            self.assertEqual([call.args[1] for call in router.call_args_list], ["cx/gpt-image-2.5", routed_model])
            direct.assert_not_called()
            pollinations.assert_called_once()

    def test_gemini_returns_vertical_image_and_carries_jpeg_reference(self):
        with TemporaryDirectory() as temp, BytesIO() as image_data, Image.new("RGB", (18, 32)) as source:
            source.save(image_data, format="JPEG")
            reference = Path(temp) / "reference.jpg"
            reference.write_bytes(image_data.getvalue())
            image = {"mimeType": "image/jpeg", "data": b64encode(image_data.getvalue()).decode("ascii")}
            with patch.object(asset_builder.requests, "post") as post:
                response = post.return_value.__enter__.return_value
                response.json.return_value = {"candidates": [{"content": {"parts": [
                    {"thought": True, "inlineData": {"mimeType": "image/png", "data": "skip"}}, {"inlineData": image},
                ]}}]}
                with asset_builder._generate_gemini_background(
                    "Night market", reference, api_key="test-key", model="gemini-3.1-flash-image",
                ) as rendered:
                    self.assertEqual(rendered.size, (1080, 1920))
                payload = post.call_args.kwargs["json"]
                self.assertEqual(payload["generationConfig"]["imageConfig"]["aspectRatio"], "9:16")
                self.assertEqual(b64decode(payload["contents"][0]["parts"][1]["inlineData"]["data"]), reference.read_bytes())

    def test_rate_limited_9router_switches_to_gemini_before_pollinations(self):
        scene = SceneBlueprint(slot_index=1, description="Night market", visual_prompt="Night market", text_hook_vi="",
                               capcut_transition="hard_cut", capcut_effect="none")
        limited = Response(429, request=Request("POST", "http://localhost/v1/images/generations"))
        validate = Mock()
        with (
            Image.new("RGB", (1080, 1920)) as image,
            patch.object(asset_builder, "_generate_background", side_effect=APIStatusError("limited", response=limited, body=None)),
            patch.object(asset_builder, "_generate_pollinations_background") as pollinations,
            patch.object(asset_builder, "IMAGE_PAUSE_SECONDS", 0),
            patch.dict("os.environ", {"CLOUDFLARE_ACCOUNT_ID": "", "CLOUDFLARE_API_TOKEN": ""}),
            self.assertLogs(asset_builder.logger, level="INFO"),
        ):
            gemini = Mock(return_value=image)
            self.assertIs(asset_builder._fetch_background(scene, Mock(), "router-model", "test-key", look="Photo dump",
                                                          reference=None, validate=validate, gemini=gemini), image)
            gemini.assert_called_once()
            validate.assert_called_once_with(image)
            pollinations.assert_not_called()


class QualityPipelineTests(unittest.TestCase):
    def test_lyric_layout_wraps_vietnamese_words_without_splitting_them(self):
        text = "Yêu một người chẳng dám đánh mất xa bờ,"
        for width, height in ((1080, 1920), (360, 640)):
            for phrase in (
                text,
                "Đường phố sau mưa sáng đèn, mình cứ đi thôi",
                "Nhịp trống thật nhanh — zoom-in rồi giữ đúng 1,5 giây",
                "cafe\u0301 chiều mưa ☕ rồi nghe câu này",
                "W" * 70,
            ):
                with self.subTest(width=width, phrase=phrase):
                    wrapped, font, _ = lyric_layout(phrase, width, height)
                    if phrase == text:
                        self.assertIn("\n", wrapped)
                    self.assertEqual(wrapped.split(), phrase.split())
                    self.assertTrue(all(font.getlength(line) <= width * 0.65 for line in wrapped.splitlines()))

    def test_lyrics_align_to_audio_excerpt_and_stay_editable_across_cuts(self):
        lrc = "[offset:100]\n[00:09.60]Đèn phố lên\n[00:10.60]Mình đi qua hiên\n[00:12.10]\n".encode()
        cues = parse_lyrics("song.lrc", lrc)
        aligned = align_lyrics(cues, 10.0, 12.0, 30, 60)
        self.assertEqual([(c.start_frame, c.end_frame) for c in aligned], [(0, 15), (15, 60)])
        original = parse_lyrics("song.srt", (
            "1\n00:00:09,500 --> 00:00:10,500\n>> <i>First line</i> [âm nhạc]\n\n"
            "2\n00:00:10,500 --> 00:00:11,000\n&gt;&gt; [âm nhạc]\n"
        ).encode())
        self.assertEqual([cue.text for cue in original], ["First line"])
        self.assertEqual((original[0].start_ms, original[0].end_ms), (9500, 10500))
        slots = [
            BeatSlot(index=1, start_time=10.0, end_time=11.0, duration=1.0),
            BeatSlot(index=2, start_time=11.0, end_time=12.0, duration=1.0),
        ]
        blueprint = TemplateBlueprint(theme="Phố", archetype="lyric_vibe", scenes=[
            SceneBlueprint(slot_index=s.index, description="View", text_hook_vi="", visual_prompt="City",
                           capcut_transition="auto", capcut_effect="auto") for s in slots
        ])
        timeline = build_timeline(slots, blueprint, "audio.wav", {"lyric_cues": cues})
        self.assertEqual(timeline.lyrics, aligned)
        lyric_state: AgentState = {"slots": slots, "forced_archetype": "lyric_vibe", "lyric_cues": cues,
                                   "main_drop_timestamp": 11.0, "directed_effects": True}
        single = {**lyric_state, **resize_image_slots(lyric_state, 1)}
        one_photo = build_timeline(single["slots"], blueprint.model_copy(update={"scenes": blueprint.scenes[:1]}),
                                   timeline.audio, single)
        self.assertEqual([(s.start_frame, s.end_frame) for s in one_photo.slots], [(0, 60)])
        self.assertEqual(one_photo.lyrics, aligned)
        self.assertIsNone(one_photo.background_video)
        with self.assertRaises(ValueError):
            resize_image_slots({"slots": slots}, 1)
        old_bundle = timeline.model_dump()
        old_bundle["lyrics"][0]["text"] = ">> [âm nhạc]"
        self.assertEqual(type(timeline).model_validate(old_bundle).lyrics, aligned[1:])
        with TemporaryDirectory() as scratch:
            folder = Path(scratch)
            srt = folder / "lyrics.srt"
            write_lyrics_srt(srt, timeline.lyrics, timeline.fps)
            self.assertIn("00:00:00,500 --> 00:00:02,000", srt.read_text(encoding="utf-8"))
            audio = folder / timeline.audio
            sf.write(audio, np.zeros(16000), 8000)
            for slot in timeline.slots:
                with Image.new("RGB", (90, 160), "black") as image:
                    image.save(folder / slot.image)
            preview = folder / "preview.mp4"
            render_preview(preview, timeline, folder)
            from moviepy import VideoFileClip

            with VideoFileClip(str(preview)) as video:
                self.assertGreater(video.get_frame(0.75).max(), 150)
            if find_spec("pycapcut") is not None:
                from src.tools.capcut_draft import export_draft
                from src.tools.draft_quality import QUALITY_NAME, validate_generated_draft

                draft = export_draft(timeline, folder / "drafts", "lyrics", audio)
                photo_draft = export_draft(one_photo, folder / "drafts", "lyrics-one-photo", audio)
                photo_project = json.loads((photo_draft / "draft_content.json").read_text(encoding="utf-8"))
                self.assertEqual({track["type"]: len(track["segments"]) for track in photo_project["tracks"]},
                                 {"video": 1, "audio": 1, "text": 2})
                project = json.loads((draft / "draft_content.json").read_text(encoding="utf-8"))
                self.assertEqual(json.loads((draft / QUALITY_NAME).read_bytes())["structure"], "passed")
                project["materials"]["video_effects"].append({"id": "external"})
                with self.assertRaisesRegex(ValueError, "catalog resources"):
                    validate_generated_draft(project, timeline, draft, draft)
                project["materials"]["video_effects"].clear()
                music = next(track for track in project["tracks"] if track["name"] == "Nhạc")
                music["segments"][0]["target_timerange"]["start"] = 10
                with self.assertRaisesRegex(ValueError, "continuous clip"):
                    validate_generated_draft(project, timeline, draft, draft)
                track = next(track for track in project["tracks"] if track["name"] == "Lời bài hát")
                self.assertEqual(
                    [(c["target_timerange"]["start"], c["target_timerange"]["duration"]) for c in track["segments"]],
                    [(0, 500_000), (500_000, 1_500_000)],
                )
                self.assertTrue(track["segments"][0]["common_keyframes"])
                text_material = project["materials"]["texts"][0]
                self.assertEqual(text_material["font_name"], "Lora")
                self.assertEqual(text_material["type"], "text")
                self.assertFalse(text_material["force_apply_line_max_width"])
                self.assertFalse(json.loads(text_material["content"])["styles"][0]["strokes"])
                hook = "Tưởng deadline xong, ai ngờ sếp nhắn"
                hook_slot = timeline.slots[0].model_copy(update={"text_hook_vi": hook})
                hook_timeline = timeline.model_copy(update={
                    "archetype": "hook_only", "lyrics": [], "slots": [hook_slot, timeline.slots[1]],
                })
                hook_draft = export_draft(hook_timeline, folder / "drafts", "hook", audio)
                hook_project = json.loads((hook_draft / "draft_content.json").read_text(encoding="utf-8"))
                hook_material = hook_project["materials"]["texts"][0]
                hook_markdown = json.loads(hook_material["content"])["text"]
                self.assertEqual(hook_markdown.split(), hook.split())
                self.assertEqual(hook_material["type"], "text")
                self.assertEqual(hook_material["line_max_width"], 1.0)

    def test_music_screen_checks_the_full_source_and_old_ranges_remain_renderable(self):
        rate = 8000
        samples = np.full((rate * 40, 2), 0.16, dtype=np.float32)
        samples[:rate * 15] = 0.28
        for start in (4, 9, 15):
            samples[rate * start:rate * start + rate // 2] = 0.001
        with TemporaryDirectory() as scratch:
            folder = Path(scratch)
            wav = folder / "source.wav"
            sf.write(wav, samples[:rate * 12], rate)
            self.assertTrue(has_disruptive_audio_gaps(wav))
            sf.write(wav, samples, rate)
            self.assertTrue(has_disruptive_audio_gaps(wav))
            sf.write(wav, samples[rate * 16:], rate)
            self.assertFalse(has_disruptive_audio_gaps(wav))
            sf.write(wav, samples, rate)
            trimmed = asset_builder._prepare_audio(wav, folder, 16.0, 28.0)
            actual, actual_rate = sf.read(trimmed, always_2d=True)
            self.assertEqual(actual_rate, rate)
            self.assertEqual(actual.shape, (rate * 12, 2))
            np.testing.assert_array_equal(actual[[0, -1]], 0)
            np.testing.assert_allclose(actual[rate * 4], 0.16, atol=1e-4)

    def test_download_preserves_audio_beyond_video_metadata_and_four_minutes(self):
        rate = 8000
        with TemporaryDirectory() as scratch:
            folder = Path(scratch)
            downloaded = folder / "downloaded.wav"
            samples = np.zeros(246 * rate, dtype=np.float32)
            t = np.arange(rate) / rate
            samples[-rate:] = 0.3 * np.sin(2 * np.pi * 440 * t)
            sf.write(downloaded, samples, rate)
            client = Mock()
            client.extract_info.return_value = {"duration": 245.0}
            client.prepare_filename.return_value = str(downloaded)
            with (
                patch.object(trend_hunter, "TREND_AUDIO_PATH", folder / "trending_auto.mp3"),
                patch.object(trend_hunter, "YoutubeDL") as downloader,
            ):
                downloader.return_value.__enter__.return_value = client
                audio, _ = trend_hunter._download_audio("https://www.youtube.com/watch?v=12345678901", get_ffmpeg_exe())
            decoded, decoded_rate = sf.read(audio)
            self.assertEqual(len(decoded) / decoded_rate, 246.0)
            self.assertGreater(np.max(np.abs(decoded[-decoded_rate:])), 0.2)

    def test_single_photo_ai_handoff_uses_two_scenes_and_keeps_both_images_in_compact_zip(self):
        original = [BeatSlot(index=1, start_time=30.0, end_time=66.0, duration=36.0)]
        slots = single_photo_slots(original, 40.0, media_kind="video")
        self.assertEqual([(slot.start_time, slot.end_time) for slot in slots], [(30.0, 40.0), (40.0, 66.0)])
        self.assertEqual(single_photo_slots(original, None, media_kind="video")[0].end_time, 48.0)
        self.assertEqual(single_photo_slots(original, None, beats=[35.0, 38.0, 44.0], media_kind="video")[0].end_time, 44.0)
        self.assertEqual(choose_capcut_ai_media({"custom_idea": "Ảnh sang video, máy quay tiến nhẹ"}), "video")
        self.assertEqual(choose_capcut_ai_media({"custom_idea": "Video cosplay", "capcut_ai_media": "image"}), "image")
        self.assertEqual(choose_capcut_ai_media({"custom_idea": "Dùng Dreamina Seedance 2.5"}), "video")
        self.assertEqual(choose_capcut_ai_model({"custom_idea": "poster có chữ"}, "image"), "GPT Image 2")
        self.assertEqual(choose_capcut_ai_model({"custom_idea": "poster bằng Nano Banana 3"}, "image"), "Nano Banana 3")
        self.assertEqual(choose_capcut_ai_model({"custom_idea": "dùng GPT Image 2"}, "video"), "Dreamina Seedance 1.0 Fast")
        blueprint = TemplateBlueprint(theme="Cyberpunk", archetype="ai_transformation", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Portrait", text_hook_vi="",
                           visual_prompt="A teal flight suit", capcut_transition="auto", capcut_effect="auto")
            for slot in slots
        ])
        state: AgentState = {"template_kind": "capcut_ai", "main_drop_timestamp": 40.0, "directed_effects": True}
        video_slots = single_photo_slots(original, 40.0, media_kind="video")
        timeline = build_timeline(video_slots, blueprint, "audio.wav", {**state, "capcut_ai_media": "video"})
        self.assertEqual(timeline.slots[1].transition, "prism_reveal")
        self.assertEqual(timeline.slots[1].motion, "reveal_settle")
        with TemporaryDirectory() as scratch:
            folder = Path(scratch)
            (folder / "clean_bg").mkdir()
            guide = folder / "timeline_guide.md"
            asset_builder._write_guide(guide, timeline, blueprint)
            self.assertIn("Vệt sáng xanh tím", guide.read_text(encoding="utf-8"))
            files = [folder / AI_HANDOFF_NAME]
            image_handoff = write_ai_handoff(folder / "image_handoff.json", timeline, blueprint)
            self.assertEqual(image_handoff.media_kind, "image")
            self.assertEqual(image_handoff.suggested_models[0], "Seedream 4.3")
            self.assertIn("one still image", image_handoff.prompt)
            self.assertIn("teal flight suit", image_handoff.prompt)
            self.assertNotIn("Motion direction", image_handoff.prompt)
            selected = write_ai_handoff(folder / "selected.json", timeline, blueprint, "video",
                                        model="Seedance 2.5 Flash")
            self.assertEqual(selected.suggested_models[0], "Seedance 2.5 Flash")
            self.assertEqual(selected.video_settings.model, selected.suggested_models[0])
            write_ai_handoff(files[0], timeline, blueprint, "video")
            for slot in timeline.slots:
                files.append(folder / slot.clean_background)
                with Image.new("RGB", (90, 160), (30 * len(files), 60, 100)) as image:
                    image.save(files[-1])
                    image.save(folder / slot.image)
            files.append(folder / timeline.audio)
            rate = 8000
            samples = np.zeros(rate * 36, dtype=np.float32)
            samples[-rate:] = 0.3 * np.sin(2 * np.pi * 440 * np.arange(rate) / rate)
            sf.write(files[-1], samples, rate)
            preview = folder / "preview.mp4"
            render_preview(preview, timeline, folder)
            decoded_preview = subprocess.run(
                [get_ffmpeg_exe(), "-v", "error", "-i", str(preview), "-vn", "-ac", "1", "-ar", str(rate),
                 "-f", "f32le", "pipe:1"], check=True, capture_output=True,
            )
            preview_audio = np.frombuffer(decoded_preview.stdout, dtype="<f4")
            self.assertAlmostEqual(len(preview_audio) / rate, 36, delta=1 / FPS)
            self.assertGreater(np.max(np.abs(preview_audio[-rate // 2:])), 0.2)
            files.append(folder / "timeline.json")
            files[-1].write_text(timeline.model_dump_json(), encoding="utf-8")
            archive_path = packager._create_compact_archive(folder / "test.zip", files, folder)
            with ZipFile(archive_path) as archive:
                archived_timeline = Timeline.model_validate_json(archive.read("timeline.json"))
                handoff = CapCutAIHandoff.model_validate_json(archive.read(AI_HANDOFF_NAME))
                self.assertEqual(handoff.replaceable_photo_count, 1)
                self.assertEqual((handoff.after_start_frame, handoff.after_end_frame), (300, 1080))
                self.assertEqual(handoff.after_duration, 26.0)
                self.assertEqual(handoff.media_kind, "video")
                self.assertEqual(handoff.suggested_models[0], "Dreamina Seedance 1.0 Fast")
                self.assertEqual(handoff.video_settings.model_dump(), {
                    "model": "Dreamina Seedance 1.0 Fast", "duration_seconds": 5,
                    "resolution": "720p", "max_credits": 0,
                })
                self.assertIn("teal flight suit", handoff.prompt)
                self.assertIn("Motion direction: Portrait", handoff.prompt)
                self.assertIn("generated audio", handoff.prompt)
                self.assertIn("0 credits", handoff.acceptance_check)
                self.assertIn("CapCut Mobile", handoff.acceptance_check)
                self.assertFalse(handoff.native_regeneration_verified)
                for name in (handoff.sample_photo, handoff.demo_after_image, handoff.audio):
                    self.assertIn(name, archive.namelist())
            if find_spec("pycapcut") is not None:
                from src.tools.capcut_draft import draft_from_bundle
                from src.tools.draft_quality import PLAYBACK_NAME, QUALITY_NAME, record_playback

                bundle_hash = "a" * 64
                old_draft = folder / "drafts" / f"CapCut-{bundle_hash[:16]}"
                old_draft.mkdir(parents=True)
                old_content = old_draft / "draft_content.json"
                old_content.write_text("legacy draft", encoding="utf-8")
                draft = draft_from_bundle(archive_path, folder / "drafts", bundle_hash=bundle_hash)
                self.assertEqual(draft.name, f"CapCut-{bundle_hash[:16]}-AI-Authoring")
                self.assertEqual(old_content.read_text(encoding="utf-8"), "legacy draft")
                content = json.loads((draft / "draft_content.json").read_bytes())
                visual_track, = [track for track in content["tracks"] if track["type"] == "video"]
                source_segment, = visual_track["segments"]
                source_media, = content["materials"]["videos"]
                self.assertEqual(source_segment["material_id"], source_media["id"])
                self.assertEqual(source_media["type"], "photo")
                self.assertEqual(source_segment["target_timerange"], {"start": 0, "duration": 36_000_000})
                self.assertFalse(source_segment["common_keyframes"])
                self.assertFalse(content["materials"]["effects"])
                music_track = next(track for track in content["tracks"] if track["type"] == "audio")
                self.assertEqual(music_track["segments"][0]["target_timerange"], {"start": 0, "duration": 36_000_000})
                self.assertEqual(Timeline.model_validate_json((draft / "timeline.json").read_bytes()), archived_timeline)
                imported = CapCutAIHandoff.model_validate_json((draft / AI_HANDOFF_NAME).read_bytes())
                self.assertEqual(imported.prompt, handoff.prompt)
                for name in (imported.sample_photo, imported.demo_after_image, imported.audio):
                    self.assertTrue((draft / name).is_file())
                self.assertEqual(Path(source_media["path"]), draft / imported.sample_photo)
                quality = json.loads((draft / QUALITY_NAME).read_bytes())
                self.assertEqual(quality["replaceable_media_count"], 1)
                self.assertEqual(quality["native_ai_regeneration"], "pending")
                self.assertFalse((draft / PLAYBACK_NAME).exists())
                second_photo = folder / "photo-b.png"
                with Image.new("RGB", (90, 160), "white") as image:
                    image.save(second_photo)
                with self.assertRaisesRegex(ValueError, "Native CapCut AI regeneration is pending"):
                    record_playback(draft, second_photo=second_photo)
                self.assertFalse((draft / PLAYBACK_NAME).exists())

    def test_ai_image_uses_one_source_for_the_full_music_and_a_separate_edit_prompt(self):
        from src.graph.workflow import _analyze_for_template

        original = [BeatSlot(index=1, start_time=30.0, end_time=40.0, duration=10.0),
                    BeatSlot(index=2, start_time=40.0, end_time=54.0, duration=14.0)]
        state: AgentState = {"theme": "Tết ấm áp", "template_kind": "capcut_ai", "capcut_ai_media": "image",
                             "custom_idea": "poster có chữ"}
        with patch("src.graph.workflow.beat_analyzer_node", return_value={"slots": original,
                    "main_drop_timestamp": 40.0}):
            state.update(_analyze_for_template(state))
        self.assertEqual(state["cut_timestamps"], [])
        self.assertEqual(state["main_drop_timestamp"], 40.0)
        self.assertEqual([(s.start_time, s.end_time) for s in state["slots"]], [(30.0, 54.0)])
        scene = SceneBlueprint(slot_index=1, description="Edit Image 1 into a golden New Year poster",
                               visual_prompt="A candid portrait in window light", text_hook_vi="",
                               capcut_transition="hard_cut", capcut_effect="none")
        blueprint = TemplateBlueprint(theme=state["theme"], archetype="ai_transformation", scenes=[scene],
                                      capcut_ai_effect_tip="Dùng Hiệu ứng AI trên ảnh nguồn.",
                                      seo_titles=SEO_TITLES, seo_hashtags=SEO_TAGS)
        with patch.object(director_agent, "_request_blueprint", return_value=blueprint) as request, \
                patch.object(director_agent, "run_9router_request", side_effect=lambda _, callback, **kw: callback(None, False)):
            state.update(director_agent.director_agent_node(state))
        self.assertIn("TARGET IMAGE EDIT", request.call_args.args[2])
        self.assertEqual(state["capcut_ai_model"], "GPT Image 2")
        timeline = build_timeline(state["slots"], state["blueprint"], "audio.wav", state)
        self.assertEqual([(s.start_frame, s.end_frame, s.motion) for s in timeline.slots], [(0, 720, "none")])
        self.assertEqual(timeline.main_drop_frame, 300)
        with TemporaryDirectory() as scratch:
            folder = Path(scratch)
            source = folder / "source.mp3"
            source.touch()

            def prepare_audio(_source, destination, start, end):
                audio = destination / "audio.wav"
                sf.write(audio, np.zeros(round(8000 * (end - start))), 8000)
                return audio

            def render_slot(path, clean_path, *_args, **_kwargs):
                with Image.new("RGB", (1080, 1920), "gray") as image:
                    image.save(path)
                    image.save(clean_path)

            with (
                patch.object(asset_builder, "_prepare_audio", side_effect=prepare_audio),
                patch.object(asset_builder, "_create_image_client", return_value=None),
                patch.object(asset_builder, "_render_slot", side_effect=render_slot) as render,
                patch.object(asset_builder, "render_preview", side_effect=lambda path, *_: path.write_bytes(b"preview")),
            ):
                result = asset_builder.asset_builder_node({**state, "audio_path": source, "output_dir": folder})
            render.assert_called_once()
            self.assertEqual(len(result["slot_image_paths"]), 1)
            self.assertIsNone(render.call_args.kwargs["reference"])
            bundle_dir = result["asset_dir"]
            handoff = CapCutAIHandoff.model_validate_json((bundle_dir / AI_HANDOFF_NAME).read_bytes())
            self.assertTrue(handoff.full_clip_image_effect)
            self.assertIsNone(handoff.demo_after_image)
            self.assertEqual((handoff.after_start_frame, handoff.after_end_frame), (0, 720))
            self.assertIsNone(handoff.desktop_source_end_frame)
            self.assertEqual(handoff.creator_task_publish_route, "zip_space_mobile")
            self.assertEqual(desktop_ai_source_frames(720, FPS), 120)
            self.assertEqual(desktop_ai_source_frames(90, FPS), 90)
            invalid = json.loads(handoff.model_dump_json())
            invalid["desktop_source_end_frame"] = 286
            with self.assertRaisesRegex(ValidationError, "9.5 seconds"):
                CapCutAIHandoff.model_validate_json(json.dumps(invalid))
            self.assertIn(scene.description, handoff.prompt)
            self.assertNotIn(scene.visual_prompt, handoff.prompt)
            self.assertIn("supplied prompt", handoff.acceptance_check)
            self.assertIn("Upload to Space", handoff.acceptance_check)
            self.assertIn("CapCut Mobile", handoff.acceptance_check)
            self.assertFalse(handoff.native_regeneration_verified)
            guide = result["timeline_guide_path"].read_text(encoding="utf-8")
            self.assertIn("24.00s", guide)
            self.assertIn("CapCut Mobile", guide)
            archive = packager._create_compact_archive(folder / "image.zip", [
                bundle_dir / name for name in (AI_HANDOFF_NAME, "timeline.json", handoff.sample_photo, handoff.audio)
            ], bundle_dir)
            if find_spec("pycapcut") is not None:
                from src.tools.capcut_draft import draft_from_bundle
                from src.tools.draft_quality import QUALITY_NAME, _check_tracks

                draft = draft_from_bundle(archive, folder / "drafts")
                content = json.loads((draft / "draft_content.json").read_bytes())
                self.assertEqual(len(content["materials"]["videos"]), 1)
                visual, = [track for track in content["tracks"] if track["type"] == "video"]
                audio, = [track for track in content["tracks"] if track["type"] == "audio"]
                self.assertEqual(visual["segments"][0]["target_timerange"], {"start": 0, "duration": 24_000_000})
                self.assertEqual(audio["segments"][0]["target_timerange"], {"start": 0, "duration": 24_000_000})
                quality = json.loads((draft / QUALITY_NAME).read_bytes())
                self.assertEqual(quality["desktop_source_end_frame"], 720)
                self.assertEqual(quality["final_timeline_end_frame"], 720)
                self.assertEqual(quality["native_ai_regeneration"], "pending")
                _check_tracks(content, timeline)
                imported = CapCutAIHandoff.model_validate_json((draft / AI_HANDOFF_NAME).read_bytes())
                self.assertTrue(imported.full_clip_image_effect)
                self.assertTrue((draft / imported.sample_photo).is_file())
                self.assertIsNone(imported.demo_after_image)

    def test_ai_reveal_binds_music_and_movement_to_the_existing_cut(self):
        cut = 94 / FPS
        slots = [BeatSlot(index=1, start_time=0.0, end_time=cut, duration=cut),
                 BeatSlot(index=2, start_time=cut, end_time=10.0, duration=10.0 - cut)]
        blueprint = TemplateBlueprint(theme="Street fashion", archetype="ai_transformation", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Portrait", text_hook_vi="",
                           visual_prompt="Satin jacket", capcut_transition="auto", capcut_effect="auto")
            for slot in slots
        ])
        state: AgentState = {"template_kind": "capcut_ai", "main_drop_timestamp": cut, "directed_effects": True}
        image = build_timeline(slots, blueprint, "audio.wav", {**state, "capcut_ai_media": "image", "bpm": 132})
        video = build_timeline(slots, blueprint, "audio.wav", {**state, "capcut_ai_media": "video", "bpm": 132,
                                                                  "custom_idea": "Neon remix"})
        slow = build_timeline(slots, blueprint, "audio.wav", {**state, "capcut_ai_media": "image", "bpm": 72})
        for timeline, transition, motion in ((image, "shutter_reveal", "reveal_push"),
                                             (video, "prism_reveal", "reveal_settle"),
                                             (slow, "film_leak", "reveal_float")):
            before, after = timeline.slots
            self.assertEqual((before.end_frame, after.start_frame, timeline.main_drop_frame), (94, 94, 94))
            self.assertEqual((before.motion, after.transition, after.motion), ("none", transition, motion))
            self.assertFalse(after.beat_motion_frames)
        self.assertLess(image.slots[1].transition_frames, slow.slots[1].transition_frames)

    def test_studio_keeps_ai_bundle_for_creator_without_opening_desktop(self):
        from src.tools import studio_jobs

        bundle = Path("planned.zip")
        manager = studio_jobs.StudioJobs()
        job = studio_jobs.StudioJob(Path("run-test"), {"template_kind": "capcut_ai", "capcut_ai_media": "video"})
        result = {"template_kind": "capcut_ai", "telegram_message_id": 42, "capcut_import_zip": bundle}
        with (
            patch.object(studio_jobs, "os", Mock(name="os", getenv=Mock(return_value=None))) as studio_os,
            patch("src.graph.workflow.run_workflow", return_value=result) as workflow,
            patch("src.tools.capcut_draft.open_delivered_bundle") as opener,
        ):
            studio_os.name = "nt"
            manager._run(job, None)
            self.assertFalse(job.error)
            self.assertTrue(workflow.call_args.args[0]["open_capcut_after_delivery"])
            self.assertEqual(workflow.call_args.args[0]["capcut_ai_media"], "video")
            opener.assert_not_called()
            workflow.side_effect = RuntimeError("Telegram failed")
            opener.reset_mock()
            manager._run(studio_jobs.StudioJob(Path("failed-run")), None)
            opener.assert_not_called()

    def test_telegram_ai_prompt_stays_intact_and_retries_without_resending_zip(self):
        spec = CapCutAIHandoff(title="AI sample", fps=30, width=1080, height=1920, sample_photo="sample.jpg",
                               audio="audio.wav", after_start_frame=0, after_end_frame=300, prompt="Use this portrait.")
        caption, reply = packager._ai_delivery_text("Import ZIP", spec)
        self.assertIn(spec.prompt, caption)
        self.assertIsNone(reply)
        spec.prompt = "Preserve the face and keep skin tones natural. " * 30
        caption, reply = packager._ai_delivery_text("ZIP " * 250, spec)
        self.assertLessEqual(len(caption.encode("utf-16-le")) // 2, packager.TELEGRAM_CAPTION_LIMIT)
        self.assertTrue(reply.endswith(spec.prompt))
        record = {"archive": "bundle.zip", "upload": "bundle.zip", "caption": caption,
                  "message_id": None, "ai_prompt_reply": reply}
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with (
                patch.object(packager, "_send_document", return_value=7) as send_zip,
                patch.object(packager, "_send_ai_prompt", side_effect=[RuntimeError("offline"), 8]) as send_prompt,
            ):
                with self.assertRaisesRegex(RuntimeError, "received the ZIP"):
                    packager._deliver_archive(record, directory, directory)
                saved = read_delivery(directory)
                self.assertEqual(saved["message_id"], 7)
                self.assertFalse(delivery_complete(saved))
                self.assertEqual(packager._deliver_archive(saved, directory, directory), 7)
                self.assertTrue(delivery_complete(read_delivery(directory)))
                send_zip.assert_called_once()
                self.assertEqual(send_prompt.call_count, 2)
                send_prompt.assert_called_with(reply, 7)

    @unittest.skipUnless(find_spec("cv2"), "CapCut Desktop optional dependency")
    def test_desktop_requires_one_unique_project_cover(self):
        colors = np.random.default_rng(970).integers(0, 256, (52, 30, 3), dtype=np.uint8)
        with Image.fromarray(colors) as noise, noise.resize((270, 480), Image.Resampling.BICUBIC) as cover:
            with cover.resize((142, 252), Image.Resampling.LANCZOS) as thumbnail, Image.new("RGB", (860, 600)) as screen:
                # The project library displays a landscape crop of the portrait cover.
                with thumbnail.crop((0, 78, 142, 174)) as card:
                    screen.paste(card, (93, 220))
                    match = find_project_cover(screen, cover)
                    self.assertIsNotNone(match)
                    self.assertLess(abs(match[0] - 164), 6)
                    self.assertLess(abs(match[1] - 268), 6)
                    screen.paste(card, (420, 220))
                    self.assertIsNone(find_project_cover(screen, cover))

    def test_failed_telegram_delivery_does_not_open_desktop(self):
        import main

        with (
            patch("src.graph.workflow.run_workflow", side_effect=RuntimeError("Still pending")),
            patch.object(main, "_open_delivery_draft") as open_desktop,
            self.assertLogs(main.logger, level="ERROR"),
        ):
            self.assertEqual(main._run_once({"open_capcut_after_delivery": True}), 1)
        open_desktop.assert_not_called()

    def test_velocity_pacing_keeps_hook_and_outro_around_rapid_beats(self):
        rate, hop = 1000, 10
        anchors = np.arange(20, 2300, 60)
        onset = np.zeros(2400)
        onset[anchors] = 0.55
        onset[200] = 1.0
        bass = np.zeros_like(onset)
        bass[200] = 1.0
        cuts, drop = _select_clip_cuts(onset, bass, anchors, [2000], rate, hop, 24000)
        self.assertEqual(drop, 2000)
        self.assertEqual(cuts[0], 2000)
        self.assertTrue(1200 <= 24000 - cuts[-1] <= 1800)
        self.assertTrue(12 <= len(cuts) <= 18)
        intervals = np.diff([0, *cuts, 24000])
        self.assertTrue(all(intervals >= 450))
        self.assertGreaterEqual(sum(450 <= gap <= 850 for gap in intervals[1:-1]), 6)

    def test_post_drop_effects_render_on_expected_frames(self):
        boundaries = [0.0, 2.0, 2.6, 3.2, 3.8, 5.2]
        slots = [BeatSlot(index=i, start_time=start, end_time=end, duration=end - start)
                 for i, (start, end) in enumerate(zip(boundaries, boundaries[1:]), 1)]
        blueprint = TemplateBlueprint(theme="Nhịp đêm", archetype="pure_beat_sync", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Cảnh phố", visual_prompt="City",
                           text_hook_vi="", capcut_transition="Dissolve", capcut_effect="None")
            for slot in slots
        ])
        timeline = build_timeline(slots, blueprint, "audio.wav", {"main_drop_timestamp": 2.0})
        self.assertEqual([slot.motion for slot in timeline.slots],
                         ["none", "beat_pump", "beat_pump", "beat_pump", "none"])
        self.assertEqual([slot.transition for slot in timeline.slots],
                         ["hard_cut", "flash", "hard_cut", "flash", "hard_cut"])
        self.assertEqual(timeline.slots[1].transition_frames, 3)
        self.assertAlmostEqual(_zoom_factor("beat_pump", 0.0, 0.6), 1.22)
        self.assertAlmostEqual(_zoom_factor("beat_pump", 0.25, 0.6), 1.02)
        self.assertLess(_zoom_factor("beat_pump", 0.1, 0.6), 1.08)
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            for slot in timeline.slots:
                with Image.new("RGB", (120, 212), (35, 35, 35)) as image:
                    image.save(directory / slot.image)
            sf.write(directory / timeline.audio, np.zeros(5200 * 8), 8000)
            preview = directory / "preview.mp4"
            render_preview(preview, timeline, directory)
            arg = [get_ffmpeg_exe(), "-v", "error", "-i", str(preview)]
            gray = subprocess.run(
                [*arg, "-an", "-vf", "scale=1:1,format=gray", "-f", "rawvideo", "-"],
                capture_output=True, check=True,
            ).stdout
            subprocess.run([*arg, "-map", "0:a:0", "-f", "null", "-"], capture_output=True, check=True)
        self.assertEqual(len(gray), timeline.slots[-1].end_frame)
        self.assertGreater(gray[60], 200)
        self.assertGreater(gray[61], gray[62])
        self.assertGreater(gray[62], gray[63] + 15)
        self.assertLess(gray[78], 55)
        self.assertGreater(gray[96], 200)
        self.assertLess(gray[114], 55)

    def test_twelve_second_source_keeps_all_samples(self):
        rate = 8000
        samples = np.zeros((12 * rate, 2), dtype=np.float32)

    def test_directed_effects_keep_edit_boundaries_and_space_flashes(self):
        transitions = ("flash", "flash", "whip_left", "flash", "zoom_match", "dip_to_black", "whip_right")
        slots = [BeatSlot(index=i + 1, start_time=i * 0.5, end_time=(i + 1) * 0.5, duration=0.5)
                 for i in range(len(transitions))]
        blueprint = TemplateBlueprint(theme="Cắt theo nhịp", archetype="ai_video_motion", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Phố", visual_prompt="City", text_hook_vi="",
                           capcut_transition=transition, capcut_effect="tilt_pulse")
            for slot, transition in zip(slots, transitions, strict=True)
        ])
        plan = build_timeline(slots, blueprint, "audio.wav", {
            "directed_effects": True, "main_drop_timestamp": 0.5, "beat_drop_timestamps": [1.5],
        })
        self.assertEqual([slot.start_frame for slot in plan.slots], list(range(0, 105, 15)))
        self.assertEqual([slot.transition for slot in plan.slots], [
            "hard_cut", "flash", "whip_left", "flash", "zoom_match", "dip_to_black", "hard_cut",
        ])
        self.assertEqual([slot.motion for slot in plan.slots], ["none", *(["tilt_pulse"] * 5), "none"])
        plan = build_timeline(slots, blueprint, "audio.wav", {
            "directed_effects": True, "main_drop_timestamp": 0.5, "beat_drop_timestamps": [1.0],
        })
        self.assertEqual(plan.slots[3].transition, "hard_cut")

    def test_new_effects_render_and_export_with_layered_keyframes(self):
        edits = (("hard_cut", "none"), ("roll_reveal", "snap_pan"),
                 ("push_up", "lift"), ("pull_match", "pull_back"),
                 ("sweep_northeast", "kick_right"), ("dip_to_navy", "portrait_float"), ("hard_cut", "none"))
        slots = [BeatSlot(index=i + 1, start_time=i * 0.5, end_time=(i + 1) * 0.5, duration=0.5)
                 for i in range(len(edits))]
        blueprint = TemplateBlueprint(theme="Cắt theo nhịp", archetype="ai_video_motion", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Phố", visual_prompt="City", text_hook_vi="",
                           capcut_transition=transition, capcut_effect=motion)
            for slot, (transition, motion) in zip(slots, edits, strict=True)
        ])
        state: AgentState = {"directed_effects": True, "main_drop_timestamp": 0.5, "strong_beat_timestamps": [1., 2.]}
        plan = build_timeline(slots, blueprint, "audio.wav", state)
        self.assertEqual([(slot.transition, slot.motion) for slot in plan.slots], list(edits))
        quiet = build_timeline(slots, blueprint.model_copy(update={"archetype": "lyric_vibe"}), "audio.wav", state)
        self.assertTrue(all(slot.transition not in {"roll_reveal", "push_up", "sweep_northeast"}
                            and slot.motion not in {"snap_pan", "kick_right"} for slot in quiet.slots))
        with TemporaryDirectory() as scratch:
            folder = Path(scratch)
            audio = folder / plan.audio
            sf.write(audio, np.zeros(8000 * len(edits) // 2), 8000)
            (folder / "clean_bg").mkdir()
            images = {}
            for slot in plan.slots:
                image_path = folder / slot.clean_background
                with Image.new("RGB", (90, 160), (20 * slot.index, 120, 60)) as image:
                    image.save(image_path)
                    image.save(folder / slot.image)
                images[slot.index] = image_path
            preview = folder / "preview.mp4"
            render_preview(preview, plan, folder)
            self.assertGreater(preview.stat().st_size, 0)
            xml = folder / "timeline.fcpxml"
            write_fcpxml(xml, plan)
            tree = ElementTree.parse(xml)
            self.assertEqual([marker.get("value") for marker in tree.findall(".//marker")],
                             ["roll reveal", "push up", "pull match", "sweep northeast", "dip to navy"])
            self.assertEqual(len(tree.findall(".//param[@name='position']")), 4)
            if find_spec("pycapcut") is not None:
                from src.tools.capcut_draft import export_draft

                draft = export_draft(plan, folder / "drafts", "effects", audio, images)
                content = (draft / "draft_content.json").read_text(encoding="utf-8-sig")
                self.assertIn("KFTypePositionX", content)
                self.assertIn("KFTypePositionY", content)
                self.assertIn("KFTypeRotation", content)
                project = json.loads(content)
                self.assertEqual({track["type"] for track in project["tracks"]}, {"audio", "video"})
                self.assertFalse(project["materials"].get("effects"))
                self.assertFalse(project["materials"].get("transitions"))

    def test_theme_defaults_prefer_creator_idea_and_keep_lyric_effects_subtle(self):
        slots = [BeatSlot(index=i + 1, start_time=i * 0.5, end_time=(i + 1) * 0.5, duration=0.5)
                 for i in range(5)]
        blueprint = TemplateBlueprint(theme="Khoe siêu xe", archetype="pure_beat_sync", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Phố", visual_prompt="City", text_hook_vi="",
                           capcut_transition="auto", capcut_effect="auto")
            for slot in slots
        ])
        state: AgentState = {"directed_effects": True, "main_drop_timestamp": 0.5}
        showcase = build_timeline(slots, blueprint, "audio.wav", state)
        self.assertEqual((showcase.slots[1].transition, showcase.slots[1].motion), ("zoom_match", "impact_recoil"))
        trip = build_timeline(slots, blueprint, "audio.wav", {**state, "custom_idea": "Đi du lịch"})
        self.assertEqual((trip.slots[1].transition, trip.slots[1].motion), ("sweep_down", "lift"))
        lyric = build_timeline(slots, blueprint.model_copy(update={"archetype": "lyric_vibe"}), "audio.wav",
                               {**state, "custom_idea": "Kỷ niệm"})
        self.assertEqual((lyric.slots[1].transition, lyric.slots[1].motion), ("soft_zoom_blend", "soft_breathe"))
        self.assertEqual(lyric.slots[0].motion, "none")
        self.assertEqual(lyric.slots[-1].transition, "hard_cut")

    def test_edit_comparison_keeps_all_approved_slots_and_reports_public_references(self):
        from src.tools import edit_planner

        boundaries = [10., 12., *(12. + i for i in range(1, 18)), 31.]
        slots = [BeatSlot(index=i, start_time=start, end_time=end, duration=end - start)
                 for i, (start, end) in enumerate(zip(boundaries, boundaries[1:]), 1)]
        blueprint = TemplateBlueprint(theme="Khoe siêu xe", archetype="pure_beat_sync", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Xe", visual_prompt="Car", text_hook_vi="",
                           capcut_transition="hard_cut", capcut_effect="none") for slot in slots
        ])
        benchmark = capcut_learner.TemplateBenchmark(
            template_id="1234567890123456789", url="https://www.capcut.com/template-detail/1234567890123456789",
            query="giật giật", title="Khoe siêu xe", duration_seconds=21., slot_count=19,
        )
        state: AgentState = {
            "slots": slots, "blueprint": blueprint, "bpm": 140., "directed_effects": True,
            "main_drop_timestamp": 12., "strong_beat_timestamps": [14., 17., 20., 22., 25., 28.],
        }
        with (
            patch.object(edit_planner, "load_benchmark_library",
                         return_value=capcut_learner.BenchmarkLibrary(templates=[benchmark])),
            patch.object(edit_planner, "load_edit_observations", return_value={}),
        ):
            result = edit_planner.select_edit(state)
        selection = result["edit_selection"]
        self.assertEqual(selection.profile, "beat_accents")
        self.assertEqual(set(selection.scores), {"director", "beat_accents", "clean_holds"})
        self.assertEqual(selection.reference_ids, [benchmark.template_id])
        timeline = build_timeline(slots, blueprint, "audio.wav", {**state, **result})
        self.assertEqual(len(timeline.slots), 19)
        self.assertEqual([slot.start_frame for slot in timeline.slots], [round((t - 10.) * 30) for t in boundaries[:-1]])
        self.assertEqual(timeline.slots[1].motion, "beat_pump")
        self.assertEqual(timeline.slots[1].accent, "main_drop")
        self.assertEqual(Timeline.model_validate_json(timeline.model_dump_json()).edit_selection, selection)

    def test_standard_ballad_overrides_upbeat_motion_and_saved_accent_profile(self):
        from src.tools.edit_planner import select_edit

        slots = [BeatSlot(index=i + 1, start_time=i * 4., end_time=(i + 1) * 4., duration=4.)
                 for i in range(4)]
        blueprint = TemplateBlueprint(theme="50 năm về sau", archetype="lyric_vibe", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Ảnh", visual_prompt="Portrait", text_hook_vi="",
                           capcut_transition="flash", capcut_effect="bass_bounce") for slot in slots
        ])
        state: AgentState = {
            "slots": slots, "blueprint": blueprint, "bpm": 142., "copy_archetype": "upbeat",
            "directed_effects": True, "main_drop_timestamp": 4., "beat_grid_timestamps": list(range(1, 16)),
            "edit_selection": EditSelection(profile="beat_accents", scores={}),
        }
        self.assertEqual(select_edit(state), {})
        for directed in (True, False):
            timeline = build_timeline(slots, blueprint, "audio.wav", {**state, "directed_effects": directed})
            self.assertIsNone(timeline.edit_selection)
            self.assertFalse(any(slot.beat_motion_frames for slot in timeline.slots))
            self.assertTrue(all(slot.motion in {"none", "soft_breathe"} for slot in timeline.slots))
            self.assertTrue(all(slot.transition in {"hard_cut", "dissolve"} for slot in timeline.slots))
            self.assertEqual(timeline.main_drop_frame, 120)

    def test_new_standard_remix_has_varied_direction_and_editable_drop_overlay(self):
        from src.tools.edit_planner import select_edit

        boundaries = [0., 2., 4., 4.5, 5., 5.5, 7., 10., 12.]
        slots = [BeatSlot(index=i, start_time=start, end_time=end, duration=end - start)
                 for i, (start, end) in enumerate(zip(boundaries, boundaries[1:]), 1)]
        blueprint = TemplateBlueprint(theme="Lookbook thời trang", archetype="hook_only", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Outfit", visual_prompt="Streetwear portrait",
                           capcut_transition="zoom_match", capcut_effect="beat_pump",
                           text_hook_vi="Bộ này lên hình xịn ghê" if slot.index == 1 else "")
            for slot in slots
        ])
        state: AgentState = {"slots": slots, "blueprint": blueprint, "directed_effects": True,
                             "edit_plan_version": STANDARD_EDIT_VERSION, "bpm": 144., "copy_archetype": "upbeat",
                             "main_drop_timestamp": 4., "beat_drop_timestamps": [5., 7.],
                             "strong_beat_timestamps": [4.5, 5.5], "beat_grid_timestamps": [n / 2 for n in range(24)]}
        plan = build_timeline(slots, blueprint, "audio.wav", {**state, **select_edit(state)})
        self.assertEqual([slot.start_frame for slot in plan.slots], [round(t * FPS) for t in boundaries[:-1]])
        self.assertEqual(plan.slots[-1].end_frame, 12 * FPS)
        self.assertEqual((plan.slots[0].motion, plan.slots[0].transition), ("none", "hard_cut"))
        self.assertEqual((plan.slots[-1].motion, plan.slots[-1].transition), ("none", "hard_cut"))
        self.assertEqual([(slot.start_frame, slot.transition) for slot in plan.slots if slot.transition in REVEAL_GRAPHICS],
                         [(4 * FPS, "shutter_reveal")])
        self.assertTrue(all(not slot.beat_motion_frames and slot.motion not in ZOOM_MOTIONS for slot in plan.slots))
        self.assertGreaterEqual(len({slot.transition for slot in plan.slots}), 3)
        self.assertGreaterEqual(len({slot.motion for slot in plan.slots} - {"none"}), 3)
        self.assertTrue(any(
            len({(pose.x, pose.y, pose.angle) for _, pose in slot_motion_keyframes(slot, FPS)}) > 1
            for slot in plan.slots[1:-1]
        ))
        travel = build_timeline(slots, blueprint, "audio.wav", {**state, "custom_idea": "Photo dump đi du lịch"})
        self.assertEqual(travel.slots[2].transition, "film_leak")
        ballad = build_timeline(slots, blueprint, "audio.wav", {**state, "custom_idea": "Nhạc ballad lãng mạn"})
        self.assertFalse(any(slot.transition in REVEAL_GRAPHICS or slot.beat_motion_frames for slot in ballad.slots))
        self.assertTrue(all(slot.motion not in ZOOM_MOTIONS for slot in ballad.slots))
        if find_spec("pycapcut") is not None:
            from src.tools.capcut_draft import export_draft

            with TemporaryDirectory() as scratch:
                folder = Path(scratch).resolve()
                audio = folder / plan.audio
                sf.write(audio, np.zeros(8000 * 12), 8000)
                image_path = folder / "portrait.jpg"
                with Image.new("RGB", (90, 160), "#83514b") as image:
                    image.save(image_path)
                draft = export_draft(plan, folder / "drafts", "fashion", audio,
                                     {slot.index: image_path for slot in plan.slots})
                content = json.loads((draft / "draft_content.json").read_text(encoding="utf-8-sig"))
                self.assertEqual(sorted(track["type"] for track in content["tracks"]),
                                 ["audio", "text", "video", "video"])
                self.assertTrue((draft / "media" / "shutter_reveal.png").is_file())
                self.assertFalse(content["materials"].get("effects"))
                self.assertFalse(content["materials"].get("transitions"))

    def test_fast_lyric_edit_uses_beat_keyframes_without_adding_photo_slots(self):
        slots = [BeatSlot(index=i + 1, start_time=i * 6., end_time=(i + 1) * 6., duration=6.)
                 for i in range(4)]
        blueprint = TemplateBlueprint(theme="Remix vũ đạo", archetype="lyric_vibe", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Ảnh", visual_prompt="Portrait", text_hook_vi="",
                           capcut_transition="hard_cut", capcut_effect="none")
            for slot in slots
        ])
        beats = [beat / 2 for beat in range(48)]
        state: AgentState = {
            "bpm": 140., "directed_effects": True, "main_drop_timestamp": 6., "beat_grid_timestamps": beats,
        }
        plan = build_timeline(slots, blueprint, "audio.wav", state)
        self.assertEqual([(slot.start_frame, slot.end_frame) for slot in plan.slots],
                         [(i * 180, (i + 1) * 180) for i in range(4)])
        hits = [slot.start_frame + hit for slot in plan.slots for hit in slot.beat_motion_frames]
        self.assertGreaterEqual(len(hits), 12)
        self.assertTrue(set(hits) <= {round(beat * 30) for beat in beats})
        self.assertGreaterEqual(hits[0], 54)
        self.assertLess(hits[-1], 700)
        for slot in plan.slots:
            samples = dict(slot_motion_keyframes(slot, 30))
            for hit in slot.beat_motion_frames:
                self.assertGreater(slot_pose(slot, hit, 30).scale, 1.14)
                self.assertEqual(samples[hit - 1].scale, 1.)
                self.assertEqual(samples[hit + 8].scale, 1.)
        quiet = build_timeline(slots, blueprint, "audio.wav", {**state, "bpm": 85.})
        self.assertFalse(any(slot.beat_motion_frames for slot in quiet.slots))

    def test_one_clip_lyrics_keep_existing_excerpt_and_have_a_separate_intro_effect(self):
        from src.graph.workflow import _analyze_for_template, _needs_image_review

        slots = [BeatSlot(index=1, start_time=10., end_time=12., duration=2.),
                 BeatSlot(index=2, start_time=12., end_time=22., duration=10.)]
        state: AgentState = {
            "theme": "Mưa đêm", "review_image_count": True, "lyric_background_source": Path("background.mp4"),
            "lyric_cues": [LyricCue(start_ms=10500, end_ms=11500, text="Mưa rơi thật chậm")],
        }
        with patch("src.graph.workflow.beat_analyzer_node", return_value={"slots": slots}):
            state.update(_analyze_for_template(state))
        self.assertFalse(_needs_image_review(state))
        state.update(director_agent.director_agent_node(state))
        plan = build_timeline(state["slots"], state["blueprint"], "audio.wav", state)
        self.assertEqual((plan.source_start_seconds, plan.source_end_seconds), (10., 22.))
        self.assertEqual(plan.background_video, "lyric_background.mp4")
        self.assertEqual([(s.start_frame, s.end_frame, s.transition) for s in plan.slots], [(0, 360, "dip_to_black")])
        self.assertEqual([(cue.start_frame, cue.end_frame) for cue in plan.lyrics], [(15, 45)])
        self.assertFalse(plan.slots[0].beat_motion_frames)
        with TemporaryDirectory() as scratch:
            xml = Path(scratch) / "timeline.fcpxml"
            write_fcpxml(xml, plan)
            paths = {node.attrib["src"] for node in ElementTree.parse(xml).findall(".//media-rep")}
            self.assertEqual(paths, {"./audio.wav", "./lyric_background.mp4"})

    def test_expanded_catalog_has_distinct_curves_and_drives_future_theme_defaults(self):
        self.assertEqual(set(TRANSITION_FRAMES), set(TRANSITIONS))
        transition_signatures = {
            tuple(transition_pose(code, frame, TRANSITION_FRAMES[code]) for frame in range(TRANSITION_FRAMES[code]))
            for code in TRANSITIONS
        }
        self.assertEqual(len(transition_signatures), len(TRANSITIONS))
        motion_signatures = {tuple(motion_pose(code, frame / 30, 1.) for frame in range(30)) for code in MOTIONS}
        self.assertEqual(len(motion_signatures), len(MOTIONS))
        self.assertEqual(len({beat_accent_pose(i, 0) for i in range(6)}), 6)
        self.assertTrue(all(beat_accent_pose(i, 8) == Pose() for i in range(6)))

        slots = [BeatSlot(index=i + 1, start_time=float(i), end_time=i + 1., duration=1.) for i in range(11)]
        blueprint = TemplateBlueprint(theme="Một ngày đi chơi", archetype="pure_beat_sync", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Ảnh", visual_prompt="Portrait", text_hook_vi="",
                           capcut_transition="auto", capcut_effect="auto")
            for slot in slots
        ])
        plan = build_timeline(slots, blueprint, "audio.wav", {
            "directed_effects": True, "custom_idea": "Lookbook thời trang", "bpm": 145.,
            "main_drop_timestamp": 5., "strong_beat_timestamps": [6., 7., 8., 9.],
        })
        self.assertTrue({"slide_left", "lift_away", "sweep_northeast", "roll_right"}
                        <= {slot.transition for slot in plan.slots})
        self.assertTrue({"detail_scan_right", "glide_up", "kick_left", "step_zoom"}
                        <= {slot.motion for slot in plan.slots})
        self.assertEqual([slot.start_frame for slot in plan.slots], list(range(0, 330, 30)))

    def test_portable_effects_export_and_draft_display_title(self):
        edits = (("hard_cut", "none"), ("soft_zoom_blend", "arc_left"),
                 ("diagonal_right", "impact_recoil"), ("amber_wash", "detail_push"),
                 ("spin_out", "arc_right"), ("sweep_down", "glide_down"),
                 ("diagonal_left", "soft_breathe"), ("hard_cut", "none"))
        slots = [BeatSlot(index=i + 1, start_time=i * 0.5, end_time=(i + 1) * 0.5, duration=0.5)
                 for i in range(len(edits))]
        blueprint = TemplateBlueprint(theme="Khoe xe lúc lên đèn", archetype="pure_beat_sync", scenes=[
            SceneBlueprint(slot_index=slot.index, description="Chi tiết xe", visual_prompt="Car", text_hook_vi="",
                           capcut_transition=transition, capcut_effect=motion)
            for slot, (transition, motion) in zip(slots, edits, strict=True)
        ])
        plan = build_timeline(slots, blueprint, "audio.wav", {
            "directed_effects": True, "main_drop_timestamp": 1.0, "beat_drop_timestamps": [1.5],
            "strong_beat_timestamps": [2.0, 2.5, 3.0],
        })
        self.assertEqual([(slot.transition, slot.motion) for slot in plan.slots], list(edits))
        self.assertEqual(Timeline.model_validate_json(plan.model_dump_json()), plan)
        with TemporaryDirectory() as scratch:
            folder = Path(scratch)
            audio = folder / plan.audio
            sf.write(audio, np.zeros(8000 * 4), 8000)
            (folder / "clean_bg").mkdir()
            images = {}
            for slot in plan.slots:
                image_path = folder / slot.clean_background
                with Image.new("RGB", (90, 160), (20 * slot.index, 110, 60)) as image:
                    image.save(image_path)
                    image.save(folder / slot.image)
                images[slot.index] = image_path
            preview = folder / "preview.mp4"
            render_preview(preview, plan, folder)
            self.assertGreater(preview.stat().st_size, 0)
            xml = folder / "timeline.fcpxml"
            write_fcpxml(xml, plan)
            tree = ElementTree.parse(xml)
            self.assertEqual(len(tree.findall(".//param[@name='position']")), 4)
            self.assertIn("amber wash", [marker.get("value") for marker in tree.findall(".//marker")])
            if find_spec("pycapcut") is not None:
                from src.tools.capcut_draft import export_draft

                draft = export_draft(plan, folder / "drafts", "CapCut-test-Free", audio, images, bundle_hash="a" * 64)
                metadata = json.loads((draft / "draft_meta_info.json").read_text(encoding="utf-8-sig"))
                self.assertEqual(metadata["draft_name"], blueprint.theme)
                self.assertTrue((draft / "media" / "amber_wash.png").is_file())
                content = (draft / "draft_content.json").read_text(encoding="utf-8-sig")
                for key in ("KFTypePositionX", "KFTypePositionY", "KFTypeRotation"):
                    self.assertIn(key, content)
                materials = json.loads(content)["materials"]
                self.assertFalse(materials.get("effects"))
                self.assertFalse(materials.get("transitions"))

    def test_full_recording_survives_analysis_and_asset_preparation(self):
        rate = 16000
        rng = np.random.default_rng(741)
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            wav, mp3 = directory / "source.wav", directory / "source.mp3"
            samples = rng.normal(0, 0.01, rate * 240).astype("float32")
            samples[rate * 156:rate * 180] *= 12
            sf.write(wav, samples, rate)
            subprocess.run([get_ffmpeg_exe(), "-loglevel", "error", "-i", str(wav), str(mp3)], check=True)
            result = beat_analyzer_node({"audio_path": mp3, "lyric_cues": [
                LyricCue(start_ms=21000, end_ms=23000, text="Câu giữa"),
                LyricCue(start_ms=238000, end_ms=240000, text="Câu cuối"),
            ]})
            slots = result["slots"]
            self.assertEqual(slots[0].start_time, 0)
            self.assertEqual(slots[-1].end_time, sf.info(mp3).duration)
            self.assertEqual(slots[-1].end_time, 240)
            self.assertTrue(all(slot.duration >= 0.45 for slot in slots))
            self.assertTrue(1.8 <= slots[0].duration <= 2.5)
            self.assertTrue(1.2 <= slots[-1].duration <= 1.8)
            prepared = asset_builder._prepare_audio(mp3, directory, slots[0].start_time, slots[-1].end_time)
            self.assertEqual(prepared.read_bytes(), mp3.read_bytes())
            scaled = directory / "scaled.wav"
            original_samples, original_rate = sf.read(prepared)
            sf.write(scaled, original_samples * 0.6, original_rate)
            fingerprint = fingerprint_excerpt(prepared)
            self.assertTrue(excerpts_match(fingerprint, fingerprint_excerpt(scaled)))
            shifted = directory / "shifted.wav"
            samples_to_shift = round(original_rate * 0.14)
            sf.write(shifted, np.pad(original_samples[:-samples_to_shift], (samples_to_shift, 0)), original_rate)
            self.assertTrue(excerpts_match(fingerprint, fingerprint_excerpt(shifted)))
            unrelated = directory / "unrelated.wav"
            sf.write(unrelated, rng.normal(0, 0.06, rate * 24), rate)
            self.assertFalse(excerpts_match(fingerprint, fingerprint_excerpt(unrelated)))

    def test_freshness_can_outweigh_cumulative_views(self):
        now = datetime(2026, 12, 13, tzinfo=UTC)
        track = TrendTrack(video_id="aaaaaaaaaaa", title="Nhạc CapCut remix", duration=180.0, view_count=4000,
                           upload_date="20261210")
        older = track.model_copy(update={"upload_date": "20250110", "view_count": 20000})
        self.assertGreater(_trend_score(track, topic="nhạc capcut remix", now=now),
                           _trend_score(older, topic="nhạc capcut remix", now=now))

    def test_upbeat_search_and_score_yield_to_explicit_lyric_style(self):
        now = datetime(2026, 12, 13, tzinfo=UTC)
        ballad = TrendTrack(video_id="aaaaaaaaaaa", title="Mẫu ảnh CapCut ballad tâm trạng", duration=30.0,
                            view_count=4000, upload_date="20261210")
        remix = ballad.model_copy(update={"title": "Mẫu ảnh CapCut speed up"})
        self.assertGreater(_trend_score(remix, topic="CapCut", now=now),
                           _trend_score(ballad, topic="CapCut", now=now))
        self.assertGreater(_trend_score(ballad, topic="CapCut", now=now, archetype="lyric_vibe"),
                           _trend_score(remix, topic="CapCut", now=now, archetype="lyric_vibe"))
        for style, first_topic in (("", trend_hunter.UPBEAT_TOPICS[0]), ("lyric_vibe", trend_hunter.LYRIC_TOPICS[0])):
            with (
                patch.object(trend_hunter, "_audio_history", return_value={}),
                patch.object(trend_hunter, "_search_tracks", side_effect=RuntimeError("mock request")) as search,
                self.assertRaisesRegex(RuntimeError, "mock request"),
            ):
                trend_hunter._find_youtube_trend(set(), "ffmpeg", [], style)
            self.assertEqual(search.call_args.args[0], first_topic)

    def test_daily_reuses_failed_checkpoint_and_skips_after_success(self):
        import main

        directories: list[Path] = []

        def run(state):
            directory = state["run_dir"]
            directories.append(directory)
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "state.json").write_text("{}", encoding="utf-8")
            return 1 if len(directories) == 1 else 0

        with TemporaryDirectory() as temp:
            root = Path(temp)
            with (
                patch.object(main, "LAST_RUN_PATH", root / "data" / "last_run.json"),
                patch.object(main, "RUNS_PATH", root / "output" / ".runs"),
                patch.object(main, "_check_9router", return_value=True) as health,
                patch.object(main, "_refresh_benchmarks", return_value=0) as learn,
                patch.object(main, "_run_once", side_effect=run),
                patch.object(main.time, "sleep"),
                patch.dict("os.environ", {"CAPCUT_TIMEZONE": "Asia/Bangkok"}),
            ):
                self.assertEqual(main._run_daily(), 1)
                self.assertEqual(main._run_daily(), 0)
                self.assertEqual(main._run_daily(), 0)
                health.assert_called_once()
                self.assertEqual(learn.call_count, 2)
        self.assertEqual(len(directories), 2)
        self.assertEqual(directories[0], directories[1])

    def test_resume_only_missing_slots_then_retry_existing_zip(self):
        source = Path(__file__).resolve().parents[1] / "input" / "sample.mp3"
        state: AgentState = {"audio_path": source, "theme": "Mưa đêm", "open_capcut_after_delivery": True}
        state.update(beat_analyzer_node(state))
        self.assertEqual(state["slots"][0].start_time, 0)
        self.assertAlmostEqual(state["slots"][-1].end_time, sf.info(source).duration)
        # Keep the real 1080p encode short while exercising multiple transitions.
        slots = state["slots"][:3]
        state["slots"] = slots
        state.pop("main_drop_timestamp", None)
        blueprint = TemplateBlueprint(theme=state["theme"], archetype="hook_only",
                                      seo_titles=SEO_TITLES, seo_hashtags=SEO_TAGS, scenes=[
            SceneBlueprint(
                slot_index=slot.index, description="Căn phòng về đêm", visual_prompt="A candid photo",
                text_hook_vi="Trốn mưa mà gặp deadline" if i == 0 else "",
                capcut_transition="Hard Cut" if i == 0 else "Dissolve", capcut_effect="Film Grain",
            )
            for i, slot in enumerate(slots)
        ])
        calls: list[int] = []
        fail_generation = True

        def fetch(scene, *args, validate, **kwargs):
            calls.append(scene.slot_index)
            if scene.slot_index == 2 and fail_generation:
                raise RuntimeError("image provider interrupted")
            rng = np.random.default_rng(scene.slot_index)
            tile = rng.integers(15, 225, (32, 20, 3), dtype=np.uint8)
            small = Image.fromarray(tile)
            result = small.resize((1080, 1920), Image.Resampling.BICUBIC)
            with result.copy() as candidate:
                validate(candidate)
            return result

        uploaded: list[Path] = []

        def upload(archive_path, caption):
            uploaded.append(archive_path)
            self.assertTrue(all(title in caption for title in SEO_TITLES))
            self.assertIn(" ".join(SEO_TAGS), caption)
            with ZipFile(archive_path) as archive:
                self.assertIsNone(archive.testzip())
                self.assertIn("preview_video.mp4", archive.namelist())
                manifest = json.loads(archive.read("timeline.json"))
                self.assertEqual(manifest["fps"], 30)
                self.assertEqual(manifest["seo_titles"], SEO_TITLES)
                self.assertEqual(manifest["seo_hashtags"], SEO_TAGS)
                self.assertEqual(manifest["slots"][1]["transition"], "dissolve")
                self.assertTrue(all(slot["image"] in archive.namelist() for slot in manifest["slots"]))
                xml = ElementTree.fromstring(archive.read("timeline.fcpxml"))
                media_refs = [media.attrib["src"].removeprefix("./") for media in xml.findall(".//media-rep")]
                self.assertEqual(set(media_refs), {manifest["audio"], *(slot["image"] for slot in manifest["slots"])})
                self.assertTrue(all(name in archive.namelist() for name in media_refs))
                guide = archive.read("timeline_guide.md").decode("utf-8")
                self.assertLess(guide.index(SEO_TITLES[0]), guide.index("## Thông tin dựng"))
                self.assertIn(" ".join(SEO_TAGS), guide)
            if len(uploaded) == 1:
                raise RuntimeError("Telegram connection interrupted")
            return 314

        with TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            with (
                patch("src.graph.workflow.beat_analyzer_node", return_value={}),
                patch("src.graph.workflow.director_agent_node", return_value={"blueprint": blueprint}),
                patch("src.graph.workflow.critic_node", return_value={"blueprint": blueprint}),
                patch.object(asset_builder, "_create_image_client", return_value=None),
                patch.object(asset_builder, "_fetch_background", side_effect=fetch),
                patch.object(asset_builder, "IMAGE_PAUSE_SECONDS", 0),
                patch.object(packager, "_send_document", side_effect=upload),
                patch.object(packager, "TELEGRAM_COMPACT_THRESHOLD", 1),
                patch.dict("os.environ", {"KEEP_LATEST_BUNDLES": "3"}),
            ):
                with self.assertRaisesRegex(RuntimeError, "image provider interrupted"):
                    run_workflow({**state, "output_dir": directory})
                run_dir, = (directory / ".runs").glob("run-*")
                fail_generation = False
                with self.assertRaisesRegex(RuntimeError, "Telegram connection interrupted"):
                    run_workflow({"run_dir": run_dir})
                self.assertEqual(calls.count(1), 1)
                self.assertEqual(calls.count(2), 2)
                self.assertEqual(len(calls), len(slots) + 1)
                pending = read_delivery(run_dir)
                self.assertIsNone(pending["message_id"])
                result = run_workflow({"run_dir": run_dir})
                self.assertEqual(uploaded[0], uploaded[1])
                self.assertEqual(result["telegram_message_id"], 314)
                self.assertTrue(result["archive_path"].is_file())
                handoff = result["capcut_import_zip"]
                self.assertEqual(handoff, run_dir / uploaded[0].name)
                self.assertFalse(uploaded[0].exists())
                with ZipFile(handoff) as telegram_attachment:
                    self.assertIn("01_slot.jpg", telegram_attachment.namelist())
                with ZipFile(result["archive_path"]) as full:
                    self.assertIn("01_slot.png", full.namelist())
                self.assertEqual(run_workflow({"run_dir": run_dir})["telegram_message_id"], 314)
                self.assertEqual(len(uploaded), 2)
                import main

                with patch("src.tools.capcut_draft.open_delivered_bundle", return_value=directory / "draft") as opener:
                    self.assertEqual(main._open_delivery_draft(result), 0)
                opener.assert_called_once_with(handoff)
                self.assertFalse(handoff.exists())


if __name__ == "__main__":
    unittest.main()
