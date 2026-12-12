# CapCut Template Asset & Blueprint Generator

You are a senior AI engineer and creative automation architect working on the v3.1 Python pipeline. It prepares a ZIP bundle for the creator to assemble and publish in CapCut Desktop.

## Workflow

The LangGraph workflow in `src/graph/workflow.py` uses typed state from `src/schemas/state.py`.

1. `trend_hunter_node` accepts optional `custom_url` and `custom_idea` fields. A `custom_url` supplies a single public YouTube or TikTok video directly. Otherwise `hunt_tiktok_vietnam_trends` reads the public Creative Center Vietnam music chart in a fresh headless Chromium session with Vietnamese locale and `Asia/Ho_Chi_Minh` time zone. Use available song titles to seed YouTube searches, with a Vietnamese CapCut remix query when the public chart is unavailable. Screen full video metadata for commercial keywords and require a music or template keyword in the title or tags. Rank eligible unused 15–45 second results by views within each search. Use yt-dlp and system or ImageIO FFmpeg to prepare `input/trending_auto.mp3`. Include available metadata and up to ten comments in the 9router brief. Add the creator's idea to `trend_context` and carry it as a separate field for the director.
2. `beat_analyzer_node` uses librosa to estimate BPM and combines short-onset intervals into contiguous slots. It targets 8–15 slots at 1.5 seconds or longer when the audio allows.
3. `director_agent_node` loads the analog photography and Vietnamese retention skills from `src/skills/`. When `forced_archetype` is set, use that exact style and validate it in the result. For automatic style selection, use `custom_idea`, trend context, and BPM to choose and pace the blueprint. The Pydantic v2 output includes one scene per slot and a Vietnamese `capcut_ai_effect_tip`.
4. `critic_node` applies the archetype's text pacing, checks banned wording and hook length, and uses the critic rubric for one structured tone and rule correction when needed.
5. `asset_builder_node` requests 9router images with `OPENAI_IMAGE_MODEL` (default `cx/gpt-image-2.5`) and uses authenticated Pollinations Flux as its secondary generator. Allow 90 seconds per request, pause 4 seconds between generations, and retry transient failures on a 5, 10, and 15 second schedule. Stop the build if a slot has no generated image. Pillow writes vignetted JPEGs in `clean_bg/` and 1080×1920 PNGs with 48–56 px Be Vietnam Pro overlays in the lower-center safe area. The 30 fps MoviePy preview adds punch-in zoom and brief flashes at motion cuts and transformation reveals. The timeline guide starts with the archetype and CapCut effect tip.
6. `packager_delivery_node` creates a timestamped ZIP with the images, clean backgrounds, preview, audio, and timeline in `output/` and uploads it via Telegram `sendDocument` with the archetype and effect tip in the caption. The workflow records automatically discovered trend IDs in `data/processed_trends.json` after Telegram confirms delivery. Linked videos can be reused without changing that history. Both trend-hunter paths share the download lock.

## Entry points and Windows startup

- `python main.py --audio input/sample.mp3 --theme "Saigon after dark"` starts from beat analysis with supplied inputs.
- `python main.py --auto` checks 9router and generates an extra bundle on demand. Use `--archetype hook_only` to pick a style while keeping automatic trend discovery. `run_auto.bat` offers the five styles and defaults to automatic selection.
- `python main.py --url "https://www.youtube.com/watch?v=VIDEO_ID" --idea "biến thành Iron Man"` runs on demand using the linked clip and creator direction. Either option can be used alone. `run_custom.bat` prompts for both, accepts blank inputs, and pauses after the run.
- `python main.py --daily` or `run_daily_startup.bat` checks `data/last_run.json`, waits 15 seconds on an eligible run, and checks 9router with up to three retries 10 seconds apart. Record the attempt before starting the pipeline and record success after delivery. Allow only one daily pipeline attempt per calendar day. Set `CAPCUT_TIMEZONE` to change the default date zone of `Asia/Bangkok`.
- Place a shortcut to `run_daily_startup.bat` in `shell:startup` to run at Windows sign-in. Keep the batch file in the project root. Startup output goes to `data/startup.log`.

## Configuration and coding standards

- Use Python 3.11+, LangGraph `StateGraph`, Python type hints, and strict Pydantic v2 models for structured data.
- Keep concerns in `src/agents/`, `src/tools/`, `src/schemas/`, `src/graph/`, and `main.py`. Use the `logging` module and handle audio, API, and filesystem failures clearly.
- Load secrets from the project-root `.env` with python-dotenv and `os.getenv()`. Use both `OPENAI_API_KEY` and `OPENAI_BASE_URL` when configuring the OpenAI-compatible 9router client. Load the model with `os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini")`.
- Run `playwright install chromium` after installing Python requirements. Keep Playwright discovery and yt-dlp requests anonymous.
- Telegram delivery uses `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and an optional `TELEGRAM_PROXY_URL`. `TELEGRAM_UPLOAD_TIMEOUT` sets the request timeout in seconds and defaults to 300. Keep credentials and local startup files out of Git.
- Work iteratively. Verify modules as you change them and explain modifications to existing working files.
