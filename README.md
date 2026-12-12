# CapCut Template Asset & Blueprint Generator

Turn an MP3 and a trend theme into a ZIP you can use to assemble a vertical template in CapCut Desktop. The pipeline analyzes the audio, writes a scene plan with Vietnamese hooks, renders AI-generated 1080×1920 slot images, and delivers the bundle to your Telegram chat.

## AI visuals in Version 2.0

Each scene's visual prompt goes to Pollinations for a background image. Pillow crops the result to 9:16, applies a dark vignette, and centers the Vietnamese hook with a soft drop shadow. A slot uses a dark gradient if its request times out, the provider is unavailable, or the response cannot be decoded. Audio trimming and timeline timings follow the same beat slots.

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

### Configure 9router, Pollinations, and Telegram

Create a `.env` file in the repository root and set the values for your installation.

```dotenv
OPENAI_BASE_URL=http://localhost:20128/v1
OPENAI_API_KEY=your-9router-api-key
OPENAI_MODEL_NAME=gpt-4o-mini
POLLINATIONS_API_KEY=
TELEGRAM_BOT_TOKEN=your-telegram-bot-token
TELEGRAM_CHAT_ID=your-chat-id
```

1. Use your 9router API base URL, key, and routed model ID. The model needs to support tool calling for the structured scene plan. If you omit `OPENAI_MODEL_NAME`, the pipeline uses `gpt-4o-mini`. [9router integration guide](https://github.com/decolua/9router/blob/master/gitbook/content/en/integration/other-tools.md)
2. Create a bot through [BotFather](https://t.me/BotFather), then open a private chat with your bot and send `/start`. Get the chat ID from `message.chat.id` in the bot's updates. [Telegram getUpdates](https://core.telegram.org/bots/api#getupdates)
3. Leave `POLLINATIONS_API_KEY` empty to try the free Classic route. It has limited capacity. Set a Pollinations secret key to use FLUX.1 Schnell through the authenticated gateway, where requests can consume Pollen credits. [Pollinations keys](https://enter.pollinations.ai/keys) · [Pollinations authentication](https://github.com/pollinations/pollinations/blob/main/gen.pollinations.ai/src/docs/authentication.md)

## Run the pipeline

Run the command from the repository root with an MP3 path and a theme.

```sh
python main.py input/sample.mp3 --theme "Saigon after dark"
python main.py "input/my track.mp3" --theme "Cuối tuần ở Đà Lạt"
```

The command prints the local ZIP path and the Telegram message ID. The timestamped ZIP in `output/` contains numbered slot PNGs, `audio.mp3` (or `audio.wav` for a trimmed range), and `timeline_guide.md`. Telegram receives the ZIP with a summary in its caption. Import the images and audio into CapCut Desktop and follow the guide's start times, durations, transitions, and effects.

If delivery fails, the command exits with an error and reports the path of the ZIP it saved. If Telegram reports `chat not found`, send `/start` to the bot and verify that `TELEGRAM_CHAT_ID` matches that chat's ID. The hosted Telegram Bot API currently accepts document uploads up to 50 MB. [Telegram sendDocument](https://core.telegram.org/bots/api#senddocument)

## Architecture

```mermaid
flowchart LR
    Audio["MP3 and theme"] --> Beats["Beat analyzer"]
    Beats --> Director["Director"]
    Director --> Assets["Asset builder"]
    Assets --> Delivery["ZIP and Telegram"]
```

| Stage | Module | Responsibility |
| --- | --- | --- |
| Beat analyzer | [`src/tools/beat_analyzer.py`](src/tools/beat_analyzer.py) | Estimates tempo, detects strong onsets, and builds contiguous clip slots. |
| Director | [`src/agents/director_agent.py`](src/agents/director_agent.py) | Uses 9router and Pydantic to produce one scene per slot, with a Vietnamese hook and CapCut suggestions. |
| Asset builder | [`src/tools/asset_builder.py`](src/tools/asset_builder.py) | Requests scene backgrounds from Pollinations, renders Vietnamese overlays with Pillow, prepares the audio, and writes the timeline guide. |
| Packager | [`src/tools/packager.py`](src/tools/packager.py) | Creates the ZIP and uploads it through the official Telegram Bot API. |

[`src/graph/workflow.py`](src/graph/workflow.py) compiles the LangGraph workflow. Nodes exchange typed state and validated models defined in [`src/schemas/state.py`](src/schemas/state.py).

## Check stages individually

```sh
python test_step1.py input/sample.mp3
python -X utf8 test_step2.py input/sample.mp3 --theme "Saigon after dark"
python test_step3.py input/sample.mp3
```

Step 2 calls 9router. Step 3 calls Pollinations with sample prompts by default and accepts a saved Step 2 blueprint via `--blueprint blueprint.json`.
