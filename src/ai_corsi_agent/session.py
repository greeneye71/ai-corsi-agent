"""Flusso della sessione, indipendente dal browser e dal pannello."""

from dataclasses import dataclass
from enum import StrEnum

from .classroom import Dialog, Module, Screen, module_ids

MANUAL_PAUSE_MESSAGE = "Automazione in pausa."
INCOMPLETE_VIDEO_MESSAGE = "Classroom segnala parti non viste. Controlla i dati di tracciamento del video."


class Mode(StrEnum):
    MANUAL = "Manuale"
    RUNNING = "Automazione attiva"
    PAUSED = "In pausa"
    ASSESSMENT = "Questionario o test raggiunto"
    FINISHED = "Corso terminato"


class Player(StrEnum):
    LOADING = "in caricamento"
    PAUSED = "in pausa"
    STARTING = "in attesa di avanzamento"
    PLAYING = "in riproduzione"
    ENDED = "terminato"


class Action(StrEnum):
    PLAY = "Riproduci"
    RESET_PLAYER = "Pausa per riprovare l’avvio"
    CONFIRM = "Conferma dialogo"
    SAVE_HANDOUTS = "Salva dispense"
    NEXT = "Prossimo modulo"


@dataclass
class PlaybackClock:
    position: float | None = None
    advanced_at: float | None = None

    def observe(self, seconds: float, *, paused: bool, ended: bool, seeking: bool, now: float) -> Player:
        if ended or paused or seeking:
            self.position = self.advanced_at = None
            if ended:
                return Player.ENDED
            return Player.PAUSED if paused else Player.STARTING
        if self.position is not None:
            if seconds < self.position:
                self.advanced_at = None
            elif seconds > self.position:
                self.advanced_at = now
        self.position = seconds
        if self.advanced_at is not None and now - self.advanced_at <= 1.5:
            return Player.PLAYING
        return Player.STARTING


@dataclass(frozen=True)
class Decision:
    message: str
    action: Action | None = None


