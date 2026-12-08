"""Pannello desktop per avviare e seguire l’automazione."""

from datetime import datetime
from pathlib import Path
from queue import Empty
from time import monotonic

import customtkinter as ctk

from . import __version__
from .ai_dialog import AISettingsDialog
from .assessment_dialog import AssessmentDialog
from .browser import BrowserWorker, Command, Status
from .chatgpt import ChatGPTSettings
from .session import Mode


class Panel(ctk.CTk):
    def __init__(self, profile: Path, handouts: Path, log_path: Path | None = None, *, ai_config: Path) -> None:
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")
        super().__init__()
        self.title("Corsi Conflavoro")
        self.geometry("490x490")
        self.minsize(410, 445)
        self._profile = profile
        self._handouts = handouts
        self._log_path = log_path
        self._ai_settings = ChatGPTSettings(ai_config)
        self._ai_dialog: AISettingsDialog | None = None
        self._assessment_dialog: AssessmentDialog | None = None
        self._worker: BrowserWorker | None = None
        self._status = Status(Mode.MANUAL, "Apertura di Classroom…")
        self._last_event: tuple[str, str] | None = None
        self._events: list[str] = []
        self._closing = False
        self._browser_started = False
        self.protocol("WM_DELETE_WINDOW", self._close)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(6, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 2))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(header, text="Corsi Conflavoro", font=ctk.CTkFont(size=26, weight="bold")).grid(
            row=0, column=0, sticky="w",
        )
        ctk.CTkLabel(header, text=f"v{__version__}").grid(row=0, column=1, sticky="e")
        ctk.CTkButton(
            header, text="⚙", width=34, height=32, font=ctk.CTkFont(size=20),
            fg_color="transparent", text_color=("gray15", "gray90"),
            hover_color=("gray85", "gray25"), command=self._open_ai_settings,
        ).grid(row=0, column=2, sticky="e", padx=(8, 0))
        self._mode = ctk.CTkLabel(self, text=Mode.MANUAL, font=ctk.CTkFont(size=13, weight="bold"))
        self._mode.grid(row=1, column=0, sticky="w", padx=24)

        card = ctk.CTkFrame(self)
        card.grid(row=2, column=0, sticky="ew", padx=24, pady=(14, 8))
        card.grid_columnconfigure(0, weight=1)
        self._lesson = ctk.CTkLabel(card, text="Nessuna lezione aperta", anchor="w", justify="left", wraplength=350)
        self._lesson.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 4))
        self._message = ctk.CTkLabel(card, text=self._status.message, anchor="w", justify="left", wraplength=350)
        self._message.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))
        self._progress = ctk.CTkProgressBar(card)
        self._progress.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 2))
        self._progress_text = ctk.CTkLabel(card, text="Avanzamento non disponibile", anchor="w")
        self._progress_text.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 8))

        controls = ctk.CTkFrame(self, fg_color="transparent")
        controls.grid(row=3, column=0, sticky="ew", padx=24, pady=(8, 8))
        for column in range(3):
            controls.grid_columnconfigure(column, weight=1)
        self._start = ctk.CTkButton(controls, text="Avvia", width=100, command=self._start_session)
        self._start.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self._pause = ctk.CTkButton(controls, text="Pausa", width=100, command=self._toggle_pause)
        self._pause.grid(row=0, column=1, sticky="ew", padx=6)
        self._stop = ctk.CTkButton(controls, text="Ferma", width=100, command=lambda: self._send(Command.STOP))
        self._stop.grid(row=0, column=2, sticky="ew", padx=(6, 0))
        self._analyze = ctk.CTkButton(self, text="Analizza il test con ChatGPT", command=self._open_assessment)
        self._analyze.grid(row=4, column=0, sticky="ew", padx=24, pady=(0, 8))
        self._analyze.grid_remove()

        event_header = ctk.CTkFrame(self, fg_color="transparent")
        event_header.grid(row=5, column=0, sticky="ew", padx=24, pady=(4, 0))
        event_header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(event_header, text="Eventi", font=ctk.CTkFont(size=14, weight="bold")).grid(
            row=0, column=0, sticky="w",
        )
        if self._log_path is not None:
            self._copy_log = ctk.CTkButton(
                event_header, text="Copia percorso log", height=24, command=self._copy_log_path,
            )
            self._copy_log.grid(row=0, column=1, sticky="e")
        self._copy_handouts = ctk.CTkButton(
            event_header, text="Copia cartella dispense", height=24, command=self._copy_handouts_path,
        )
        self._copy_handouts.grid(row=0, column=2, sticky="e", padx=(6, 0))
        self._log = ctk.CTkTextbox(self, height=100, wrap="word", state="disabled")
        self._log.grid(row=6, column=0, sticky="nsew", padx=24, pady=(4, 16))

        self._open_browser()
        self.after(80, self._poll)

    def _open_ai_settings(self) -> None:
        if self._closing:
            return
        if self._ai_dialog is None or not self._ai_dialog.winfo_exists():
            self._ai_dialog = AISettingsDialog(self, self._ai_settings)
        else:
            self._ai_dialog.lift()
        self._ai_dialog.focus_set()

    def _copy_log_path(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(str(self._log_path))
        self._copy_log.configure(text="Percorso copiato")

    def _open_assessment(self) -> None:
        if not self._worker or not self._status.assessment_open or self._closing:
            return
        if self._assessment_dialog is None or not self._assessment_dialog.winfo_exists():
            self._assessment_dialog = AssessmentDialog(self, self._worker, self._ai_settings, self._handouts)
        else:
            self._assessment_dialog.lift()
        self._assessment_dialog.focus_set()

    def _copy_handouts_path(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(str(self._handouts))
        self._copy_handouts.configure(text="Cartella copiata")

    def _open_browser(self) -> None:
        self._worker = BrowserWorker(self._profile, self._handouts)
        self._browser_started = False
        self._render(Status(Mode.MANUAL, "Apertura di Chromium…"))
        self._worker.thread.start()

    def _send(self, command: Command) -> None:
        if self._worker:
            self._worker.send(command)

    def _start_session(self) -> None:
        if not self._status.browser_open:
            if not self._worker or not self._worker.thread.is_alive():
                self._open_browser()
            return
        self._send(Command.START)

    def _toggle_pause(self) -> None:
        command = Command.RESUME if self._status.mode is Mode.PAUSED else Command.PAUSE
        self._send(command)

    def _render(self, status: Status) -> None:
        self._status = status
        self._mode.configure(text=status.mode.value)
        self._lesson.configure(text=status.title or "Nessuna lezione aperta")
        self._message.configure(text=status.message)
        self._progress.set((status.watched or 0) / 100)
        self._progress_text.configure(
            text=f"{status.watched}% del video visto" if status.watched is not None else "Avanzamento non disponibile",
        )
        active = status.mode in (Mode.RUNNING, Mode.PAUSED)
        can_reopen = self._browser_started and self._worker and not self._worker.thread.is_alive()
        self._start.configure(
            text="Avvia" if status.browser_open else "Apri browser",
            state="normal" if not self._closing and not active and (status.browser_open or can_reopen) else "disabled",
        )
        self._pause.configure(
            text="Riprendi" if status.mode is Mode.PAUSED else "Pausa",
            state="normal" if status.browser_open and active and not self._closing else "disabled",
        )
        self._stop.configure(state="normal" if status.browser_open and active and not self._closing else "disabled")
        if status.assessment_open and not self._closing:
            self._analyze.grid()
        else:
            self._analyze.grid_remove()

        event = (status.title, status.message)
        if event != self._last_event:
            self._last_event = event
            stamp = datetime.now().strftime("%H:%M:%S")
            self._events = (self._events + [f"{stamp}  {status.message}"])[-80:]
            self._log.configure(state="normal")
            self._log.delete("1.0", "end")
            self._log.insert("end", "\n".join(self._events) + "\n")
            self._log.see("end")
            self._log.configure(state="disabled")

    def _poll(self) -> None:
        if self._worker:
            try:
                while True:
                    status = self._worker.updates.get_nowait()
                    self._browser_started = True
                    self._render(status)
            except Empty:
                pass
            if not self._worker.thread.is_alive() and not self._status.browser_open:
                self._render(self._status)
        if not self._closing:
            self.after(80, self._poll)

    def _close(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._ai_dialog is not None and self._ai_dialog.winfo_exists():
            self._ai_dialog.destroy()
        if self._assessment_dialog is not None and self._assessment_dialog.winfo_exists():
            self._assessment_dialog.destroy()
        self._send(Command.CLOSE)
        self._render(self._status)
        self._wait_for_close(monotonic() + 25)

    def _wait_for_close(self, deadline: float) -> None:
        if self._worker and self._worker.thread.is_alive() and monotonic() < deadline:
            self.after(80, self._wait_for_close, deadline)
        else:
            self.destroy()
