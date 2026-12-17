# Februus — CapCut Template Multi-Agent Pipeline

![Februus Creator Workspace — CapCut Template Multi-Agent Pipeline](docs/github/social-preview.png)

[![Stars](https://img.shields.io/github/stars/februus268/capcut-template-agent?style=flat-square&logo=github)](https://github.com/februus268/capcut-template-agent/stargazers)
[![Forks](https://img.shields.io/github/forks/februus268/capcut-template-agent?style=flat-square&logo=github)](https://github.com/februus268/capcut-template-agent/forks)
[![Last commit](https://img.shields.io/github/last-commit/februus268/capcut-template-agent/main?style=flat-square&logo=github)](https://github.com/februus268/capcut-template-agent/commits/main/)

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![LangGraph](https://img.shields.io/badge/LangGraph-orchestration-176A54?style=flat-square&logo=langchain&logoColor=white)](https://github.com/langchain-ai/langgraph)
[![Streamlit](https://img.shields.io/badge/Streamlit-studio-C83544?style=flat-square&logo=streamlit&logoColor=white)](https://streamlit.io/)
[![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-E92063?style=flat-square&logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![Librosa](https://img.shields.io/badge/Librosa-audio%20analysis-4357AD?style=flat-square)](https://librosa.org/)
[![MoviePy](https://img.shields.io/badge/MoviePy-video%20rendering-783D93?style=flat-square)](https://github.com/Zulko/moviepy)
[![Telegram Bot API](https://img.shields.io/badge/Telegram-Bot%20API-147EAA?style=flat-square&logo=telegram&logoColor=white)](https://core.telegram.org/bots/api)

Turn a trending sound, a YouTube or TikTok link, or a local MP3 into a vertical CapCut production bundle. LangGraph orchestrates audio analysis, creative direction, blueprint review, visual generation, and delivery. Each run produces a timestamped ZIP with editable assets, a ready-to-watch preview, and a beat-timed guide for assembly in CapCut Desktop.

## 🎬 Key features

- **Music approval in Studio.** Before creative direction and rendering, listen to the exact excerpt selected for the draft. The review shows the recording title, source, excerpt range and available tempo or accent details. Confirm the music to continue, or analyze a different link. Photo templates let you confirm the slot count in the same review.
- **Public Vietnamese music discovery.** Playwright checks TikTok Creative Center’s public Vietnam chart for song titles. yt-dlp filters and downloads unused 12–240 second results, ranking candidates by recency, views per day, and relevance. Searches and ranking favor upbeat cues such as remix, speed up, and punchy beat edits. Selecting `lyric_vibe` starts with lyrical searches and removes the upbeat scoring bonus.
- **Continuous music and dynamic velocity pacing.** Automatic discovery screens titles and tags for editing tutorials, checks metadata for trend compilations and separate-song tracklists, and skips disruptive silence in the selected excerpt. Dedicated mashups remain eligible. The analyzer prefers the highest-energy 24-second stretch without sustained gaps and keeps shorter sources whole. Trimmed audio fades in and out while preserving the beat and clip timing. Librosa looks for bass accents and energy rises, with the strongest eligible onset as a fallback. Rapid post-drop cuts favor 0.45–0.85-second beat intervals.
- **Skill-driven direction and self-correction.** 9router returns a Pydantic v2 blueprint with one scene per beat slot. The Director prioritizes a creator-supplied concept and uses trend context and BPM to guide scene selection and pacing. Markdown skills define analog photography, Vietnamese Gen-Z copy, safe-zone typography, and review criteria. The Critic checks pacing and banned wording, applies at most one structured revision, and validates the revised fields before rendering.
- **Publishing suggestions and creator feedback.** The Director generates three Vietnamese CapCut search titles and five relevant hashtags. The Telegram caption and timeline guide surface the copy for publishing. The Director also draws on curated examples of successful hooks, pacing, and scene structure.
- **Public CapCut benchmarks.** Playwright samples up to 48 templates across six public keyword collections. The Director uses matching examples to guide edit density, slot count and Vietnamese title style, and treats public labels as stylistic hints. The analyzed beat grid defines the final edit boundaries.
- **Vertical visuals and varied editing.** Pillow fits generated backgrounds to 1080×1920 and renders 48–56 px lower-center overlays with luminance-adaptive contrast. The image pipeline tries 9router, Gemini, and Pollinations Flux in that order when their credentials are configured. The shared edit plan offers 34 transition choices and 34 motion choices, including directional sweeps, roll and zoom exits, color fades, portrait glides, and beat hits. The Director chooses by theme and musical accent. Fast edits can apply six in-slot accents at detected beats while preserving photo counts, audio cuts, and lyric timing. The CapCut draft uses editable transform and opacity keyframes and local layers. FCPXML carries the motion keyframes and transition markers.
- **Shared edit plan and resumable delivery.** A versioned 30 fps timeline drives the preview, CapCut draft, Vietnamese editing guide and Final Cut Pro interchange. The pipeline checkpoints the approved blueprint and completed slots, retains the full ZIP locally, and prepares a lighter upload if the full ZIP exceeds 20 MiB. A failed upload can be retried from the checkpoint without generating any assets again.

### Template modes in Februus

| Studio option | What Februus prepares |
| --- | --- |
| **Standard template → Trend-based** | An editable template shaped by the sound and creative brief. Review the suggested number of replaceable photo slots before rendering. |
| **Standard template → Lyrics** | An editable template with the selected recording’s lyrics aligned to the audio excerpt. Februus can find a song by name and use its Vietnamese timed captions. You can also provide an LRC or SRT file for the exact recording. |
| **Standard template → Lyrics · one background video** | Upload an MP4 or MOV. The draft uses one replaceable 9:16 background clip, with music, timed lyrics and the opening fade on separate tracks. |
| **AI template** | A one-photo Before/After authoring bundle with an illustrative reveal and `capcut_ai_handoff.json`. The creator sets up the native AI action in CapCut when authoring access is available. |

## 🧩 System architecture

```mermaid
graph TD
    Auto["Auto or daily run"] --> Hunter["trend_hunter · Creative Center trends and YouTube audio"]
    Custom["Custom URL or idea"] --> Hunter
    Studio["Februus · standard or AI mode"] --> Hunter
    Manual["Local MP3 and theme"] --> Beats["beat_analyzer"]
    Hunter --> Beats
    Beats -->|Standard Studio templates| Review["Review and approve photo count"]
    Review --> Director["director_agent"]
    Beats -->|CLI and AI authoring| Director
    Examples["data/winning_templates.json"] --> Director
    Learn["--learn or weekly daily refresh"] --> Benchmarks["data/capcut_benchmarks.json"]
    Benchmarks --> Director
    Director --> Critic["critic"]
    Critic -. "Revises flagged blueprint fields once" .-> Director
    Critic --> Checkpoint["Save blueprint and source audio"]
    Checkpoint --> Assets["asset_builder · timeline, image review and preview"]
    Assets --> Delivery["packager_delivery"]
    Delivery --> Output["Local ZIP and Telegram with SEO copy"]
```

The dashed arrow marks feedback on the Director's blueprint. The Critic applies the correction within its own LangGraph node before passing the blueprint to the asset builder.

### No-login trend discovery

Headless Chromium starts a fresh anonymous session with the Vietnamese locale and `Asia/Ho_Chi_Minh` time zone. It reads the Creative Center Vietnam music chart when song rankings are public. [TikTok Creative Center Vietnam](https://ads.tiktok.com/business/creativecenter/inspiration/popular/music/pc/vi)

The hunter combines available song titles with upbeat Vietnamese CapCut search terms and searches up to 15 YouTube results per query. In `lyric_vibe` mode it combines song titles with lyric and chill terms. If the initial searches yield no downloadable match, it scans up to 40 results per targeted query. It screens the full title, description, channel or uploader name, and tags for commercial terms. The title or a tag must contain a music or CapCut keyword. Each query ranks eligible candidates by upload date, views per day, and relevance. After Telegram confirms delivery, automatically discovered video IDs enter `data/processed_trends.json` and their excerpt fingerprints enter `data/processed_audio.json`.

The brief uses up to 10 available comments. YouTube requests top-ranked comments through yt-dlp. Explicit TikTok links use the metadata available to yt-dlp without sign-in. [yt-dlp YouTube comment options](https://github.com/yt-dlp/yt-dlp#youtube)

### CapCut benchmark refresh

```sh
python main.py --learn
```

The learner opens CapCut's public library in headless Chromium with the `vi-VN` locale. It samples **rapid beat cuts**, **transformations**, **photo dumps**, **beat sync**, **photo beat sync**, and **lyric videos**, then verifies each candidate's template ID. `data/capcut_benchmarks.json` keeps distinct references across refreshes and records usage, duration, clip count and audio title when published. The Director prioritizes references that fit the video's rhythm and archetype, with a cap of three references per collection in the prompt. [Rapid beat cuts](https://www.capcut.com/vi-vn/explore/giat-giat) · [Transformations](https://www.capcut.com/vi-vn/explore/trend-bien-hinh) · [Photo dump](https://www.capcut.com/vi-vn/explore/photo-dump) · [Beat Sync](https://www.capcut.com/explore/beat-sync-templates) · [Beat Sync With Photos](https://www.capcut.com/explore/beat-sync-with-photos) · [Lyric Video](https://www.capcut.com/explore/free-lyric-video-template)

`--daily` attempts the refresh at most once every seven calendar days. A failed refresh keeps the previous sample and the production job continues. Run `--learn` anytime to request a fresh sample. The Director ranks up to six references by style, duration per clip, clip count and popularity. It uses public keyword labels as style cues and writes original hooks, visuals and publishing titles.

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
│   └── tools/               # CapCut research, audio analysis, rendering, export and delivery
├── input/                   # Source MP3s and the downloaded working track
├── output/                  # Render folders and timestamped ZIP bundles
└── data/                    # Public benchmarks, winning templates, trend history, and daily state
```

## 🛠️ Setup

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

If you installed Chromium with `PLAYWRIGHT_BROWSERS_PATH=0`, add that setting to your project’s `.env` so the launchers find the browser in the virtual environment. [Playwright browser installation](https://playwright.dev/python/docs/browsers)

### 2. Configure 9router and Telegram

Copy [.env.example](.env.example) to `.env` in the repository root and replace the example values. Start 9router and select a routed chat model that supports tool calling for the structured outputs.

```dotenv
OPENAI_BASE_URL=http://localhost:20128/v1
OPENAI_API_KEY=your-9router-api-key
OPENAI_MODEL_NAME=gpt-4o-mini
OPENAI_FALLBACK_MODELS=
OPENAI_IMAGE_MODEL=cx/gpt-image-2.5
# OPENAI_VISION_MODEL=your-routed-vision-model
# POLLINATIONS_API_KEY=your-pollinations-api-key

TELEGRAM_BOT_TOKEN=your-telegram-bot-token
TELEGRAM_CHAT_ID=your-chat-id
# TELEGRAM_PROXY_URL=http://your-proxy:8080
# TELEGRAM_UPLOAD_TIMEOUT=300
KEEP_LATEST_BUNDLES=3

CAPCUT_TIMEZONE=Asia/Bangkok
```

Create the bot with BotFather, send `/start` in the destination chat, and read `message.chat.id` from the bot's updates. [BotFather](https://t.me/BotFather) · [Telegram getUpdates](https://core.telegram.org/bots/api#getupdates)

Set `OPENAI_FALLBACK_MODELS` to comma-separated chat model IDs from your 9router installation. The brief, Director and Critic try those models in order after retryable upstream errors such as HTTP 503. The Director splits longer fallback blueprints into batches of four scenes and preserves the original slot indices. Check the chat routes in 9router if the console reports that they all failed.

## ▶️ Usage

### Februus Creator Workspace

On Windows, start `run_ui.bat` to open Februus. Select **EN** in the header to follow the English labels below. Choose **Auto** for automatic discovery or **Paste a link** to use a specific recording. Add an optional creative brief and select a template mode in the left pane.

Generated Vietnamese hooks, lyrics, and SEO copy keep their original language. Open **⋮** to choose **System**, **Light**, or **Dark**. Februus follows the system appearance by default.

The center shows live LangGraph progress, CapCut SEO suggestions, and the timed storyboard. The right pane has a 9:16 monitor, FCPXML and ZIP downloads, the Telegram receipt, and the CapCut draft folder action. Use **Saved runs** and **Retry from failed step** to resume a checkpoint.

For **Standard template → Lyrics**, enter the song name in **Auto** mode or select **Paste a link** to supply the exact recording. If the recording has no readable Vietnamese timed captions, use another upload or attach a UTF-8 `.lrc` or `.srt` in link mode. The ZIP includes `lyrics.srt`, rebased to the excerpt, and imports as an editable CapCut lyrics layer.

For a **Standard template** with replaceable photos, click **Analyze and suggest** to select the audio and analyze its beats. Review the excerpt and the **Photo count** in the center pane. **Auto** proposes a count based on the theme and rhythm, with up to 19 for an energetic multi-angle showcase. Adjust the count if needed, then click **Confirm music and render**. The draft uses the approved count, and the original audio excerpt is preserved. Pending reviews remain available in saved runs.

For an **AI template**, choose **Auto by trend**, **AI image**, or **AI video from photo**, then click **Prepare AI template**. The Studio shows a copyable CapCut prompt, suggested models, and the exact After cue and duration. The bundle and imported draft carry `capcut_ai_handoff.json` with the reference photo and instructions. The draft opens in CapCut Desktop after confirmed Telegram delivery when Februus runs on Windows with CapCut installed.

The After clip in the draft is illustrative. Use a model available on your account to generate the After media. In a CapCut authoring flow that supports binding an AI effect to one replaceable photo, test with a second, visibly different photo and verify that CapCut regenerates After at the same beat. [CapCut AI Image](https://www.capcut.com/resource/text-to-image-with-capcut-generate-refine-and-export-images) · [Image to video](https://www.capcut.com/resource/turn-image-into-ai-video) · [CapCut publishing limits](https://www.capcut.com/help/why-can-not-i-publish-the-template)

To import a ZIP downloaded from Telegram, open **Import ZIP into CapCut** below the preview, select or drop the ZIP, and click **Import draft**. Close CapCut before importing so the draft can be registered under **Projects**. If it was open, close it and click **Import draft** again with the same ZIP to finish registration. The web importer and Windows launcher use the same draft pipeline and reuse an existing draft for the same ZIP.

Install dependencies with `python -m pip install -r requirements.txt`. The draft actions on Windows also use `requirements-capcut.txt` and an initialized CapCut project library. The studio binds to loopback on the local PC.

If the local launcher is missing from a fresh clone, run `python -m src.tools.studio_launcher` from the repository root.

### Command-line modes

| Mode | Command | Local Windows launcher |
| --- | --- | --- |
| **Automatic** | `python main.py --auto` | `run_auto.bat` lets you choose a style, delivers the ZIP and opens that draft in CapCut Desktop. |
| **Daily** | `python main.py --daily` | `run_daily_startup.bat` runs at sign-in and writes to `data/startup.log`. |
| **Custom trend** | `python main.py --url "VIDEO_URL" --idea "YOUR_IDEA"` | `run_custom.bat` prompts for both inputs and pauses after the run. |

The launchers are local files ignored by Git. In a fresh clone, the CLI commands in the table provide the same modes.

### Override the creative direction in the CLI

`--archetype` overrides the Director’s creative style for an automatic run, custom link, local MP3, or daily run. Available values are `ai_transformation`, `ai_video_motion`, `pure_beat_sync`, `hook_only`, and `lyric_vibe`. Omit it to let the Director choose. The CLI’s `lyric_vibe` supplies an editorial direction. Choose **Standard template → Lyrics** in Februus to find and align the recording’s timed lyrics. Choose **AI template** in Februus for the native-effect authoring handoff.

```sh
python main.py --auto --archetype hook_only
```

In `run_auto.bat`, pick a style by number or press **Enter** for **0 · Auto**.

### Custom trend

Replace `VIDEO_ID` with the ID of a public YouTube video, or pass a public TikTok video link to `--url`. Use audio you have permission to download and reuse.

```sh
python main.py --url "https://www.youtube.com/watch?v=VIDEO_ID" --idea "Turn the subject into a futuristic armored hero"
python main.py --url "https://www.tiktok.com/@CREATOR/video/VIDEO_ID"
python main.py --idea "Cut between photos on the beat with no text"
python main.py --idea "A relaxed Saigon night photo dump"
```

A URL bypasses the generic trend search and can be reused for another concept. An idea alone uses automatic discovery. In the interactive launcher, leave both prompts blank for a regular auto run. Linked videos, automatically discovered tracks, and local MP3s accept source audio from 12 to 240 seconds. The finished audio lasts 24 seconds when the source is at least that long.

### Windows startup

1. Press **Win+R**, enter `shell:startup`, and press **Enter**.
2. If you have the local `run_daily_startup.bat`, create a shortcut to it there and keep the batch file in the project root. In a fresh clone, create a shortcut targeting the full path to `.venv\Scripts\python.exe` followed by the full path to `main.py` and `--daily`. Quote each path and set **Start in** to the project directory.
3. For the batch launcher, check `data/startup.log` after signing in. Set the shortcut to **Run minimized** if you prefer.

Daily mode waits 15 seconds before a fresh run, then checks 9router with up to three retries at 10-second intervals. A second launch on the same date resumes any saved render or pending upload. After confirmed delivery, further daily launches skip the date in `CAPCUT_TIMEZONE`. Auto and custom runs remain available throughout the day.

### Local MP3

Supply a theme and a local MP3 to start at beat analysis.

```sh
python main.py --audio input/sample.mp3 --theme "Saigon after dark"
```

### Editable CapCut Desktop drafts

On the Windows machine that generates the bundle, install the Desktop dependencies once and open CapCut once to initialize its local project library.

```powershell
python -m pip install -r requirements-capcut.txt
python main.py --auto --open-capcut
```

`run_auto.bat` uses `--open-capcut` by default. After Telegram confirms delivery, the launcher imports the same full or compact ZIP from the current run. If CapCut is already running, the launcher sends a normal close request before registering the draft and opening it for review. Keep the desktop unlocked. Review the edit and publish the template in CapCut when ready.

If CapCut is waiting on a dialog or the draft cannot open, finish the dialog or close the app and run the `--resume` command printed by the launcher. The saved delivery receipt lets this retry reuse the exact ZIP without sending Telegram another copy.

For a bundle received on Telegram, download the ZIP, close CapCut Desktop, and open `Import-CapCut-ZIP.cmd`. Select the ZIP or drag it onto the launcher. The importer assembles the editable timeline, adds it to CapCut's project list, and opens CapCut where the installation can be located. Select the draft by its theme under **Projects**. A repeat import of the same ZIP reuses the existing draft. If CapCut was open during the first import, close it and select the ZIP again to finish registration.

```powershell
python -m pip install -r requirements-capcut.txt
python main.py --import-capcut "C:\path\to\downloaded_bundle.zip"
```

Add `--draft-root "C:\path\to\com.lveditor.draft"` if CapCut stores projects in a custom location. This workflow uses the images and edit plan in the ZIP, including the compact Telegram version. It needs no Telegram login or AI service on the Windows import machine. The producer can run on a server later and send the same ZIP through Telegram. Draft registration and opening the Windows editor remain local steps.

Install the optional draft exporter, then point `--draft-root` at the folder shown under **Global Settings → Drafts Location** in CapCut Desktop. The same flag can write to a workspace folder for inspection.

```powershell
python -m pip install -r requirements-capcut.txt
python main.py --auto --draft-root "C:\path\to\com.lveditor.draft"
python main.py --audio input/sample.mp3 --theme "Saigon after dark" --draft-root "C:\path\to\com.lveditor.draft"
python main.py --draft-from-zip "output\capcut_EXAMPLE.zip" --draft-root "C:\path\to\com.lveditor.draft"
```

A fresh draft uses numbered placeholder clips. Converting an existing ZIP uses its clean scene images. Standard drafts use separate media, music, plain text, local transition overlays, and editable transform and opacity keyframes. The Director matches effects to the subject and beat. Product showcases can use detail pushes and arcs, sports edits can use diagonal sweeps and recoil, and portraits or lyric edits can use gentle motion and dissolves. Standard drafts use local media and keyframes for these effects. Text uses the default system font or the bundled open-license Quicksand font for hooks. New drafts imported into Projects use the template title. The draft mode creates a local project folder with its media and timeline, and skips MP4 rendering and Telegram delivery.

If the target folder has a CapCut project index, the exporter registers the draft when CapCut is closed. When CapCut is open, the exporter prints the saved folder. Close CapCut and register that draft with `python main.py --register-draft "PATH_TO_GENERATED_DRAFT"`. Registration saves a backup of the local project index.

The exporter uses the community-maintained pyCapCut draft format. Check the generated project in your installed CapCut version. Keep its `media/` folder where the exporter placed it because the draft contains local media paths. CapCut documents marking clips as replaceable for public templates on Web or Mobile. Creator eligibility and AI-effect restrictions apply to publication. [pyCapCut compatibility](https://pypi.org/project/pycapcut/) · [CapCut replaceable clips](https://www.capcut.com/help/how-to-set-replaceable-material-clips) · [CapCut publishing eligibility](https://www.capcut.com/help/fail-to-post-or-export-templates)

## 📦 Output and verification

The full ZIP contains numbered `*_slot.png` images, vignetted JPEGs in `clean_bg/`, `preview_video.mp4`, `audio.mp3` or a trimmed `audio.wav`, the Vietnamese `timeline_guide.md`, `timeline.json`, and `timeline.fcpxml`. The lightweight Telegram ZIP replaces the rendered PNGs with high-quality JPEGs and updates the guide and both timeline files to match. [Telegram sendDocument](https://core.telegram.org/bots/api#senddocument)

For Final Cut Pro, extract the bundle and import `timeline.fcpxml` from the extracted folder. It contains the same frame-aligned stills, music and motion keyframes. The slot images carry the visible hook, and clip markers identify transitions to rebuild in Final Cut Pro. CapCut Desktop uses the ZIP importer above to assemble its editable tracks. [Apple FCPXML media references](https://developer.apple.com/documentation/professional-video-applications/media-rep)

Image review checks for nearly identical or low-detail frames and a busy caption zone. Set `OPENAI_VISION_MODEL` to a routed model that accepts images for extra review of unintended lettering, crops, and Before/After identity. Transformation uses reference edits with 9router and Gemini when available, with prompt-based generation as a fallback.

To use a Gemini connection from 9router, set `OPENAI_GEMINI_IMAGE_MODEL` to an alias from the router's `/v1/models/image` catalog. With this setting, the image order is GPT through 9router, Gemini through 9router, then Pollinations Flux. Routed Gemini receives the slot prompt. For direct Gemini, leave the routed alias unset and configure `GEMINI_API_KEY` and optionally `GEMINI_IMAGE_MODEL` (default `gemini-3.1-flash-image`). Direct Gemini can also receive the generated Before image for Transformation After frames. A saved run uses the current provider settings when resumed. [9router image generation](https://github.com/decolua/9router/blob/master/skills/9router-image/SKILL.md) · [Gemini image generation](https://ai.google.dev/gemini-api/docs/image-generation)

### Publishing copy and winning templates

Choose one of the three Vietnamese title suggestions and copy the five suggested hashtags from the top of `timeline_guide.md` or from the Telegram document caption. The Director generates suggestions from the template and available trend context. Treat them as keywords to try when publishing.

Replace the two starter entries in `data/winning_templates.json` with your own examples, or append a new entry when a template performs well. Keep each entry's `theme`, `archetype`, `hook`, `slot_count`, and `notes`. Use an empty hook for templates without overlay text. In `notes`, record what worked, such as the opening shot, the reveal beat, or how people used the template.

The Director reads the JSON on each new blueprint request and uses up to five valid recent entries as few-shot examples. It prioritizes matches when you choose an archetype. An empty array disables examples.

### Recovery and local storage

Use the saved run directory printed in the console to resume. For a standalone ZIP, send the file directly.

```sh
python main.py --resume "output/.runs/run-EXAMPLE"
python main.py --resend-zip "output/capcut_EXAMPLE.zip"
```

If the connection timed out after uploading, check Telegram before retrying. The local receipt prevents repeating confirmed deliveries when resuming a saved run.

After Telegram confirms delivery, the pipeline removes the generated render folder and the run's downloaded working audio. By default it keeps the three newest CapCut ZIPs in the output directory. Set `KEEP_LATEST_BUNDLES=0` to remove all local generated CapCut ZIPs after a successful delivery. The pipeline logs how much space it reclaimed. User-provided MP3s and unrelated archives are kept.

### Development checks

Run individual stages during development.

```sh
python test_step1.py input/sample.mp3
python -X utf8 test_step2.py input/sample.mp3 --theme "Saigon after dark"
python test_step3.py input/sample.mp3
python -m unittest -v test_quality_pipeline
```

Step 2 calls 9router for a blueprint. Step 3 renders assets and a preview. It accepts a saved blueprint with `--blueprint blueprint.json`.
