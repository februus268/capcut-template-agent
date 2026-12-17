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

Februus turns a trending sound, a YouTube or TikTok link, or a local MP3 into an **editable CapCut draft**. Audition the track, approve the excerpt and photo count in Studio, then review the finished edit in CapCut.

## 🎬 Key features

- **Find the cut.** Discover Vietnamese music from public trend signals, pick a continuous excerpt, and align cuts to beats and energy changes with Librosa.
- **Plan before rendering.** LangGraph guides creative direction and review. The Critic reviews the blueprint before rendering.
- **Keep the edit reusable.** A shared timeline drives the vertical preview, editable CapCut tracks, and Final Cut Pro export. The ZIP also includes Vietnamese title and hashtag suggestions.
- **Resume a run.** Checkpoints preserve the approved music and completed work. A failed Telegram upload can be retried without rendering again.

### Template modes

| Studio option | What you get |
| --- | --- |
| **Standard template → Trend-based** | Beat-matched cuts with replaceable photos and editable motion. |
| **Standard template → Lyrics** | Editable lyrics from the selected recording or an uploaded LRC/SRT. |
| **Standard template → Lyrics · one background video** | One replaceable 9:16 clip, with music, lyrics and the opening fade on separate tracks. |
| **AI template** | A one-photo Before/After draft and a CapCut handoff with the prompt, model suggestions and reveal timing. The sample After is illustrative. |

## 🛠️ Setup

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

Choose **Auto** or **Paste a link**, pick a template type, and add an idea if you have one. Review the excerpt before rendering. The workspace shows live progress, the storyboard, and a 9:16 preview with FCPXML and ZIP downloads. Select **EN** in the header for English or **VI** for Vietnamese.

### Run from the command line

```sh
python main.py --auto
python main.py --url "https://www.youtube.com/watch?v=VIDEO_ID" --idea "A relaxed Saigon night photo dump"
python main.py --audio input/sample.mp3 --theme "Saigon after dark"
python main.py --daily
```

Use `--archetype hook_only` to choose a style or `--learn` to refresh public CapCut benchmarks. Daily mode resumes incomplete work and skips the date after confirmed delivery. On Windows, use a shortcut in Shell Startup to run daily mode at sign-in.

### Open a draft in CapCut Desktop

On Windows, open CapCut once to initialize its project library. Then install the draft dependencies and import a bundle.

```powershell
python -m pip install -r requirements-capcut.txt
python main.py --import-capcut "C:\path\to\bundle.zip"
```

You can also use **Import ZIP into CapCut** in Studio or [the Windows ZIP importer](Import-CapCut-ZIP.cmd). Close CapCut before importing, then find the draft under **Projects**. To open the draft automatically after Telegram delivery, run `python main.py --auto --open-capcut`.

Before publishing, test a replacement clip. For AI templates, configure the native AI action in CapCut and try a second photo to verify that it regenerates the After scene at the same beat. [CapCut publishing eligibility](https://www.capcut.com/help/fail-to-post-or-export-templates)

## 🧩 System architecture

```mermaid
flowchart LR
    Source["Trend or video link"] --> Hunter["Trend hunter"]
    Hunter --> Beats["Beat analysis"]
    MP3["Local MP3"] --> Beats
    Beats --> Review["Studio approval"]
    Review --> Plan["Director and Critic"]
    Beats -->|Unattended CLI| Plan
    Plan --> Timeline["Blueprint checkpoint"]
    Timeline --> Render["Preview and editable assets"]
    Render --> Delivery["ZIP and Telegram"]
```

The trend hunter uses public TikTok Creative Center data and YouTube search. The Director uses CapCut benchmarks and local examples in `data/winning_templates.json`. The render, CapCut draft, and exports share `timeline.json`.

| Path | Purpose |
| --- | --- |
| `main.py` and `app.py` | CLI and Streamlit entry points |
| `src/` | Agents, LangGraph workflow, schemas and media tools |
| `test_*.py` | Regression tests and manual examples |
| `Import-CapCut-ZIP.cmd` | Windows ZIP importer |

## 📦 Output and verification

Bundles include slot images, clean backgrounds, audio, a preview video, `timeline.json`, `timeline.fcpxml`, and `timeline_guide.md`. Lyrics and AI modes add their own handoff files. Open the guide or Telegram caption for publishing copy.

<details>
<summary>Recovery, advanced exports, and development checks</summary>

```sh
python main.py --resume "output/.runs/run-EXAMPLE"
python main.py --resend-zip "output/capcut_EXAMPLE.zip"
python main.py --draft-from-zip "output/capcut_EXAMPLE.zip" --draft-root "PATH_TO_DRAFTS"
python -m unittest -v test_quality_pipeline
```

Resuming uses the saved receipt to avoid repeating a confirmed delivery. Set `KEEP_LATEST_BUNDLES` to change how many generated ZIPs stay local after successful delivery. Run `python test_step1.py input/sample.mp3` to try beat analysis on the sample audio.

</details>
