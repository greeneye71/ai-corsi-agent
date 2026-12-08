"""Controllo di Chromium in un thread dedicato."""

import json
import logging
import re
from concurrent.futures import Future
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import urljoin

from playwright.sync_api import BrowserContext, Error as BrowserError
from playwright.sync_api import Frame, Locator, Page, sync_playwright

from .assessment import Assessment, AssessmentError, read_questions
from .classroom import (
    CLASSROOM_URL,
    COMPLETION_MESSAGE,
    COMPLETION_SELECTOR,
    COMPLETION_TITLE,
    INCOMPLETE_MESSAGE,
    INCOMPLETE_TITLE,
    NEXT_MODULE,
    PRESENCE_MESSAGE,
    PRESENCE_SELECTOR,
    PRESENCE_TITLE,
    Dialog,
    DialogState,
    Module,
    Screen,
    is_vimeo_player,
    module_ids,
    read_screen,
)
from .handouts import HandoutError, save_handout
from .session import Action, MANUAL_PAUSE_MESSAGE, Mode, PlaybackClock, Player, Session

logger = logging.getLogger(__name__)
_PLAY_BUTTON = re.compile(r"^(?:play|riproduci|avvia)(?: (?:il )?video)?(?:\s*\([^)]*\))?$", re.I)
_PAUSE_BUTTON = re.compile(r"^(?:pause|pausa|metti in pausa)(?: (?:il )?video)?(?:\s*\([^)]*\))?$", re.I)
_CLICK_READINESS = {
    "intercepts pointer events": "un altro elemento intercetta il clic",
    "element is not stable": "pulsante in movimento",
    "element is not visible": "pulsante non visibile",
    "element is not enabled": "pulsante disabilitato",
    "strict mode violation": "più pulsanti corrispondenti",
    "detached": "pulsante rimosso o ricreato",
}
_FILL_RADIOS = r"""({url, documentTime, choices}) => {
    if (location.href !== url || performance.timeOrigin !== documentTime) return null;
    const radios = choices.map(({id}) => document.getElementById(id));
    const form = radios[0]?.form;
    if (!form || !form.closest('main') || form.method !== 'post') return null;
    const destination = new URL(form.action);
    if (destination.origin !== location.origin ||
        destination.pathname.replace(/\/$/, '') !== location.pathname.replace(/\/$/, '')) return null;
    if (radios.some((radio, i) => !radio?.matches('input[type="radio"]') ||
        radio.form !== form || radio.matches(':disabled') || radio.closest('[hidden], [aria-hidden=true]') ||
        !radio.getClientRects().length ||
        radio.name !== choices[i].group || radio.value !== choices[i].value)) return null;

    const answered = new Set(Array.from(form.elements).filter(input =>
        input.type === 'radio' && input.checked).map(input => input.name));
    let filled = 0;
    for (const radio of radios) {
        if (!answered.has(radio.name)) {
            radio.checked = true;
            filled++;
        }
    }
    return filled;
}"""


def _click_failure_reason(error: BrowserError) -> str:
    detail = str(error)
    return next((label for phrase, label in _CLICK_READINESS.items() if phrase in detail), type(error).__name__)


class Command(StrEnum):
    START = "avvia"
    PAUSE = "pausa"
    RESUME = "riprendi"
    STOP = "ferma"
    CLOSE = "chiudi"


@dataclass(frozen=True)
class Status:
    mode: Mode
    message: str
    title: str = ""
    watched: int | None = None
    browser_open: bool = False
    assessment_open: bool = False


@dataclass(frozen=True)
class _ReadAssessment:
    result: Future[Assessment]


@dataclass(frozen=True)
class _FillAssessment:
    assessment: Assessment
    answers: tuple[tuple[int, int], ...]
    result: Future[int]