class Session:
    DIALOG_TIMEOUT = 8.0
    NAVIGATION_TIMEOUT = 12.0
    PLAYER_TIMEOUT = 25.0
    COMPLETION_TIMEOUT = 20.0
    STARTUP_TIMEOUT = 5.0

    def __init__(self) -> None:
        self.mode = Mode.MANUAL
        self.message = "Accedi a Classroom e apri una lezione."
        self._route: tuple[str, str] | None = None
        self._pending_route: tuple[str, str] | None = None
        self._navigation_deadline = 0.0
        self._reset_module(0.0)

    def _reset_module(self, now: float) -> None:
        self._wait_since = now
        self._played = False
        self._clear_startup()
        self._resume_player = False
        self._completed_since: float | None = None
        self._confirmed: Dialog | None = None
        self._confirmation_deadline = 0.0
        self._confirmation_wait_since: float | None = None
        self._transition_since: float | None = None
        self._overlap_destination: str | None = None
        self._saved_handouts: tuple[str, ...] = ()

    def _clear_startup(self) -> None:
        self._startup_since: float | None = None
        self._pause_for_retry_since: float | None = None
        self._startup_retried = False

    def start(self, screen: Screen, now: float) -> None:
        if screen.module is Module.ASSESSMENT:
            self._stop_for_assessment()
            return
        route = module_ids(screen.url)
        if route is None or screen.module not in (Module.VIDEO, Module.FILE):
            self.message = "Apri una lezione o una dispensa di Classroom, poi premi Avvia."
            return
        self._route = route
        self._pending_route = None
        self._reset_module(now)
        self.mode = Mode.RUNNING
        self.message = "Automazione avviata."

    def pause(self, message: str = MANUAL_PAUSE_MESSAGE) -> Decision:
        self.mode = Mode.PAUSED
        self.message = message
        return Decision(message)

    def resume(self, screen: Screen, now: float) -> None:
        if self.mode is not Mode.PAUSED:
            return
        if screen.module is Module.ASSESSMENT:
            self._stop_for_assessment()
            return
        route = module_ids(screen.url)
        if route is None or self._route is None or route[0] != self._route[0]:
            self.message = "Riapri un modulo del corso per riprendere."
            return
        if route != self._route:
            self._route = route
            self._pending_route = None
            self._reset_module(now)
        else:
            self._wait_since = now
            self._confirmation_wait_since = None
            self._clear_startup()
            self._resume_player = True
            if self._completed_since is not None:
                self._completed_since = now
        self.mode = Mode.RUNNING
        self.message = "Automazione ripresa."

    def stop(self) -> None:
        self.mode = Mode.MANUAL
        self.message = "Automazione fermata. Puoi usare il browser."

    def _stop_for_assessment(self) -> Decision:
        self.mode = Mode.ASSESSMENT
        self.message = "Prosegui a mano. Puoi riavviare l’automazione da una lezione."
        return Decision(self.message)

    def decide(self, screen: Screen, player: Player, now: float) -> Decision:
        if self.mode is not Mode.RUNNING:
            return Decision(self.message)
        if screen.module is Module.ASSESSMENT:
            return self._stop_for_assessment()
        if screen.module is Module.FINISHED:
            self.mode = Mode.FINISHED
            self.message = "Classroom segnala che il corso è terminato."
            return Decision(self.message)
        if screen.module is Module.LOGIN:
            return self.pause("Accedi di nuovo a Classroom, poi premi Riprendi.")

        route = module_ids(screen.url)
        if self._pending_route:
            if route == self._pending_route:
                self._route = route
                self._pending_route = None
                self._reset_module(now)
            elif route == self._route and now < self._navigation_deadline:
                return Decision("Attendo il caricamento del modulo successivo.")
            elif route == self._route:
                return self.pause("Il modulo successivo non si è aperto. Controlla la pagina nel browser.")
        if route is None or route != self._route:
            return self.pause("La scheda è passata a un’altra pagina. Apri un modulo del corso e premi Riprendi.")

        if screen.module not in (Module.VIDEO, Module.FILE):
            if now - self._wait_since < self.NAVIGATION_TIMEOUT:
                return Decision("Attendo che Classroom carichi il modulo.")
            return self.pause("Tipo di modulo non riconosciuto. Controlla la pagina nel browser.")

        if screen.dialog is Dialog.TRANSITION:
            if self._transition_since is None:
                self._transition_since = now
            if now - self._transition_since >= self.DIALOG_TIMEOUT:
                return self.pause("Il dialogo non si è aggiornato. Controllalo nel browser.")
            return Decision("Attendo l’aggiornamento del dialogo.")
        self._transition_since = None

        if screen.dialog is not None:
            if screen.dialog is Dialog.UNKNOWN:
                return self.pause("Classroom mostra un avviso da controllare nel browser.")
            if screen.module is not Module.VIDEO:
                return self.pause("Classroom mostra un dialogo video in un altro tipo di modulo.")
            secondary = screen.secondary_dialog
            if self._confirmed is screen.dialog or (secondary and self._confirmed is secondary.kind):
                if now >= self._confirmation_deadline:
                    return self.pause("Il dialogo è ancora aperto. Controllalo nel browser.")
                return Decision("Attendo la chiusura del dialogo.")
            if screen.dialog is Dialog.INCOMPLETE and self._overlap_destination is None:
                return self.pause(INCOMPLETE_VIDEO_MESSAGE)
            if (secondary or self._overlap_destination) and not self._next_after_overlap(screen):
                return self.pause(INCOMPLETE_VIDEO_MESSAGE)
            if not self.confirmable_dialogs(screen):
                return self.wait_for_confirmation(now)
            return Decision("Confermo il dialogo di Classroom.", Action.CONFIRM)
        self._confirmed = None
        self._confirmation_wait_since = None

        if self._overlap_destination is not None:
            if not self._next_after_overlap(screen):
                if screen.watched in (None, 100) and now < self._confirmation_deadline:
                    return Decision("Attendo che Classroom confermi la disponibilità del modulo successivo.")
                return self.pause(INCOMPLETE_VIDEO_MESSAGE)
            if self._completed_since is None:
                self._completed_since = now

        if screen.module is Module.VIDEO and self._completed_since is None:
            previously_completed = screen.watched == 100 and screen.next_url and not self._played
            if player is Player.ENDED or (previously_completed and player in (Player.PAUSED, Player.LOADING)):
                self._completed_since = now
            else:
                return self._follow_player(screen, player, now)

        if screen.module is Module.FILE:
            if not screen.handouts:
                if now - self._wait_since < self.NAVIGATION_TIMEOUT:
                    return Decision("Attendo i link alle dispense.")
                return self.pause("Il modulo file non mostra dispense scaricabili. Controlla la pagina.")
            if screen.handouts != self._saved_handouts:
                return Decision("Salvo le dispense del modulo.", Action.SAVE_HANDOUTS)
        if screen.next_is_assessment:
            return self._stop_for_assessment()
        if screen.next_url:
            return Decision("Apro il modulo successivo.", Action.NEXT)
        if screen.module is Module.FILE:
            return self.pause("La dispensa richiede un intervento prima di proseguire.")
        if self._completed_since is not None and now - self._completed_since >= self.COMPLETION_TIMEOUT:
            return self.pause("Classroom non ha abilitato Prossimo modulo. Controlla il completamento nel browser.")
        return Decision("Attendo che Classroom abiliti Prossimo modulo.")

    def _follow_player(self, screen: Screen, player: Player, now: float) -> Decision:
        if not screen.has_player or player is Player.LOADING:
            if now - self._wait_since >= self.PLAYER_TIMEOUT:
                return self.pause("Il player non risponde. Controlla la lezione nel browser.")
            return Decision("Attendo il player della lezione.")
        if player is Player.PLAYING:
            self._played = True
            self._resume_player = False
            self._clear_startup()
            self._wait_since = now
            return Decision("Video in riproduzione.")

        if self._pause_for_retry_since is not None:
            if now - self._pause_for_retry_since >= self.STARTUP_TIMEOUT:
                self._pause_for_retry_since = None
                return Decision("Il video è ancora fermo. Premi Pausa e Riproduci nel player.")
            if player is Player.PAUSED:
                return Decision("Riprovo ad avviare il video.", Action.PLAY)
            return Decision("Attendo la pausa del player per riprovare l’avvio.")

        if player is Player.STARTING:
            if self._startup_since is None:
                if self._played and not self._resume_player:
                    return Decision("Il tempo del video è fermo. Attendo che riprenda.")
                self._startup_since = now
            if now - self._startup_since < self.STARTUP_TIMEOUT:
                return Decision("Attendo che il tempo del video avanzi.")
            if not self._startup_retried:
                return Decision("Il tempo del video è fermo. Metto in pausa per riprovare.", Action.RESET_PLAYER)
            return Decision("Il video è ancora fermo. Premi Pausa e Riproduci nel player.")

        if self._startup_since is not None:
            return Decision("Se il video non parte, premi Riproduci nel player.")
        if self._played and not self._resume_player:
            return Decision("Video in pausa. Attendo un dialogo di Classroom o la ripresa dal player.")
        return Decision("Avvio la riproduzione.", Action.PLAY)

    def _next_after_overlap(self, screen: Screen) -> bool:
        return (
            screen.next_url is not None and screen.watched in (None, 100)
            and (self._overlap_destination is None or screen.next_url == self._overlap_destination)
        )

    def confirmable_dialogs(self, screen: Screen) -> tuple[Dialog, ...]:
        secondary = screen.secondary_dialog
        if (secondary is not None or self._overlap_destination is not None) and not self._next_after_overlap(screen):
            return ()

        candidates = []
        if screen.dialog in (Dialog.PRESENCE, Dialog.COMPLETION) and screen.dialog_can_confirm:
            candidates.append(screen.dialog)
        if secondary is not None and secondary.can_confirm:
            candidates.append(secondary.kind)
        if screen.dialog is Dialog.INCOMPLETE and screen.dialog_can_confirm and self._overlap_destination is not None:
            candidates.append(Dialog.INCOMPLETE)
        return tuple(candidates)

    def wait_for_confirmation(self, now: float) -> Decision:
        if self._confirmation_wait_since is None:
            self._confirmation_wait_since = now
        if now - self._confirmation_wait_since >= self.DIALOG_TIMEOUT:
            return self.pause("Il pulsante del dialogo non è cliccabile. Controllalo nel browser.")
        return Decision("Attendo che il pulsante del dialogo sia cliccabile.")

    def record_action(
        self, action: Action, screen: Screen, player: Player, now: float, *, confirmed_dialog: Dialog | None = None,
    ) -> None:
        """Registra il tentativo prima dell’invio, anche se il browser risponde tardi."""
        if action is Action.PLAY:
            self._startup_since = now
            self._pause_for_retry_since = None
            self._resume_player = False
        elif action is Action.RESET_PLAYER:
            self._startup_retried = True
            self._pause_for_retry_since = now
        elif action is Action.CONFIRM:
            self._confirmed = confirmed_dialog or screen.dialog
            if screen.secondary_dialog and screen.secondary_dialog.kind is Dialog.INCOMPLETE:
                self._overlap_destination = screen.next_url
            self._confirmation_wait_since = None
            self._confirmation_deadline = now + self.DIALOG_TIMEOUT
            if self._confirmed is Dialog.COMPLETION:
                self._completed_since = now
            elif self._confirmed is Dialog.PRESENCE:
                self._resume_player = self._played or player is Player.PLAYING
                self._clear_startup()
        elif action is Action.SAVE_HANDOUTS:
            self._saved_handouts = screen.handouts
        elif action is Action.NEXT and screen.next_url:
            self._pending_route = module_ids(screen.next_url)
            self._navigation_deadline = now + self.NAVIGATION_TIMEOUT
