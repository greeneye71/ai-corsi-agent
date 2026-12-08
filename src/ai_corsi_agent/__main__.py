"""Avvio del pannello locale."""

import argparse
import os
import sys
from contextlib import ExitStack
from importlib.util import find_spec
from pathlib import Path

from . import __version__
from .diagnostics import diagnostic_log


def main() -> int:
    parser = argparse.ArgumentParser(description="Assistente per i corsi Conflavoro Classroom")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--check", action="store_true", help="Verifica le dipendenze Python")
    parser.add_argument("--profile", type=Path, help="Directory locale del profilo Chromium")
    parser.add_argument("--dispense", type=Path, help="Directory di destinazione delle dispense")
    args = parser.parse_args()

    dependencies = {
        "_tkinter": "Tkinter (su Fedora: python3-tkinter)",
        "bs4": "beautifulsoup4",
        "customtkinter": "CustomTkinter",
        "playwright": "Playwright",
    }
    if args.check:
        dependencies.update({"jwt": "PyJWT", "cryptography": "cryptography"})
    missing = [description for module, description in dependencies.items() if find_spec(module) is None]
    if missing:
        for description in missing:
            print(f"Dipendenza mancante: {description}", file=sys.stderr)
        return 1
    if args.check:
        print("Dipendenze Python disponibili.")
        return 0

    from tkinter import TclError

    from .panel import Panel

    data_directory = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    profile = args.profile or data_directory / "ai-corsi-agent" / "browser"
    handouts = args.dispense or data_directory / "ai-corsi-agent" / "dispense"
    state_directory = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    log_path = state_directory / "ai-corsi-agent" / "diagnostica.log"
    config_directory = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    ai_config = config_directory / "ai-corsi-agent" / "ia" / "chatgpt.json"
    with ExitStack() as stack:
        try:
            stack.enter_context(diagnostic_log(log_path))
        except OSError as error:
            print(f"Impossibile creare il log: {error}", file=sys.stderr)
            log_path = None
        try:
            panel = Panel(profile.expanduser(), handouts.expanduser().absolute(), log_path=log_path, ai_config=ai_config)
        except TclError as error:
            print(f"Impossibile aprire il pannello grafico: {error}", file=sys.stderr)
            return 1
        panel.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
