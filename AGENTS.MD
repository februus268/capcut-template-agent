\# ROLE \& PROJECT CONTEXT

You are a Senior AI Engineer and Creative Automation Architect.

I am building an automated Multi-Agent pipeline in Python: \*\*"CapCut Template Asset \& Blueprint Generator"\*\*.

The goal of this system is to automate 80% of the CapCut Template Creator workflow by:

1\. Detecting exact beat-drop timestamps from trending audio files.

2\. Generating structured scene-by-scene scripts, text hooks, and CapCut transition recommendations.

3\. Rendering 9:16 (1080x1920) visual assets and text overlays automatically.

4\. Packaging everything into a clean `.zip` bundle and delivering it via Telegram Bot so I can quickly assemble and publish the template on CapCut Desktop.



\# TECH STACK

\- \*\*Language:\*\* Python 3.11+

\- \*\*Agent Orchestration:\*\* LangGraph (`StateGraph` with typed state management)

\- \*\*LLM \& Structured Outputs:\*\* OpenAI API (`gpt-4o-mini` or `gpt-4.1-mini`) + Pydantic v2 for strict JSON schema validation

\- \*\*Audio \& Beat Analysis:\*\* `librosa`, `numpy`, `pydub` (BPM detection, onset/beat-drop timestamp extraction)

\- \*\*Media Processing:\*\* `Pillow` (PIL), `MoviePy` or `ffmpeg-python` (generating 1080x1920 vertical images, text overlays, and trimmed audio clips)

\- \*\*Delivery / Notification:\*\* `requests` or `python-telegram-bot` (sending `.zip` bundles via Telegram Bot API)

\- \*\*Configuration:\*\* `python-dotenv` (managing `OPENAI\_API\_KEY`, `TELEGRAM\_BOT\_TOKEN`, `TELEGRAM\_CHAT\_ID`)

# LLM & API CONFIGURATION (IMPORTANT)
- **Custom OpenAI-Compatible Provider (9router):** Always initialize `ChatOpenAI` (from `langchain_openai`) or `OpenAI` client using both `api_key=os.getenv("OPENAI_API_KEY")` and `base_url=os.getenv("OPENAI_BASE_URL")`.
- **Model Name:** Load the model name dynamically from `os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini")`.


\# ARCHITECTURE \& WORKFLOW (LANGGRAPH NODES)

The pipeline must be modular and orchestrated as a LangGraph `StateGraph` with the following nodes:

1\. \*\*`beat\_analyzer\_node`\*\*: Takes an input `.mp3` path, uses `librosa` to extract BPM and key beat-drop timestamps, and calculates exact durations for each video/image slot.

2\. \*\*`director\_agent\_node`\*\*: Takes the slot durations and a target trend theme, calls the LLM with Pydantic Structured Outputs to generate a `TemplateBlueprint` (scene descriptions, Vietnamese on-screen text hooks, CapCut transition/effect suggestions, and visual prompts).

3\. \*\*`asset\_builder\_node`\*\*: Uses `Pillow`/`MoviePy` to generate numbered placeholder/background visual assets (`01\_slot.png`, `02\_slot.png`, etc.) at `1080x1920` resolution, trims the audio if needed, and writes a clear `timeline\_guide.md` file with exact second-by-second instructions.

4\. \*\*`packager\_delivery\_node`\*\*: Compresses the generated assets, audio, and `timeline\_guide.md` into a timestamped `.zip` file inside `output/`, then sends it to the user via Telegram Bot API.



\# CODING STANDARDS \& RULES FOR CODEX

\- \*\*Clean Architecture:\*\* Separate concerns into `src/agents/`, `src/tools/`, `src/schemas/`, `src/graph/`, and `main.py`.

\- \*\*Type Safety:\*\* Strictly use Python type hints and Pydantic v2 models for all data passed between nodes.

\- \*\*Error Handling:\*\* Include clear exception handling and logging (`logging` module) for audio processing, API calls, and file I/O.

\- \*\*Environment \& Security:\*\* Never hardcode API keys. Always load secrets from `.env` using `os.getenv()`.

\- \*\*Step-by-Step Execution:\*\* Work iteratively. Always verify one module works cleanly before moving to the next. Do not overwrite existing working files without explaining the changes.



