from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest import SkipTest, TestCase, skipUnless
from unittest.mock import Mock, call

from fixture_samples import read_fixture

BASE = "https://classroom.conflavoro.it/user/user_subscriptions/100/play_courses/play_modules/"
CURRENT = BASE + "200"
NEXT = BASE + "201"


@skipUnless(find_spec("playwright"), "Playwright non è installato")
class DialogCommandTests(TestCase):
    def setUp(self):
        from ai_corsi_agent.browser import BrowserWorker
        from ai_corsi_agent.classroom import Dialog, Module, Screen

        self.worker = BrowserWorker(Path("unused"))
        self.screen = Screen(CURRENT, module=Module.VIDEO, dialog=Dialog.PRESENCE, dialog_can_confirm=True)
        self.worker._session.start(self.screen, monotonic())
        self.worker._inspect = Mock(return_value=self.screen)
        self.button = Mock()
        self.worker._dialog_button = Mock(return_value=self.button)
        self.page = SimpleNamespace(url=CURRENT)

    def test_times_out_during_readiness_check_and_retries_before_sending_one_click(self):
        from playwright.sync_api import TimeoutError

        from ai_corsi_agent.session import Action, Player

        self.button.click.side_effect = [TimeoutError("element is not stable"), None, None]
        self.worker._perform(self.page, self.screen, Player.PAUSED, Action.CONFIRM)
        self.assertEqual(self.worker._session.decide(self.screen, Player.PAUSED, monotonic()).action, Action.CONFIRM)

        self.worker._perform(self.page, self.screen, Player.PAUSED, Action.CONFIRM)
        self.assertIsNone(self.worker._session.decide(self.screen, Player.PAUSED, monotonic()).action)
        self.assertEqual(self.button.click.call_args_list, [
            call(trial=True, timeout=1_500), call(trial=True, timeout=1_500), call(timeout=3_000, no_wait_after=True),
        ])

    def test_does_not_repeat_click_with_an_unconfirmed_result(self):
        from playwright.sync_api import TimeoutError

        from ai_corsi_agent.session import Action, Player

        self.button.click.side_effect = [None, TimeoutError("click result not available")]
        self.worker._perform(self.page, self.screen, Player.PAUSED, Action.CONFIRM)
        self.assertIsNone(self.worker._session.decide(self.screen, Player.PAUSED, monotonic()).action)
        self.assertEqual(self.button.click.call_count, 2)

    def test_confirms_overlapping_dialogs_in_order_before_opening_next_module(self):
        from ai_corsi_agent.browser import BrowserWorker
        from ai_corsi_agent.classroom import Dialog
        from ai_corsi_agent.session import Action, Mode, Player

        presence = read_fixture(4, synthetic=True)
        completion = read_fixture(5, synthetic=True)
        closing = presence.replace("swal2-show", "swal2-hide")
        main = '<main><h2>Modulo video: Esempio</h2><a href="201" {}>Prossimo modulo</a></main>'
        locked = main.format('aria-disabled="true"')
        page = SimpleNamespace(url=CURRENT, content=Mock(return_value=locked + completion + presence))
        worker = BrowserWorker(Path("unused"))
        worker._session.start(worker._inspect(page), monotonic())
        presence_button, completion_button = Mock(), Mock()
        buttons = {Dialog.PRESENCE: presence_button, Dialog.COMPLETION: completion_button}
        worker._dialog_button = Mock(side_effect=lambda page, dialog: buttons[dialog])

        def step():
            screen = worker._inspect(page)
            decision = worker._session.decide(screen, Player.LOADING, monotonic())
            if decision.action is Action.CONFIRM:
                worker._perform(page, screen, Player.LOADING, decision.action)
            return decision.action

        self.assertEqual(step(), Action.CONFIRM)
        presence_button.click.assert_called_with(timeout=3_000, no_wait_after=True)
        completion_button.click.assert_not_called()
        self.assertIsNone(step())
        page.content.return_value = locked + completion + closing
        self.assertIsNone(step())
        page.content.return_value = locked + completion
        self.assertEqual(step(), Action.CONFIRM)
        completion_button.click.assert_called_with(timeout=3_000, no_wait_after=True)
        self.assertIsNone(step())
        page.content.return_value = locked
        self.assertIsNone(step())
        page.content.return_value = main.format("")
        self.assertEqual(step(), Action.NEXT)
        self.assertEqual(worker._session.mode, Mode.RUNNING)
        self.assertEqual(presence_button.click.call_count, 2)
        self.assertEqual(completion_button.click.call_count, 2)

    def test_handles_overlapping_missing_parts_and_completion_in_either_stacking_order(self):
        from playwright.sync_api import TimeoutError

        from ai_corsi_agent.browser import BrowserWorker
        from ai_corsi_agent.classroom import Dialog
        from ai_corsi_agent.session import Action, Mode, Player

        completion = read_fixture(5, synthetic=True)
        warning = (
            '<div class="dialog modal is-active" aria-modal="true">'
            '<h2 class="modal-card-title">Attenzione!!! Ci sono parti non viste.</h2>'
            '<div class="modal-card-body">Questo modulo deve essere visto per intero. '
            'Usa la sezione <strong>Mostra/Nascondi dati di tracciamento</strong> sotto il player.</div>'
            '<footer class="modal-card-foot"><button>Ho capito</button></footer></div>'
        )
        main = '<main><h2>Modulo video: Esempio</h2><a href="201">Prossimo modulo</a></main>'
        for completion_first in (True, False):
            with self.subTest(completion_first=completion_first):
                page = SimpleNamespace(url=CURRENT, content=Mock(return_value=main + completion + warning))
                worker = BrowserWorker(Path("unused"))
                screen = worker._inspect(page)
                self.assertEqual(screen.dialog, Dialog.COMPLETION)
                self.assertEqual(screen.secondary_dialog.kind, Dialog.INCOMPLETE)
                worker._session.start(screen, monotonic())
                completion_button, warning_button = Mock(), Mock()
                buttons = {Dialog.COMPLETION: completion_button, Dialog.INCOMPLETE: warning_button}
                worker._dialog_button = Mock(side_effect=lambda page, dialog: buttons[dialog])
                if not completion_first:
                    completion_button.click.side_effect = [TimeoutError("intercepts pointer events"), None, None]

                def step():
                    screen = worker._inspect(page)
                    decision = worker._session.decide(screen, Player.LOADING, monotonic())
                    if decision.action is Action.CONFIRM:
                        worker._perform(page, screen, Player.LOADING, decision.action)
                    return decision.action

                click = call(timeout=3_000, no_wait_after=True)
                self.assertEqual(step(), Action.CONFIRM)
                front, back = (completion_button, warning_button) if completion_first else (warning_button, completion_button)
                self.assertIn(click, front.click.call_args_list)
                self.assertNotIn(click, back.click.call_args_list)
                self.assertIsNone(step())
                page.content.return_value = main + (warning if completion_first else completion)
                self.assertEqual(step(), Action.CONFIRM)
                self.assertEqual(back.click.call_args_list.count(click), 1)
                self.assertIsNone(step())
                page.content.return_value = main
                self.assertEqual(step(), Action.NEXT)
                self.assertEqual(front.click.call_args_list.count(click), 1)
                self.assertEqual(worker._session.mode, Mode.RUNNING)


