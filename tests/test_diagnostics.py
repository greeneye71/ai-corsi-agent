import logging
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless

from ai_corsi_agent.diagnostics import diagnostic_log


class DiagnosticsTests(TestCase):
    def test_writes_child_logger_to_local_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "logs" / "diagnostica.log"
            with diagnostic_log(path):
                logging.getLogger("ai_corsi_agent.browser").info("comando=avvia")
            contents = path.read_text(encoding="utf-8")
            self.assertIn("Avvio applicazione", contents)
            self.assertIn("comando=avvia", contents)
            self.assertIn("Chiusura applicazione", contents)

    @skipUnless(find_spec("playwright"), "Playwright non è installato")
    def test_does_not_log_page_title_or_url(self):
        from ai_corsi_agent.browser import BrowserWorker

        with TemporaryDirectory() as directory:
            path = Path(directory) / "diagnostica.log"
            page = SimpleNamespace(
                url="https://classroom.conflavoro.it/user/user_subscriptions/100/play_courses/play_modules/200",
                content=lambda: "<main><h2>Modulo video: Titolo riservato</h2></main>",
            )
            with diagnostic_log(path):
                worker = BrowserWorker(Path(directory) / "unused")
                worker._inspect(page)
                worker._publish("Attendo il player della lezione.")
            contents = path.read_text(encoding="utf-8")
            self.assertIn("schermata modulo=video", contents)
            self.assertNotIn("Titolo riservato", contents)
            self.assertNotIn(page.url, contents)

    @skipUnless(find_spec("playwright"), "Playwright non è installato")
    def test_blocks_log_visible_dialogs_without_sensitive_text_or_inputs(self):
        from ai_corsi_agent.browser import BrowserWorker
        from ai_corsi_agent.session import Player

        html = """
        <main><h2>Modulo video: Esempio</h2></main>
        <div class="modal is-active"><h3>Accesso scaduto</h3>
          <div class="modal-card-body">Accedi di nuovo tramite https://example.com/hidden-path.
            Scrivi a privato@example.com. Bearer tokensegreto.
            <div hidden>testo nascosto</div><textarea>valore textarea</textarea>
            <div contenteditable>valore editor</div><input value="valore input">
          </div>
          <button>Accedi</button><button style="display: none">Pulsante nascosto</button>
        </div>
        <dialog open aria-labelledby="secondo-titolo" aria-describedby="secondo-messaggio">
          <h3 id="secondo-titolo">Secondo avviso</h3><div id="secondo-messaggio">Intervento richiesto</div>
          <button disabled>Riprova</button>
        </dialog>
        """
        page = SimpleNamespace(
            url="https://classroom.conflavoro.it/user/user_subscriptions/100/play_courses/play_modules/200",
            content=lambda: html,
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "diagnostica.log"
            with diagnostic_log(path):
                worker = BrowserWorker(Path(directory) / "unused")
                screen = worker._inspect(page)
                worker._session.start(screen, 0)
                decision = worker._session.decide(screen, Player.PAUSED, 1)
                worker._publish(decision.message)
                worker._publish(decision.message)

            contents = path.read_text(encoding="utf-8")
            self.assertEqual(contents.count("Blocco automazione"), 1)
            self.assertIn("dialoghi=2", contents)
            self.assertIn('"titolo": "Accesso scaduto"', contents)
            self.assertIn('"titolo": "Secondo avviso"', contents)
            self.assertIn('"nome": "Riprova", "abilitato": false', contents)
            for text in (
                "hidden-path", "privato@example.com", "tokensegreto", "testo nascosto",
                "valore textarea", "valore editor", "valore input", "Pulsante nascosto",
            ):
                self.assertNotIn(text, contents)

    @skipUnless(find_spec("playwright"), "Playwright non è installato")
    def test_manual_pause_is_not_logged_as_a_block(self):
        from ai_corsi_agent.browser import BrowserWorker

        with TemporaryDirectory() as directory:
            path = Path(directory) / "diagnostica.log"
            with diagnostic_log(path):
                worker = BrowserWorker(Path(directory) / "unused")
                worker._publish(worker._session.pause().message)
            contents = path.read_text(encoding="utf-8")
            self.assertIn("Automazione in pausa", contents)
            self.assertNotIn("Blocco automazione", contents)
