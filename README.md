# CapCut Template Asset & Blueprint Generator

Turn an MP3 and a trend theme into a ZIP you can use to assemble a vertical template in CapCut Desktop. The pipeline analyzes the audio, writes a scene plan with Vietnamese hooks, renders AI-generated 1080×1920 slot images, and delivers the bundle to your Telegram chat.

## Autonomous mode in Version 3.1

Run once with no audio file or theme.

```sh
python main.py --auto
```

The trend hunter searches YouTube for Vietnamese TikTok music trends, then ranks unused 15–45 second results by view count. If the first search has no usable result, it tries a Shorts-focused query. It extracts the selected audio to `input/trending_auto.mp3` and asks 9router to generate a Vietnamese theme and visual style from the video's title. Use audio you have permission to download and reuse.

The pipeline targets 8–15 slots, each at least 1.5 seconds long. Short tracks may fit fewer slots, and tracks shorter than 1.5 seconds use a single slot. The pipeline records a YouTube video ID in `data/processed_trends.json` after Telegram confirms delivery. Keep that local file across runs to avoid repeating tracks.

Auto mode uses the system FFmpeg when available and the bundled ImageIO FFmpeg otherwise. YouTube extraction works best with a supported Deno or Node.js runtime on `PATH`. [yt-dlp dependencies](https://github.com/yt-dlp/yt-dlp#dependencies)

### Run once per day at Windows sign-in

```sh
python main.py --daily
```

Daily mode checks `data/last_run.json` and exits if a daily run has already delivered a bundle today. Otherwise it waits 15 seconds for Wi-Fi and 9router, then checks the configured 9router API. If 9router is unavailable, it retries up to three times at 10-second intervals. Only a successful run records the date. The date uses `Asia/Bangkok` by default. Set `CAPCUT_TIMEZONE` in `.env` to use another IANA time zone.

1. Press **Win+R**, enter `shell:startup`, and press **Enter**.
2. Create a shortcut in that folder to the project’s `run_daily_startup.bat`. Keep the batch file in the project root so it can find `.venv`.

The shortcut runs at sign-in and returns when the run finishes. To minimize its window, set **Run** to **Minimized** in the shortcut properties. Read `data/startup.log` for the result. [Microsoft Startup apps guide](https://support.microsoft.com/en-us/windows/experience/startup-boot/configure-startup-applications-in-windows)

Double-click `run_auto.bat` to generate an extra template on demand. On-demand runs check 9router before hunting and leave the daily marker alone. The launchers and daily marker are local files ignored by Git.

## AI visuals in Version 2.0

Scene images use the 9router image endpoint with `OPENAI_IMAGE_MODEL` (default `cx/gpt-image-2.5`). The asset builder asks for a portrait image and retries with a square image if the model rejects the requested size. If generation fails, it retries Pollinations Flux with randomized seeds, then uses a dark gradient as the final fallback. Pillow crops each background to 1080×1920 and adds the vignette before saving a clean JPEG. The numbered PNGs add the Vietnamese overlays.

MoviePy assembles the PNGs into `preview_video.mp4` at 30 fps with a subtle zoom and the prepared audio. The video follows the beat slots at 30 fps frame precision. The timeline guide retains the exact slot times.

## Creative skills

The director loads the analog photography and Vietnamese retention guidance in [`src/skills/`](src/skills/). A critic checks every blueprint for banned wording and overlays over 12 words before rendering. It requests one targeted 9router correction for flagged fields and verifies the result. Pillow keeps the rendered text and shadow in a central-left safe area to leave room for the right-side controls and lower captions. [TikTok safe-zone guidance](https://ads.tiktok.com/resources/help/article/tiktok-auction-in-feed-ads)

## Setup

You need Python 3.11 or later, a running 9router instance with a tool-capable model, and a Telegram bot.

### Install dependencies

```sh
python -m venv .venv
```

Activate the environment with `.\.venv\Scripts\Activate.ps1` in Windows PowerShell or `source .venv/bin/activate` on macOS and Linux. Then install the dependencies.

```sh
python -m pip install -r requirements.txt
```

Pillow looks for a Vietnamese-capable font. Segoe UI on Windows and DejaVu Sans on Linux are supported.

### Configure 9router and Telegram

Create a `.env` file in the repository root and set the values for your installation.

```dotenv
OPENAI_BASE_URL=http://localhost:20128/v1
OPENAI_API_KEY=your-9router-api-key
OPENAI_MODEL_NAME=gpt-4o-mini
OPENAI_IMAGE_MODEL=cx/gpt-image-2.5
CAPCUT_TIMEZONE=Asia/Bangkok
TELEGRAM_BOT_TOKEN=your-telegram-bot-token
TELEGRAM_CHAT_ID=your-chat-id
```

1. Use your 9router API base URL, key, and routed model ID. The model needs to support tool calling for the structured scene plan. If you omit `OPENAI_MODEL_NAME`, the pipeline uses `gpt-4o-mini`. [9router integration guide](https://github.com/decolua/9router/blob/master/gitbook/content/en/integration/other-tools.md)
2. Create a bot through [BotFather](https://t.me/BotFather), then open a private chat with your bot and send `/start`. Get the chat ID from `message.chat.id` in the bot's updates. [Telegram getUpdates](https://core.telegram.org/bots/api#getupdates)

## Run the pipeline

Run the command from the repository root with an MP3 path and a theme.

```sh
python main.py input/sample.mp3 --theme "Saigon after dark"
python main.py --audio "input/my track.mp3" --theme "Cuối tuần ở Đà Lạt"
```

The command prints the local ZIP path and the Telegram message ID. The timestamped ZIP in `output/` contains numbered slot PNGs, vignetted JPEGs without text in `clean_bg/`, `preview_video.mp4`, `audio.mp3` (or `audio.wav` for a trimmed range), and `timeline_guide.md`. Telegram receives the ZIP with a summary in its caption. Import the images and audio into CapCut Desktop and follow the guide's start times, durations, transitions, and effects.

If delivery fails, the command exits with an error and reports the path of the ZIP it saved. If Telegram reports `chat not found`, send `/start` to the bot and verify that `TELEGRAM_CHAT_ID` matches that chat's ID. The hosted Telegram Bot API currently accepts document uploads up to 50 MB. [Telegram sendDocument](https://core.telegram.org/bots/api#senddocument)

## Architecture

```mermaid
flowchart LR
    Audio["MP3 and theme"] --> Beats["Beat analyzer"]
    Auto["Automatic run"] --> Hunter["Trend hunter"]
    Hunter --> Beats
    Beats --> Director["Director"]
    Director --> Critic["Blueprint critic"]
    Critic --> Assets["Asset builder"]
    Assets --> Delivery["ZIP and Telegram"]
```

| Stage | Module | Responsibility |
| --- | --- | --- |
| Trend hunter | [`src/agents/trend_hunter.py`](src/agents/trend_hunter.py) | Selects a short trending track and derives a Vietnamese theme and visual style for automatic runs. |
| Beat analyzer | [`src/tools/beat_analyzer.py`](src/tools/beat_analyzer.py) | Estimates tempo, detects strong onsets, and builds contiguous clip slots. |
| Director | [`src/agents/director_agent.py`](src/agents/director_agent.py) | Uses 9router and Pydantic to produce one scene per slot, with a Vietnamese hook and CapCut suggestions. |
| Critic | [`src/agents/critic.py`](src/agents/critic.py) | Checks creative rules and corrects flagged fields in a single pass before rendering. |
| Asset builder | [`src/tools/asset_builder.py`](src/tools/asset_builder.py) | Generates scene backgrounds through 9router, renders Vietnamese overlays, prepares audio, and exports a preview video and timeline guide. |
| Packager | [`src/tools/packager.py`](src/tools/packager.py) | Creates the ZIP and uploads it through the official Telegram Bot API. |

[`src/graph/workflow.py`](src/graph/workflow.py) compiles the LangGraph workflow. Nodes exchange typed state and validated models defined in [`src/schemas/state.py`](src/schemas/state.py).

## Check stages individually

```sh
python test_step1.py input/sample.mp3
python -X utf8 test_step2.py input/sample.mp3 --theme "Saigon after dark"
python test_step3.py input/sample.mp3
```

Step 2 calls 9router for the scene plan. Step 3 calls 9router for images and accepts a saved Step 2 blueprint via `--blueprint blueprint.json`.