@skipUnless(find_spec("playwright"), "Playwright non è installato")
class PlayerCommandTests(TestCase):
    def setUp(self):
        from ai_corsi_agent.browser import BrowserWorker
        from ai_corsi_agent.classroom import Module, Screen

        self.worker = BrowserWorker(Path("unused"))
        self.screen = Screen(CURRENT, module=Module.VIDEO, has_player=True)
        self.worker._inspect = Mock(return_value=self.screen)
        self.frame = Mock(url="https://player.vimeo.com/video/1")
        self.video = self.frame.locator.return_value
        self.video.count.return_value = 1
        self.button = Mock()
        self.button.count.return_value = 1
        self.button.is_visible.return_value = True
        self.button.is_enabled.return_value = True
        self.frame.get_by_role.return_value.all.return_value = [self.button]
        self.page = SimpleNamespace(url=CURRENT, frames=[self.frame])

    def player_sample(self, seconds, *, paused):
        self.video.evaluate.return_value = {
            "seconds": seconds, "paused": paused, "ended": False, "seeking": False, "readiness": 3,
        }

    def test_prefers_player_button_for_start_and_retry(self):
        from ai_corsi_agent.session import Action, Player

        self.player_sample(10, paused=True)
        self.worker._perform(self.page, self.screen, Player.PAUSED, Action.PLAY)
        self.assertTrue(self.frame.get_by_role.call_args.kwargs["name"].fullmatch("Play"))
        self.button.click.assert_called_once()

        self.button.click.reset_mock()
        self.player_sample(10, paused=False)
        self.worker._perform(self.page, self.screen, Player.STARTING, Action.RESET_PLAYER)
        self.assertTrue(self.frame.get_by_role.call_args.kwargs["name"].fullmatch("Pausa"))
        self.button.click.assert_called_once()

    def test_skips_pending_retry_if_video_starts_before_action(self):
        from ai_corsi_agent.session import Action, Player

        self.player_sample(10, paused=False)
        self.assertEqual(self.worker._read_player(self.page), Player.STARTING)
        self.player_sample(10.3, paused=False)
        self.worker._perform(self.page, self.screen, Player.STARTING, Action.RESET_PLAYER)
        self.button.click.assert_not_called()


