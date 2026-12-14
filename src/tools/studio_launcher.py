"""Start the local Streamlit Studio with a Windows-compatible server loop."""

import asyncio
import sys
from pathlib import Path
from threading import current_thread, main_thread

from streamlit.web.cli import main as streamlit_main


def main() -> None:
    if sys.platform == "win32" and sys.version_info < (3, 14):
        # Python 3.13's Proactor can raise WinError 10054 while closing a reset
        # socket. Keep Proactor subprocess support in the Playwright worker.
        class StudioEventLoopPolicy(asyncio.WindowsProactorEventLoopPolicy):
            def new_event_loop(self) -> asyncio.AbstractEventLoop:
                if current_thread() is main_thread():
                    return asyncio.SelectorEventLoop()
                return super().new_event_loop()

        asyncio.set_event_loop_policy(StudioEventLoopPolicy())

    app_path = Path(__file__).resolve().parents[2] / "app.py"
    streamlit_main(["run", str(app_path), "--server.headless=false", *sys.argv[1:]])


if __name__ == "__main__":
    main()
