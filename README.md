# CapCut Template Multi-Agent Pipeline

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB)
![LangGraph](https://img.shields.io/badge/LangGraph-orchestration-176A54)
![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-E92063)
![Librosa](https://img.shields.io/badge/Librosa-audio%20analysis-4357AD)
![MoviePy](https://img.shields.io/badge/MoviePy-video%20rendering-8A3FAD)
![Telegram Bot API](https://img.shields.io/badge/Telegram-Bot%20API-229ED9)

Turn a trending sound, a YouTube or TikTok link, or a local MP3 into a vertical CapCut production bundle. LangGraph orchestrates audio analysis, creative direction, blueprint review, visual generation, and delivery. Each run produces a timestamped ZIP with editable assets, a ready-to-watch preview, and a beat-timed guide for assembly in CapCut Desktop.

## Key features

- **Public Vietnamese music discovery.** Playwright checks TikTok Creative Center’s public Vietnam chart for song titles. yt-dlp finds and downloads unused 15–45 second YouTube clips after a commercial-content and music-keyword screen. The creative brief draws on video metadata and available comments.
- **Beat-aligned editing.** Librosa estimates BPM and consolidates nearby onsets into contiguous clip slots. The analyzer targets 8–15 slots of at least 1.5 seconds when the audio and detected rhythm allow.
- **Skill-driven direction and self-correction.** 9router returns a Pydantic v2 blueprint with one scene per beat slot. The Director prioritizes a creator-supplied concept and uses trend context and BPM to guide scene selection and pacing. Markdown skills define analog photography, Vietnamese Gen-Z copy, safe-zone typography, and review criteria. The Critic checks pacing and banned wording, applies at most one structured revision, and validates the revised fields before rendering.
- **Vertical visuals and dynamic preview.** Pillow fits generated backgrounds to 1080×1920 and renders Vietnamese hooks in 48–56 px Be Vietnam Pro Bold near the lower center. The image pipeline tries 9router first and uses authenticated Pollinations Flux with randomized seeds as a fallback. It spaces generations by 4 seconds, allows 90 seconds per request, and retries transient failures after 5, 10, and 15 seconds. A scene that exhausts its image attempts stops the build. MoviePy stitches the scenes and audio at 30 fps and adds punch-ins and brief white flashes to motion cuts and transformation reveals.
- **Resilient delivery.** The pipeline saves the ZIP locally before calling Telegram `sendDocument` with a configurable upload timeout (300 seconds by default) and an optional HTTPS proxy. The caption includes the chosen archetype and a Vietnamese CapCut editing tip. A delivery error reports where the local ZIP was saved.

### Template archetypes

| Archetype | Creative direction |
| --- | --- |
| `ai_transformation` | Paired everyday and transformed shots of the same subject, with a text-free beat-drop reveal. |
| `ai_video_motion` | Dynamic framing and camera-motion prompts with text-free frames. |
| `pure_beat_sync` | Cohesive, text-free images cut to the music. |
| `hook_only` | A Vietnamese Gen-Z hook of up to eight words on slide one, followed by clean frames. |
| `lyric_vibe` | Short, original Vietnamese lines inspired by the lyrical mood, with at least 40% of slides text-free. |

## System architecture

```mermaid
graph TD
    Auto["Auto or daily run"] --> Hunter["trend_hunter · Creative Center trends and YouTube audio"]
    Custom["Custom URL or idea"] --> Hunter
    Manual["Local MP3 and theme"] --> Beats["beat_analyzer"]
    Hunter --> Beats
    Beats --> Director["director_agent"]
    Director --> Critic["critic"]
    Critic -. "Revises flagged blueprint fields once" .-> Director
    Critic --> Assets["asset_builder"]
    Assets --> Delivery["packager_delivery"]
    Delivery --> Output["Local ZIP and Telegram"]
```

The dashed arrow marks feedback on the Director's blueprint. The Critic applies the correction within its own LangGraph node before passing the blueprint to the asset builder.

### No-login trend discovery

Headless Chromium starts a fresh anonymous session with the Vietnamese locale and `Asia/Ho_Chi_Minh` time zone. It reads the Creative Center Vietnam music chart when song rankings are public. [TikTok Creative Center Vietnam](https://ads.tiktok.com/business/creativecenter/inspiration/popular/music/pc/vi)

The hunter combines available song titles with `nhac trend capcut tiktok viet nam remix` and searches up to 15 YouTube results per query. If the public chart redirects or returns no songs, it starts YouTube discovery with that same Vietnamese music query. It screens the full title, description, channel or uploader name, and tags for commercial terms. The title or a tag must contain a music or CapCut keyword. The hunter ranks eligible results by views within each query, skips recorded IDs, and enforces the 15–45 second range. The selected ID enters `data/processed_trends.json` after Telegram confirms delivery.

The brief uses up to 10 available comments. YouTube requests top-ranked comments through yt-dlp. Explicit TikTok links use the metadata available to yt-dlp without sign-in. [yt-dlp YouTube comment options](https://github.com/yt-dlp/yt-dlp#youtube)

### Project structure

```text
.
├── main.py                  # CLI, 9router health check, and daily startup guard
├── requirements.txt
├── src/
│   ├── agents/              # Trend hunter, Director, and Critic
│   ├── graph/workflow.py    # StateGraph routing, download lock, and delivery
│   ├── schemas/state.py     # AgentState and Pydantic models
│   ├── skills/              # Creative, typography, and review guides
│   └── tools/               # Audio analysis, rendering, ZIP, and Telegram
├── input/                   # Source MP3s and the downloaded working track
├── output/                  # Render folders and timestamped ZIP bundles
└── data/                    # Local trend history, daily state, and startup log
```

## Setup

### 1. Clone and install

Use Python 3.11 or later. Install Deno or Node.js and put it on `PATH` for YouTube extraction. Audio extraction uses system FFmpeg when available and falls back to ImageIO FFmpeg. [yt-dlp JavaScript runtime setup](https://github.com/yt-dlp/yt-dlp/wiki/EJS)

```sh
git clone https://github.com/februus268/capcut-template-agent.git
cd capcut-template-agent
python -m venv .venv
```

Activate the environment, install dependencies, and download Chromium for Playwright.

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
playwright install chromium
```

```bash
# macOS or Linux
source .venv/bin/activate
python -m pip install -r requirements.txt
playwright install chromium
```

### 2. Configure 9router and Telegram

Create `.env` in the repository root and replace the example values. Start 9router and select a routed chat model that supports tool calling for the structured outputs.

```dotenv
OPENAI_BASE_URL=http://localhost:20128/v1
OPENAI_API_KEY=your-9router-api-key
OPENAI_MODEL_NAME=gpt-4o-mini
OPENAI_IMAGE_MODEL=cx/gpt-image-2.5
# POLLINATIONS_API_KEY=your-pollinations-api-key

TELEGRAM_BOT_TOKEN=your-telegram-bot-token
TELEGRAM_CHAT_ID=your-chat-id
# TELEGRAM_PROXY_URL=http://your-proxy:8080
# TELEGRAM_UPLOAD_TIMEOUT=300

CAPCUT_TIMEZONE=Asia/Bangkok
```

Create the bot with BotFather, send `/start` in the destination chat, and read `message.chat.id` from the bot's updates. [BotFather](https://t.me/BotFather) · [Telegram getUpdates](https://core.telegram.org/bots/api#getupdates)

## Usage

| Mode | Command | Local Windows launcher |
| --- | --- | --- |
| **Automatic** | `python main.py --auto` | `run_auto.bat` lets you choose a style, runs once, and pauses. |
| **Daily** | `python main.py --daily` | `run_daily_startup.bat` runs at sign-in and writes to `data/startup.log`. |
| **Custom trend** | `python main.py --url "VIDEO_URL" --idea "YOUR_IDEA"` | `run_custom.bat` prompts for both inputs and pauses after the run. |

The launchers are local files ignored by Git. In a fresh clone, the CLI commands in the table provide the same modes.

### Choose a template style

`--archetype` selects one of the five styles in the table above. In automatic mode, the hunter still selects the sound and the Director applies your chosen style. The flag also works with a custom link, local MP3, or daily run. Leave it empty or omit it for automatic style selection.

```sh
python main.py --auto --archetype hook_only
```

In `run_auto.bat`, pick a style by number or press **Enter** for **0 · Auto**.

### Custom trend

Replace `VIDEO_ID` with the ID of a public YouTube video, or pass a public TikTok video link to `--url`. Use audio you have permission to download and reuse.

```sh
python main.py --url "https://www.youtube.com/watch?v=VIDEO_ID" --idea "biến thành Iron Man"
python main.py --url "https://www.tiktok.com/@CREATOR/video/VIDEO_ID"
python main.py --idea "chỉ chuyển ảnh theo beat không chữ"
python main.py --idea "ảnh chill đêm Sài Gòn"
```

A URL bypasses the generic trend search and can be reused for another concept. An idea alone uses automatic discovery. Leave the idea blank to let the Director choose based on the sound and its context. In the interactive launcher, leave both prompts blank for a regular auto run. The 15–45 second filter applies to discovered trends. For linked videos, short clips work best for CapCut pacing and Telegram's file size limit.

### Windows startup

1. Press **Win+R**, enter `shell:startup`, and press **Enter**.
2. If you have the local `run_daily_startup.bat`, create a shortcut to it there and keep the batch file in the project root. In a fresh clone, create a shortcut targeting the full path to `.venv\Scripts\python.exe` followed by the full path to `main.py` and `--daily`. Quote each path and set **Start in** to the project directory.
3. For the batch launcher, check `data/startup.log` after signing in. Set the shortcut to **Run minimized** if you prefer.

Daily mode waits 15 seconds, then checks 9router with up to three retries at 10-second intervals. It starts at most one pipeline attempt per calendar day in `CAPCUT_TIMEZONE` and records successful delivery separately in `data/last_run.json`. Auto and custom runs remain available throughout the day. Successfully delivered discovered tracks are recorded in `data/processed_trends.json`.

### Local MP3

Supply a theme and a local MP3 to start at beat analysis.

```sh
python main.py --audio input/sample.mp3 --theme "Saigon after dark"
```

## Output and verification

Each run creates `output/capcut_<timestamp>_<id>.zip` with numbered `*_slot.png` images, vignetted JPEGs in `clean_bg/`, `preview_video.mp4` with audio, `audio.mp3` or a trimmed `audio.wav`, and `timeline_guide.md`. Import the images and audio into CapCut Desktop and use the guide for exact slot timings, transitions, and effects. Telegram's hosted Bot API accepts documents up to 50 MB. The local archive stays available if delivery fails. [Telegram sendDocument](https://core.telegram.org/bots/api#senddocument)

Run individual stages during development.

```sh
python test_step1.py input/sample.mp3
python -X utf8 test_step2.py input/sample.mp3 --theme "Saigon after dark"
python test_step3.py input/sample.mp3
```

Step 2 calls 9router for a blueprint. Step 3 renders assets and a preview. It accepts a saved blueprint with `--blueprint blueprint.json`.