@skipUnless(find_spec("playwright"), "Playwright non è installato")
class HandoutCommandTests(TestCase):
    def test_saves_current_module_or_pauses_on_download_failure(self):
        from ai_corsi_agent.browser import BrowserWorker
        from ai_corsi_agent.classroom import Module, Screen
        from ai_corsi_agent.session import Action, Mode, Player

        handout = "https://classroom.conflavoro.it/storage/file_modules/dispensa.pdf"
        screen = Screen(CURRENT, module=Module.FILE, next_url=NEXT, handouts=(handout,))
        for ok in (True, False):
            with self.subTest(ok=ok), TemporaryDirectory() as temporary:
                root = Path(temporary)
                worker = BrowserWorker(root / "browser", root / "dispense")
                worker._session.start(screen, 0)
                worker._inspect = Mock(return_value=screen)
                api = Mock()
                result = api.get.return_value
                result.ok = ok
                result.status = 200 if ok else 403
                result.headers = {"content-type": "application/pdf"}
                result.body.return_value = b"%PDF-1.6\n"
                page = SimpleNamespace(url=CURRENT, request=api)

                worker._perform(page, screen, Player.LOADING, Action.SAVE_HANDOUTS)
                files = list((root / "dispense" / "corso-100" / "modulo-200").glob("*.pdf"))
                if ok:
                    self.assertEqual(len(files), 1)
                    self.assertEqual(worker._session.decide(screen, Player.LOADING, 1).action, Action.NEXT)
                else:
                    self.assertFalse(files)
                    self.assertEqual(worker._session.mode, Mode.PAUSED)
                    self.assertIsNone(worker._session.decide(screen, Player.LOADING, 1).action)


@skipUnless(find_spec("playwright"), "Playwright non è installato")
class BrowserTests(TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import Error, sync_playwright

        playwright = cls.enterClassContext(sync_playwright())
        try:
            cls.browser = playwright.chromium.launch()
        except Error as error:
            if any(reason in str(error) for reason in (
                "Executable doesn't exist",
                "Host system is missing dependencies",
                "error while loading shared libraries",
            )):
                raise SkipTest("Chromium di Playwright o le sue librerie di sistema non sono installati") from error
            raise
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        from ai_corsi_agent.browser import BrowserWorker

        self.worker = BrowserWorker(Path("unused"))
        context = self.browser.new_context(service_workers="block")
        self.addCleanup(context.close)
        self.page = context.new_page()
        self.responses = {}

        def serve(route):
            if route.request.url in self.responses:
                route.fulfill(
                    status=200,
                    content_type="text/html; charset=utf-8",
                    body=self.responses[route.request.url],
                )
            else:
                route.abort()

        context.route("**/*", serve)

    def test_confirms_only_the_button_in_the_presence_dialog(self):
        from ai_corsi_agent.classroom import Module
        from ai_corsi_agent.session import Action, Player

        fragment = read_fixture(4)
        self.responses[CURRENT] = (
            '<main aria-hidden="true"><h2>Modulo video: Esempio</h2>'
            '<button onclick="document.body.dataset.unrelated = 1">OK</button>'
            f"</main>{fragment}"
            '<script>document.querySelector(".swal2-confirm").onclick = '
            '() => document.querySelector(".swal2-popup").remove();</script>'
        )
        self.page.goto(CURRENT)
        screen = self.worker._inspect(self.page)
        self.assertEqual(screen.module, Module.VIDEO)
        self.worker._perform(self.page, screen, Player.PAUSED, Action.CONFIRM)
        self.assertEqual(self.page.locator(".swal2-popup").count(), 0)
        self.assertIsNone(self.page.locator("body").get_attribute("data-unrelated"))

    def test_reads_next_destination_and_revalidates_a_changed_link(self):
        from ai_corsi_agent.session import Action, Player

        self.responses[CURRENT] = '<main><h2>Modulo file: Dispensa</h2><a href="201">Prossimo modulo</a></main>'
        self.responses[NEXT] = "<main><h2>Modulo test: Valutazione</h2></main>"
        self.page.goto(CURRENT)
        screen = self.worker._inspect(self.page)
        self.page.locator("a").evaluate("link => link.setAttribute('aria-disabled', 'true')")
        self.worker._perform(self.page, screen, Player.LOADING, Action.NEXT)
        self.assertEqual(self.page.url, CURRENT)
        self.page.locator("a").evaluate("link => link.removeAttribute('aria-disabled')")
        self.worker._perform(self.page, screen, Player.LOADING, Action.NEXT)
        self.page.wait_for_url(NEXT)

    def test_fills_only_empty_radios_and_never_uses_submit(self):
        from ai_corsi_agent.assessment import AssessmentError

        fixture = Path(__file__).with_name("fixtures") / "assessment.html"
        self.responses[CURRENT] = fixture.read_text(encoding="utf-8")
        self.page.goto(CURRENT)
        snapshot = self.worker._assessment_snapshot(self.page)
        self.page.locator("#report-b").check()
        self.page.locator("form").evaluate(
            "form => form.addEventListener('submit', event => { event.preventDefault(); form.dataset.sent = 'yes'; })"
        )
        self.assertEqual(self.worker._fill_answers(self.page, snapshot, ((1, 1), (2, 1))), 1)
        self.assertTrue(self.page.locator("#inspect-b").is_checked())
        self.assertTrue(self.page.locator("#report-b").is_checked())
        self.assertIsNone(self.page.locator("form").get_attribute("data-sent"))

        self.page.reload()
        with self.assertRaises(AssessmentError):
            self.worker._fill_answers(self.page, snapshot, ((1, 1),))
        self.assertFalse(self.page.locator("#inspect-b").is_checked())
