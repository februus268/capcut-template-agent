# CapCut Template Multi-Agent Pipeline

![Illustrated Februus workspace in a macOS-style window with progress, storyboard, and a vertical preview](docs/github/social-preview.png)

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

Start with a sound. Finish with an **editable CapCut draft**. Februus chooses the music, keeps the full recording, and builds the timeline. You set the photo count and make the final call in CapCut.

## 🎬 Key features

- **Build around the sound.** Automatic standard templates prefer 15–30-second recordings, with a 12–45-second fallback. You can also bring a link or MP3. Photo changes follow the beat across the full recording.
- **Try three edits before the first render.** For multi-slot standard templates, Februus scores different treatments on the same cuts and renders the winner.
- **Replace media in CapCut.** The draft keeps media, music, text, and transitions on editable tracks. Preview the whole edit or inspect individual scenes in Studio.
- **Pick up where you left off.** Checkpoints save the selected recording, completed renders, and Telegram delivery receipts.

### Template modes

| Studio option | What you get |
| --- | --- |
| **Standard template → Trend-based** | Beat-matched cuts with replaceable photos and editable motion. |
| **Standard template → Lyrics** | Editable lyrics from the recording or an uploaded LRC/SRT. Choose one replaceable photo for the full song or several photos. Music and lyrics use separate tracks. |
| **AI template → AI image / AI video** | Delivers a ZIP with one source portrait and a separate music track. Telegram also delivers the model-specific prompt for finishing in CapCut Mobile. |

## 🛠️ Setup

Set `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` to use Workers AI for text and images. Text uses the configured `CLOUDFLARE_CHAT_MODEL` and falls back to 9router if the request or JSON validation fails. Set the model to an empty value to use 9router for text.

Use Python 3.11+ and put Deno or Node.js on `PATH` for YouTube extraction. [yt-dlp runtime setup](https://github.com/yt-dlp/yt-dlp/wiki/EJS)

```sh
git clone https://github.com/februus268/capcut-template-agent.git
cd capcut-template-agent
python -m venv .venv
```

Activate the environment with `.\.venv\Scripts\Activate.ps1` on Windows PowerShell or `source .venv/bin/activate` on macOS/Linux.

```sh
python -m pip install -r requirements.txt
playwright install chromium
```

Copy [.env.example](.env.example) to `.env`, start 9router, and set its base URL, API key, and a chat model that supports tool calling. For Telegram delivery, set the bot token and destination chat ID. [BotFather](https://t.me/BotFather) · [Find your chat ID](https://core.telegram.org/bots/api#getupdates)

## ▶️ Usage

### Open Studio

```sh
python -X utf8 -m src.tools.studio_launcher
```

Choose **Auto** or **Paste a link**, then pick a template type. Approve the music and photo count before rendering. Follow the six-stage tracker, inspect the 9:16 preview, and download the FCPXML or ZIP. Switch between English and Vietnamese using **EN** or **VI**.

### Run from the command line

```sh
python main.py --auto
python main.py --url "https://www.youtube.com/watch?v=VIDEO_ID" --idea "A relaxed Saigon night photo dump"
python main.py --audio input/sample.mp3 --theme "Saigon after dark"
python main.py --daily
```

Use `--archetype hook_only` to choose a style or `--learn` to refresh public CapCut benchmarks. Daily mode resumes incomplete work and skips the date after confirmed delivery. [Windows launchers and startup](docs/04-operations/windows-launchers.md)

### Open a draft in CapCut Desktop

On Windows, open CapCut once to initialize its project library. Then install the draft dependencies and import a bundle.

```powershell
python -m pip install -r requirements-capcut.txt
python main.py --import-capcut "C:\path\to\bundle.zip"
```

You can also use **Import ZIP into CapCut** in Studio or [the Windows ZIP importer](scripts/windows/Import-CapCut-ZIP.cmd). Close CapCut before importing, then find the draft under **Projects**. To open the draft automatically after Telegram delivery, run `python main.py --auto --open-capcut`.

For an AI template, import the Telegram ZIP the same way, upload the draft to CapCut Space and open it in CapCut Mobile. Paste the delivered prompt into the compatible AI authoring tool. Generate only if CapCut shows zero credits. The creator publishes from CapCut. [Mobile AI workflow and troubleshooting](docs/04-operations/capcut-ai-authoring.md)

## 🧩 System architecture

```mermaid
flowchart LR
    Source["Trend or video link"] --> Hunter["Trend hunter"]
    Hunter --> Beats["Beat analysis"]
    MP3["Local MP3"] --> Beats
    Beats --> Review["Studio approval"]
    Review --> Plan["Director and Critic"]
    Beats -->|Unattended CLI| Plan
    Plan --> Timeline["Edit plan and checkpoint"]
    Timeline --> Render["Preview and editable assets"]
    Render --> Delivery["ZIP and Telegram"]
```

The trend hunter seeds YouTube searches from TikTok Creative Center. If YouTube fails, trend-based and lyrics templates try public TikTok search and music hashtags. Lyrics mode uses timed Vietnamese captions from the selected video. Song-name searches also match the requested title. The Director uses CapCut benchmarks and local examples in `data/winning_templates.json`. The approved edit is saved in `timeline.json` for the render, CapCut draft, and exports.

| Path | Purpose |
| --- | --- |
| `main.py` and `app.py` | CLI and Streamlit entry points |
| `src/` | Agents, LangGraph workflow, schemas and media tools |
| `scripts/` and `tests/` | Windows launchers, manual examples and regression tests |
| `docs/` | [Project documentation](docs/README.md) |

## 📦 Output and verification

Open the ZIP for the preview video, audio, clean backgrounds, and editable timeline files. The guide and Telegram caption include suggested Vietnamese titles and hashtags. Lyrics and AI modes include their own handoff files.

<details>
<summary>Recovery, advanced exports, and development checks</summary>

```sh
python main.py --resume "output/.runs/run-EXAMPLE"
python main.py --resend-zip "output/capcut_EXAMPLE.zip"
python main.py --draft-from-zip "output/capcut_EXAMPLE.zip" --draft-root "PATH_TO_DRAFTS"
python -m unittest discover -s tests -v
```

Resuming uses the saved receipt to avoid repeating a confirmed delivery. Set `KEEP_LATEST_BUNDLES` to change how many generated ZIPs stay local after successful delivery. For draft playback checks, see `python main.py --help`; manual audio, blueprint and render examples live in `scripts/examples/`.

</details>