class BrowserWorker:
    def __init__(self, profile: Path, handouts_directory: Path | None = None) -> None:
        self.profile = profile
        self._handouts_directory = handouts_directory or profile.parent / "dispense"
        self.updates: Queue[Status] = Queue()
        self._commands: Queue[Command | _ReadAssessment | _FillAssessment] = Queue()
        self._suspended = Event()
        self._command_lock = Lock()
        self._session = Session()
        self._last_status: Status | None = None
        self._last_view: tuple[Module, bool, Dialog | None, bool, bool, int, int, DialogState | None] | None = None
        self._last_player: Player | None = None
        self._player_source: tuple[str, Frame] | None = None
        self._playback_clock = PlaybackClock()
        self._last_html = ""
        self._screen = Screen("")
        self.thread = Thread(target=self._run, name="Classroom browser", daemon=True)

    def send(self, command: Command) -> None:
        with self._command_lock:
            if command in (Command.PAUSE, Command.STOP, Command.CLOSE):
                self._suspended.set()
            self._commands.put(command)

    def _allow_actions(self) -> None:
        with self._command_lock:
            if self._commands.empty():
                self._suspended.clear()

    def read_assessment(self) -> Future[Assessment]:
        result: Future[Assessment] = Future()
        self._commands.put(_ReadAssessment(result))
        return result

    def fill_assessment(self, assessment: Assessment, answers: tuple[tuple[int, int], ...]) -> Future[int]:
        result: Future[int] = Future()
        self._commands.put(_FillAssessment(assessment, answers, result))
        return result

    def _publish(self, message: str, browser_open: bool = True) -> None:
        status = Status(
            self._session.mode, message, self._screen.title, self._screen.watched,
            browser_open, browser_open and self._screen.module is Module.ASSESSMENT,
        )
        if status != self._last_status:
            if browser_open and (
                self._last_status is None
                or (status.mode, status.message) != (self._last_status.mode, self._last_status.message)
            ):
                logger.info("stato=%s messaggio=%s", status.mode, status.message)
                if status.mode is Mode.PAUSED and status.message != MANUAL_PAUSE_MESSAGE:
                    self._log_block(status.message)
            self.updates.put(status)
            self._last_status = status

    def _log_block(self, reason: str) -> None:
        screen = self._screen
        logger.warning(
            "Blocco automazione motivo=%s modulo=%s player=%s dialoghi=%d prossimo=%s dispense=%d avanzamento=%s",
            reason, screen.module, self._last_player, screen.dialog_count, bool(screen.next_url), len(screen.handouts),
            screen.watched,
        )
        for dialog in screen.dialog_details:
            logger.warning("Dettaglio avviso %s", json.dumps(asdict(dialog), ensure_ascii=False))

    def _run(self) -> None:
        logger.info("Apertura browser")
        self._publish("Apertura di Chromium…", browser_open=False)
        try:
            self.profile.mkdir(mode=0o700, parents=True, exist_ok=True)
            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    str(self.profile), headless=False, timeout=20_000,
                )
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    try:
                        page.goto(CLASSROOM_URL, wait_until="domcontentloaded", timeout=12_000)
                    except BrowserError as error:
                        logger.warning("Navigazione iniziale non completata tipo=%s", type(error).__name__)
                        self._session.message = "Apertura di Classroom in attesa. Controlla la scheda nel browser."
                    self._publish(self._session.message)
                    self._observe(page, context)
                finally:
                    context.close()
        except (OSError, BrowserError) as error:
            logger.warning("Chiusura o errore del browser tipo=%s", type(error).__name__)
            message = str(error)
            if "Executable doesn't exist" in message:
                message = "Chromium di Playwright non è installato. Esegui python -m playwright install chromium."
            else:
                detail = message.splitlines()[0] if message else "Controlla l’installazione."
                message = f"Apertura del browser non riuscita. {detail}"
            self._session.stop()
            self._publish(message, browser_open=False)

    def _observe(self, page: Page, context: BrowserContext) -> None:
        read_failed_since: float | None = None
        while True:
            try:
                command = self._commands.get(timeout=0.35)
            except Empty:
                command = None

            if isinstance(command, (_ReadAssessment, _FillAssessment)):
                self._handle_assessment(page, command)
                continue
            if command is not None:
                logger.info("comando=%s", command)
            if command is Command.CLOSE:
                return
            if command is Command.STOP:
                self._session.stop()
            if command is Command.PAUSE and self._session.mode is Mode.RUNNING:
                self._session.pause()

            if command is Command.START and self._session.mode not in (Mode.RUNNING, Mode.PAUSED):
                modules = [tab for tab in context.pages if module_ids(tab.url)]
                if page not in modules and len(modules) == 1:
                    page = modules[0]
                if page not in modules and len(modules) > 1:
                    self._publish("Lascia aperta una sola scheda con il corso da seguire.")
                    continue

            if page.is_closed():
                self._screen = Screen("")
                if self._session.mode is Mode.RUNNING:
                    self._session.pause("La scheda del corso è stata chiusa.")
                if not context.pages:
                    self._session.stop()
                    self._publish("Browser chiuso. Puoi riaprirlo dal pannello.", browser_open=False)
                    return
                self._publish(self._session.message)
                continue

            try:
                screen = self._inspect(page)
                now = monotonic()
                if command is Command.START and self._session.mode not in (Mode.RUNNING, Mode.PAUSED):
                    self._allow_actions()
                    self._session.start(screen, now)
                elif command is Command.RESUME:
                    self._allow_actions()
                    self._session.resume(screen, now)

                if self._session.mode is not Mode.RUNNING or self._suspended.is_set():
                    read_failed_since = None
                    self._publish(self._session.message)
                    continue

                player = Player.LOADING
                if screen.module is Module.VIDEO and screen.has_player and screen.dialog is None:
                    player = self._read_player(page)
                decision = self._session.decide(screen, player, monotonic())
                self._publish(decision.message)
                if decision.action and not self._suspended.is_set():
                    self._perform(page, screen, player, decision.action)
                read_failed_since = None
            except BrowserError as error:
                if self._session.mode is Mode.RUNNING:
                    now = monotonic()
                    if read_failed_since is None:
                        read_failed_since = now
                        logger.warning("Lettura della pagina in attesa tipo=%s", type(error).__name__)
                    if now - read_failed_since >= Session.NAVIGATION_TIMEOUT:
                        self._session.pause("La pagina non risponde. Controlla il browser e premi Riprendi.")
                        self._publish(self._session.message)
                    else:
                        self._publish("Attendo che la pagina si stabilizzi.")

    def _handle_assessment(self, page: Page, command: _ReadAssessment | _FillAssessment) -> None:
        if not command.result.set_running_or_notify_cancel():
            return
        try:
            if page.is_closed():
                raise AssessmentError("La scheda del test è stata chiusa.")
            if isinstance(command, _ReadAssessment):
                command.result.set_result(self._assessment_snapshot(page))
            else:
                command.result.set_result(self._fill_answers(page, command.assessment, command.answers))
        except AssessmentError as error:
            command.result.set_exception(error)
        except BrowserError:
            command.result.set_exception(AssessmentError("La pagina del test è cambiata. Riapri l’analisi."))

    def _assessment_snapshot(self, page: Page) -> Assessment:
        screen = self._inspect(page)
        if screen.module is not Module.ASSESSMENT or module_ids(screen.url) is None:
            raise AssessmentError("Apri la pagina delle domande del test in Classroom.")
        if screen.dialog is not None:
            raise AssessmentError("Chiudi l’avviso di Classroom prima di usare l’assistente del test.")
        document = page.evaluate("performance.timeOrigin")
        questions = read_questions(self._last_html)
        if page.url != screen.url:
            raise AssessmentError("La pagina del test è cambiata. Riapri l’analisi.")
        return Assessment(screen.url, document, questions)

    def _fill_answers(self, page: Page, assessment: Assessment, answers: tuple[tuple[int, int], ...]) -> int:
        if self._assessment_snapshot(page) != assessment:
            raise AssessmentError("Le domande o la pagina sono cambiate. Riapri l’analisi.")
        choices = []
        seen = set()
        for number, option in answers:
            if not 1 <= number <= len(assessment.questions) or number in seen:
                raise AssessmentError("La selezione delle domande non è più valida.")
            question = assessment.questions[number - 1]
            if not 1 <= option <= len(question.choices):
                raise AssessmentError("La selezione delle risposte non è più valida.")
            choice = question.choices[option - 1]
            choices.append({"id": choice.element_id, "group": question.group, "value": choice.value})
            seen.add(number)
        if not choices:
            return 0
        filled = page.evaluate(_FILL_RADIOS, {
            "url": assessment.url, "documentTime": assessment.document, "choices": choices,
        })
        if filled is None:
            raise AssessmentError("I campi del test sono cambiati. Riapri l’analisi.")
        logger.info("Test compilazione assistita selezionate=%d compilate=%d", len(choices), filled)
        return filled

    def _inspect(self, page: Page) -> Screen:
        url = page.url
        html = page.content()
        if page.url != url:
            raise BrowserError("Navigazione in corso")
        if html != self._last_html or url != self._screen.url:
            self._screen = read_screen(html, url)
            self._last_html = html
            screen = self._screen
            view = (
                screen.module, screen.has_player, screen.dialog, screen.dialog_can_confirm,
                bool(screen.next_url), len(screen.handouts), screen.dialog_count, screen.secondary_dialog,
            )
            if view != self._last_view:
                logger.info(
                    "schermata modulo=%s vimeo=%s dialogo=%s confermabile=%s prossimo=%s dispense=%s dialoghi=%d",
                    *view[:-1],
                )
                if screen.secondary_dialog:
                    logger.info(
                        "Dialogo sovrapposto tipo=%s confermabile=%s avanzamento=%s",
                        screen.secondary_dialog.kind, screen.secondary_dialog.can_confirm, screen.watched,
                    )
                self._last_view = view
        return self._screen

    @staticmethod
    def _player_frame(page: Page) -> Frame | None:
        frames = [frame for frame in page.frames if is_vimeo_player(frame.url)]
        return frames[0] if len(frames) == 1 else None

    def _read_player(self, page: Page, frame: Frame | None = None) -> Player:
        frame = frame if frame is not None else self._player_frame(page)
        video = frame.locator("video") if frame is not None else None
        if video is None or video.count() != 1:
            if self._last_player is not Player.LOADING:
                logger.info("player=%s", Player.LOADING)
                self._last_player = Player.LOADING
            self._player_source = None
            return Player.LOADING
        source = (page.url, frame)
        if source != self._player_source:
            self._player_source = source
            self._playback_clock = PlaybackClock()
        sample = video.evaluate(
            "video => ({seconds: video.currentTime, paused: video.paused, ended: video.ended, "
            "seeking: video.seeking, readiness: video.readyState})",
            timeout=600,
        )
        player = self._playback_clock.observe(
            sample["seconds"],
            paused=sample["paused"],
            ended=sample["ended"],
            seeking=sample["seeking"],
            now=monotonic(),
        )
        if player is not self._last_player:
            logger.info("player=%s posizione=%.2f readyState=%s", player, sample["seconds"], sample["readiness"])
            self._last_player = player
        return player

    @staticmethod
    def _player_button(frame: Frame, action: Action) -> Locator | None:
        label = _PAUSE_BUTTON if action is Action.RESET_PLAYER else _PLAY_BUTTON
        for button in frame.get_by_role("button", name=label).all():
            if button.is_visible() and button.is_enabled(timeout=600):
                return button
        return None

    @staticmethod
    def _request_media_action(video: Locator, action: Action) -> str:
        return video.evaluate(
            """(video, pause) => {
                if (video.ended) return 'terminato';
                if (pause) {
                    if (!video.paused) video.pause();
                    return 'pausa richiesta';
                }
                if (!video.paused) return 'avvio già richiesto';
                return Promise.race([
                    video.play().then(() => 'riproduzione richiesta', (error) =>
                        error.name === 'NotAllowedError' ? 'autoplay bloccato' : 'riproduzione rifiutata'),
                    new Promise(resolve => setTimeout(() => resolve('riproduzione in attesa'), 450)),
                ]);
            }""",
            action is Action.RESET_PLAYER,
            timeout=600,
        )

    @staticmethod
    def _dialog_button(page: Page, dialog: Dialog) -> Locator:
        if dialog is Dialog.INCOMPLETE:
            title = page.get_by_text(INCOMPLETE_TITLE, exact=True)
            body = page.locator(".modal-card-body").filter(has_text=INCOMPLETE_MESSAGE)
            box = page.locator(".modal.is-active").filter(has=title).filter(has=body)
            return box.get_by_role("button", name="Ho capito", exact=True)
        if dialog is Dialog.PRESENCE:
            selector, title, message = PRESENCE_SELECTOR, PRESENCE_TITLE, PRESENCE_MESSAGE
        else:
            selector, title, message = COMPLETION_SELECTOR, COMPLETION_TITLE, COMPLETION_MESSAGE
        box = page.locator(selector).filter(has=page.get_by_text(title, exact=True))
        box = box.filter(has=page.get_by_text(message, exact=True))
        return box.get_by_role("button", name="OK", exact=True)

    def _confirm_dialog(self, page: Page, screen: Screen, player: Player) -> None:
        candidates = self._session.confirmable_dialogs(screen)
        if not candidates:
            return
        for dialog in candidates:
            button = self._dialog_button(page, dialog)
            try:
                button.click(trial=True, timeout=1_500)
            except BrowserError as error:
                logger.info("Conferma da attendere dialogo=%s motivo=%s", dialog, _click_failure_reason(error))
                continue
            break
        else:
            decision = self._session.wait_for_confirmation(monotonic())
            self._publish(decision.message)
            return

        if self._inspect(page) != screen or self._suspended.is_set() or page.url != screen.url:
            return
        self._session.record_action(Action.CONFIRM, screen, player, monotonic(), confirmed_dialog=dialog)
        logger.info("azione=%s dialogo=%s", Action.CONFIRM, dialog)
        try:
            button.click(timeout=3_000, no_wait_after=True)
            logger.info("Azione inviata azione=%s comando=pulsante", Action.CONFIRM)
        except BrowserError as error:
            logger.warning("Esito del clic non confermato dialogo=%s motivo=%s", dialog, _click_failure_reason(error))
            self._publish("Attendo la chiusura del dialogo dopo il tentativo di conferma.")

    def _perform(self, page: Page, expected: Screen, player: Player, action: Action) -> None:
        current = self._inspect(page)
        if current != expected or self._suspended.is_set():
            return
        if action is Action.SAVE_HANDOUTS:
            self._save_handouts(page, current)
            return
        if action is Action.CONFIRM:
            self._confirm_dialog(page, current, player)
            return
        button = video = None
        if action is Action.NEXT:
            button = page.get_by_role("link", name=NEXT_MODULE, exact=True)
            if button.count() != 1:
                logger.warning("Link Prossimo modulo assente o ambiguo")
                self._session.pause("Controlla il link Prossimo modulo nel browser.")
                return
            href = button.get_attribute("href", timeout=600)
            try:
                destination = urljoin(current.url, href) if href else None
            except ValueError:
                return
            if not destination or destination != current.next_url:
                return
        elif action in (Action.PLAY, Action.RESET_PLAYER):
            frame = self._player_frame(page)
            if frame is None:
                return
            expected_player = Player.PAUSED if action is Action.PLAY else Player.STARTING
            if self._read_player(page, frame) is not expected_player:
                return
            button = self._player_button(frame, action)
            if button is None:
                video = frame.locator("video")

        if button is not None:
            count = button.count()
            is_visible = count == 1 and button.is_visible()
            is_enabled = button.is_enabled(timeout=600) if is_visible else None
            if not is_enabled:
                logger.warning(
                    "Controllo non disponibile azione=%s dialogo=%s corrispondenze=%d visibile=%s abilitato=%s",
                    action, current.dialog, count, is_visible, is_enabled,
                )
                self._session.pause("Il controllo non è disponibile. Verifica la pagina nel browser.")
                return
        if video is None and button is None:
            return
        if self._suspended.is_set() or page.url != current.url:
            return

        self._session.record_action(action, current, player, monotonic())
        logger.info("azione=%s dialogo=%s", action, current.dialog)
        try:
            if button is not None:
                button.click(timeout=1_000)
                logger.info("Azione inviata azione=%s comando=pulsante", action)
            elif video is not None:
                result = self._request_media_action(video, action)
                logger.info("Esito comando media azione=%s esito=%s", action, result)
        except BrowserError as error:
            logger.warning("Azione in attesa azione=%s tipo=%s", action, type(error).__name__)
            self._publish("Attendo una risposta di Classroom prima di proseguire.")

    def _save_handouts(self, page: Page, screen: Screen) -> None:
        route = module_ids(screen.url)
        if route is None or screen.module is not Module.FILE or not screen.handouts or screen.dialog is not None:
            return
        course, module = route
        folder = self._handouts_directory / f"corso-{course}" / f"modulo-{module}"
        try:
            saved = 0
            for url in screen.handouts:
                if self._suspended.is_set() or page.url != screen.url:
                    return
                saved += save_handout(page.request, url, folder)
        except (HandoutError, OSError, BrowserError) as error:
            reason = str(error) if isinstance(error, HandoutError) else type(error).__name__
            logger.warning("Dispense in attesa motivo=%s", reason)
            self._session.pause("Salvataggio delle dispense non riuscito. Controlla il modulo, poi premi Riprendi.")
            self._publish(self._session.message)
            return
        self._session.record_action(Action.SAVE_HANDOUTS, screen, Player.LOADING, monotonic())
        logger.info("Dispense presenti=%s nuovi file=%s", len(screen.handouts), saved)
        self._publish("Dispense salvate nella cartella locale." if saved else "Dispense già presenti nella cartella locale.")
