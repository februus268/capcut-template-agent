# Windows launchers

Use the launchers under `scripts/windows/`. They switch to the project root before running Python, so they work when opened from Explorer, a desktop shortcut, or another working directory.

| Launcher | Purpose | Command from the project root |
| --- | --- | --- |
| `run_ui.bat` | Open Februus Studio | `python -X utf8 -m src.tools.studio_launcher` |
| `run_auto.bat` | Choose an archetype, deliver the bundle, and open the draft | `python -X utf8 main.py --auto --open-capcut` |
| `run_custom.bat` | Enter an optional link and creative brief | `python -X utf8 main.py --url "VIDEO_URL" --idea "YOUR_IDEA"` |
| `run_daily_startup.bat` | Check the daily run and log progress | `python -X utf8 main.py --daily` |
| `Import-CapCut-ZIP.cmd` | Select a ZIP or drop it onto the launcher | `python -X utf8 main.py --import-capcut "PATH_TO_ZIP"` |

The personal `.bat` files stay local. A fresh clone includes the ZIP importer and can use the commands above with the project virtual environment active.

## Startup shortcut

1. Press **Win+R**, enter `shell:startup`, and press **Enter**.
2. Create a shortcut to `scripts/windows/run_daily_startup.bat`. If a shortcut still points to the project root's old launcher path, update its target.
3. After signing in, check `data/startup.log` for the batch launcher's output.

For a fresh clone, set the shortcut target to the full path to `.venv\Scripts\python.exe`, followed by the full path to `main.py` and `--daily`. Quote both paths and set **Start in** to the project directory.
