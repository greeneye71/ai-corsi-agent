"""Revisione e compilazione delle proposte per il test aperto."""

from concurrent.futures import Future
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
from tkinter import BooleanVar

import customtkinter as ctk

from .assessment import Analysis, Assessment, AssessmentError, Proposal, analyze
from .browser import BrowserWorker
from .chatgpt import ChatGPTError, ChatGPTSettings


class AssessmentDialog(ctk.CTkToplevel):
    def __init__(
        self, parent: ctk.CTk, browser: BrowserWorker, settings: ChatGPTSettings, handouts: Path,
    ) -> None:
        super().__init__(parent)
        self.title("Assistente test")
        self.transient(parent)
        self.geometry("660x590")
        self.minsize(510, 420)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._browser = browser
        self._settings = settings
        self._handouts = handouts
        self._cancelled = Event()
        self._poll_id: str | None = None
        self._result: SimpleQueue[tuple[Assessment, Analysis] | str] = SimpleQueue()
        self._fill: Future[int] | None = None
        self._assessment: Assessment | None = None
        self._selections: list[tuple[BooleanVar, Proposal]] = []
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        ctk.CTkLabel(self, text="Proposte per il test", font=ctk.CTkFont(size=22, weight="bold")).grid(
            row=0, column=0, sticky="w", padx=20, pady=(16, 2),
        )
        self._message = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=460)
        self._message.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 10))
        self._review = ctk.CTkScrollableFrame(self)
        self._review.grid(row=2, column=0, sticky="nsew", padx=20)
        self._review.grid_columnconfigure(0, weight=1)

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=3, column=0, sticky="ew", padx=20, pady=14)
        actions.grid_columnconfigure(2, weight=1)
        self._apply = ctk.CTkButton(actions, text="Compila selezionate", state="disabled", command=self._apply_answers)
        self._apply.grid(row=0, column=0, sticky="w")
        self._retry = ctk.CTkButton(actions, text="Riprova", width=80, command=self._start)
        self._retry.grid(row=0, column=1, padx=(8, 0), sticky="w")
        ctk.CTkButton(actions, text="Chiudi", width=80, command=self.destroy).grid(row=0, column=2, sticky="e")
        self._start()

    def _start(self) -> None:
        for widget in self._review.winfo_children():
            widget.destroy()
        self._selections.clear()
        self._assessment = None
        self._retry.configure(state="disabled")
        self._apply.configure(state="disabled")
        self._message.configure(text="Leggo le domande e cerco i passaggi pertinenti nelle dispense…")
        pending = self._browser.read_assessment()

        def run() -> None:
            try:
                assessment = pending.result(timeout=10)
                analysis = analyze(assessment, self._settings, self._handouts, self._cancelled)
                self._result.put((assessment, analysis))
            except (AssessmentError, ChatGPTError) as error:
                self._result.put(str(error))
            except TimeoutError:
                pending.cancel()
                self._result.put("La scheda di Classroom non risponde. Riprova.")
            except Exception:
                self._result.put("Impossibile completare l’analisi del test. Riprova.")

        Thread(target=run, daemon=True, name="Analisi test").start()
        self._poll_id = self.after(120, self._poll_analysis)

    def _poll_analysis(self) -> None:
        self._poll_id = None
        try:
            result = self._result.get_nowait()
        except Empty:
            self._poll_id = self.after(120, self._poll_analysis)
            return
        self._retry.configure(state="normal")
        if isinstance(result, str):
            self._message.configure(text=result)
            return
        assessment, analysis = result
        self._assessment = assessment
        proposals = analysis.proposals
        by_question = {proposal.question: proposal for proposal in proposals}
        cited = sum(proposal.passage is not None for proposal in proposals)
        summary = (
            f"{len(proposals)} proposte su {len(assessment.questions)} domande. "
            f"{cited} dalle dispense e {len(proposals) - cited} da verificare."
        )
        if analysis.handouts_notice:
            summary += f"\n{analysis.handouts_notice}"
        self._message.configure(text=summary)
        for number, question in enumerate(assessment.questions, 1):
            ctk.CTkLabel(
                self._review, text=f"{number}. {question.text}", anchor="w", justify="left", wraplength=440,
                font=ctk.CTkFont(size=14, weight="bold"),
            ).grid(row=number * 3, column=0, sticky="ew", padx=8, pady=(12, 2))
            proposal = by_question.get(number)
            if proposal is None:
                self._detail(number * 3 + 1, "Nessuna risposta proposta.")
                continue
            passage = proposal.passage
            selected = BooleanVar(self, value=passage is not None)
            self._selections.append((selected, proposal))
            ctk.CTkCheckBox(
                self._review, text="Inserisci questa risposta", variable=selected, command=self._update_apply,
            ).grid(row=number * 3 + 1, column=0, sticky="w", padx=8)
            if passage is not None:
                details = f"{passage.file} · pagina {passage.page}\n«{proposal.support}»"
            else:
                details = f"Conoscenze di ChatGPT · Da verificare\n{proposal.support}"
            self._detail(number * 3 + 2, f"{question.choices[proposal.option - 1].text}\n{details}")
        self._update_apply()

    def _detail(self, row: int, text: str) -> None:
        ctk.CTkLabel(self._review, text=text, anchor="w", justify="left", wraplength=440).grid(
            row=row, column=0, sticky="ew", padx=8, pady=(0, 4),
        )

    def _update_apply(self) -> None:
        available = self._fill is None and any(selected.get() for selected, _ in self._selections)
        self._apply.configure(state="normal" if available else "disabled")

    def _apply_answers(self) -> None:
        if self._assessment is None or self._fill is not None:
            return
        answers = tuple((item.question, item.option) for selected, item in self._selections if selected.get())
        if not answers:
            return
        self._fill = self._browser.fill_assessment(self._assessment, answers)
        self._apply.configure(state="disabled")
        self._retry.configure(state="disabled")
        self._message.configure(text="Inserisco le risposte selezionate nella scheda…")
        self._poll_id = self.after(120, self._poll_fill, len(answers))

    def _poll_fill(self, requested: int) -> None:
        self._poll_id = None
        if not self._fill.done():
            if self._browser.thread.is_alive():
                self._poll_id = self.after(120, self._poll_fill, requested)
                return
            self._fill.cancel()
            message = "La scheda del test è stata chiusa."
        else:
            try:
                filled = self._fill.result()
            except AssessmentError as error:
                message = str(error)
            else:
                message = f"Risposte inserite {filled} su {requested}. Controlla il test in Classroom e consegnalo da lì."
        self._fill = None
        self._message.configure(text=message)
        self._retry.configure(state="normal")
        self._update_apply()

    def destroy(self) -> None:
        self._cancelled.set()
        if self._fill is not None:
            self._fill.cancel()
        if self._poll_id is not None:
            self.after_cancel(self._poll_id)
        super().destroy()
