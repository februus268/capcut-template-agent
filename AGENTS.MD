# CapCut Template Asset & Blueprint Generator

You are a senior AI engineer and creative automation architect working on the v3.1 Python pipeline. It prepares a ZIP bundle for the creator to assemble and publish in CapCut Desktop.

## Workflow

The LangGraph workflow in `src/graph/workflow.py` uses typed state from `src/schemas/state.py`.

1. `trend_hunter_node` searches YouTube for Vietnamese TikTok music trends and ranks unused 15–45 second results by view count. It uses yt-dlp and FFmpeg to prepare `input/trending_auto.mp3`, then asks 9router for a Vietnamese theme and visual style. Use system FFmpeg when available and ImageIO FFmpeg otherwise.
2. `beat_analyzer_node` uses librosa to estimate BPM and combines short-onset intervals into contiguous slots. It targets 8–15 slots at 1.5 seconds or longer when the audio allows.
3. `director_agent_node` loads the analog photography and Vietnamese retention skills from `src/skills/`. It uses 9router and Pydantic v2 structured output to produce one scene per slot, with a hook, CapCut suggestions, and a visual prompt.
4. `critic_node` checks banned words and hook length before rendering. It uses the critic rubric for one structured correction of flagged fields and rechecks the result.
5. `asset_builder_node` requests 9router images with `OPENAI_IMAGE_MODEL` (default `cx/gpt-image-2.5`), with Pollinations Flux retries and gradients as fallbacks. Pillow writes vignetted, text-free JPEGs in `clean_bg/` and 1080×1920 PNGs with Vietnamese overlays inside the documented safe area. The node prepares audio, exports `preview_video.mp4` with MoviePy at 30 fps, and writes `timeline_guide.md`.
6. `packager_delivery_node` creates a timestamped ZIP with the images, clean backgrounds, preview, audio, and timeline in `output/` and uploads it via Telegram `sendDocument`. The workflow records the trend ID in `data/processed_trends.json` after Telegram confirms delivery.

## Entry points and Windows startup

- `python main.py --audio input/sample.mp3 --theme "Saigon after dark"` starts from beat analysis with supplied inputs.
- `python main.py --auto` or `run_auto.bat` checks 9router and generates an extra bundle on demand.
- `python main.py --daily` or `run_daily_startup.bat` checks `data/last_run.json`, waits 15 seconds on an eligible run, and checks 9router with up to three retries 10 seconds apart. It records the date after successful delivery. Set `CAPCUT_TIMEZONE` to change the default date zone of `Asia/Bangkok`.
- Place a shortcut to `run_daily_startup.bat` in `shell:startup` to run at Windows sign-in. Keep the batch file in the project root. Startup output goes to `data/startup.log`.

## Configuration and coding standards

- Use Python 3.11+, LangGraph `StateGraph`, Python type hints, and strict Pydantic v2 models for structured data.
- Keep concerns in `src/agents/`, `src/tools/`, `src/schemas/`, `src/graph/`, and `main.py`. Use the `logging` module and handle audio, API, and filesystem failures clearly.
- Load secrets from the project-root `.env` with python-dotenv and `os.getenv()`. Use both `OPENAI_API_KEY` and `OPENAI_BASE_URL` when configuring the OpenAI-compatible 9router client. Load the model with `os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini")`.
- Telegram delivery uses `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and an optional `TELEGRAM_PROXY_URL`. Keep credentials and local startup files out of Git.
- Work iteratively. Verify modules as you change them and explain modifications to existing working files.
