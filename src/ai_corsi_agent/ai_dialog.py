"""Finestra di configurazione del servizio IA."""

from collections import Counter
from collections.abc import Callable
from queue import Empty, SimpleQueue
from threading import Event, Thread
from tkinter import TclError

import customtkinter as ctk

from .chatgpt import ChatGPTError, ChatGPTSettings, ChatGPTStatus, ModelCatalog


class AISettingsDialog(ctk.CTkToplevel):
    def __init__(self, parent: ctk.CTk, settings: ChatGPTSettings) -> None:
        super().__init__(parent)
        self.title("Impostazioni IA")
        self.transient(parent)
        self.minsize(450, 330)
        self.resizable(False, False)
        self.grid_columnconfigure(0, weight=1)
        self._settings = settings
        self._result: SimpleQueue[ModelCatalog | str | None] = SimpleQueue()
        self._catalog: ModelCatalog | None = None
        self._model_ids: dict[str, str] = {}
        self._cancel: Event | None = None
        self._pending = False
        self._poll_id: str | None = None
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _event: self.destroy())

        ctk.CTkLabel(self, text="ChatGPT", font=ctk.CTkFont(size=22, weight="bold")).grid(
            row=0, column=0, sticky="w", padx=20, pady=(16, 0),
        )
        self._account = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=380)
        self._account.grid(row=1, column=0, sticky="ew", padx=20)
        self._message = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=380)
        self._message.grid(row=2, column=0, sticky="ew", padx=20, pady=(4, 10))
        ctk.CTkLabel(
            self, text="L’accesso si apre in una scheda del browser predefinito.",
            anchor="w", justify="left", wraplength=380,
        ).grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 10))

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 8))
        self._connect = ctk.CTkButton(actions, text="Continua con ChatGPT", command=self._connect_account)
        self._connect.grid(row=0, column=0, sticky="w")
        self._switch = ctk.CTkButton(actions, text="Altro account", command=lambda: self._connect_account(new_account=True))
        self._switch.grid(row=0, column=1, padx=(8, 0), sticky="w")
        self._disconnect = ctk.CTkButton(actions, text="Disconnetti", command=self._disconnect_account)
        self._disconnect.grid(row=0, column=1, padx=(8, 0), sticky="w")

        models = ctk.CTkFrame(self, fg_color="transparent")
        models.grid(row=5, column=0, sticky="ew", padx=20, pady=(2, 8))
        models.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(models, text="Modello", anchor="w").grid(row=0, column=0, sticky="w")
        self._model = ctk.CTkOptionMenu(models, dynamic_resizing=False, command=self._select_model)
        self._model.grid(row=1, column=0, sticky="ew")
        self._reload = ctk.CTkButton(models, text="Aggiorna elenco", command=self._reload_models)
        self._reload.grid(row=1, column=1, padx=(8, 0))

        self._cancel_button = ctk.CTkButton(self, text="Annulla accesso", command=self._cancel_connect)
        self._cancel_button.grid(row=6, column=0, sticky="w", padx=20, pady=(0, 14))
        ctk.CTkButton(self, text="Chiudi", width=75, command=self.destroy).grid(
            row=6, column=0, sticky="e", padx=20, pady=(0, 14),
        )
        if self._render().plan_allowed:
            self._reload_models()
        self.lift()

    def _render(self, message: str | None = None) -> ChatGPTStatus:
        try:
            status = self._settings.status()
        except ChatGPTError as error:
            status = ChatGPTStatus()
            message = str(error)
        self._account.configure(text=status.email or "Account personale ChatGPT")
        self._message.configure(text=message or status.message)
        self._connect.configure(
            text="Ricollega ChatGPT" if status.registered else "Continua con ChatGPT",
            state="disabled" if self._pending else "normal",
        )
        if status.registered and not status.linked:
            self._switch.grid()
        else:
            self._switch.grid_remove()
        if status.linked:
            self._disconnect.grid()
        else:
            self._disconnect.grid_remove()
        for button in (self._switch, self._disconnect):
            button.configure(state="disabled" if self._pending else "normal")
        self._reload.configure(state="normal" if status.plan_allowed and not self._pending else "disabled")
        choices = self._model_ids if status.plan_allowed else {}
        self._model.configure(values=list(choices), state="normal" if choices and not self._pending else "disabled")
        selected = next((name for name, slug in choices.items() if slug == status.preferred_model), None)
        if selected is None and status.preferred_model:
            selected = "Modello salvato non disponibile" if self._catalog is not None else status.preferred_model
        self._model.set(selected or "Scegli un modello")
        if self._cancel is None:
            self._cancel_button.grid_remove()
        else:
            self._cancel_button.grid()
            self._cancel_button.configure(state="disabled" if self._cancel.is_set() else "normal")
        return status

    def _connect_account(self, *, new_account: bool = False) -> None:
        if self._pending:
            return
        cancelled = Event()
        self._cancel = cancelled
        self._clear_catalog()

        def connect() -> ModelCatalog | None:
            self._settings.connect(cancelled, new_account=new_account)
            if self._settings.status().plan_allowed:
                try:
                    return self._settings.models()
                except ChatGPTError:
                    raise ChatGPTError("Account collegato. Per caricare i modelli, premi Aggiorna elenco.") from None
            return None

        self._start(connect, "Completa l’accesso e l’autorizzazione nel browser.")

    def _disconnect_account(self) -> None:
        self._clear_catalog()

        def disconnect() -> str:
            if self._settings.disconnect():
                return "Account ChatGPT disconnesso."
            return "Account rimosso qui. Controlla la disconnessione anche nelle impostazioni di ChatGPT."

        self._start(disconnect, "Disconnessione di ChatGPT in corso…")

    def _clear_catalog(self) -> None:
        self._catalog = None
        self._model_ids.clear()

    def _reload_models(self) -> None:
        self._clear_catalog()
        self._start(self._settings.models, "Caricamento dei modelli disponibili…")

    def _select_model(self, label: str) -> None:
        catalog = self._catalog
        if catalog is None:
            return
        model = self._model_ids[label]

        def save() -> str:
            self._settings.save_model(catalog, model)
            return "Modello salvato."

        self._start(save, "Salvataggio del modello…")

    def _start(self, operation: Callable[[], ModelCatalog | str | None], message: str) -> None:
        if self._pending:
            return
        self._pending = True
        self._render(message)

        def run() -> None:
            try:
                self._result.put(operation())
            except ChatGPTError as error:
                self._result.put(str(error))
            except Exception:
                self._result.put("Operazione ChatGPT non riuscita. Riprova.")

        Thread(target=run, daemon=True).start()
        self._poll_id = self.after(100, self._poll)

    def _poll(self) -> None:
        self._poll_id = None
        try:
            result = self._result.get_nowait()
        except Empty:
            self._poll_id = self.after(100, self._poll)
            return
        self._pending = False
        self._cancel = None
        if isinstance(result, ModelCatalog):
            self._catalog = result
            names = Counter(name for _, name in result.models)
            self._model_ids = {
                name if names[name] == 1 else f"{name} ({slug})": slug
                for slug, name in result.models
            }
            self._render(None if self._model_ids else "OpenAI non mostra modelli per questo account.")
        else:
            self._render(result)
        self.lift()

    def _cancel_connect(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self._render("Annullamento dell’accesso…")

    def destroy(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        if self._poll_id is not None:
            try:
                self.after_cancel(self._poll_id)
            except TclError:
                pass
        super().destroy()
