from unittest import TestCase

from ai_corsi_agent.classroom import Dialog, Module, module_ids, read_screen
from fixture_samples import read_fixture

MODULE_URL = "https://classroom.conflavoro.it/user/user_subscriptions/9000/play_courses/play_modules/9001"


def saved(number: int, url: str = "https://classroom.conflavoro.it/"):
    return read_screen(read_fixture(number), url)


class ClassroomTests(TestCase):
    def test_video_with_progress_and_disabled_next(self):
        for number in (1, 2):
            with self.subTest(number=number):
                screen = saved(number)
                self.assertEqual(screen.module, Module.VIDEO)
                self.assertTrue(screen.has_player)
                self.assertEqual(screen.watched, 28)
                self.assertIsNone(screen.next_url)

    def test_completed_video_and_unlocked_fragment_have_distinct_destinations(self):
        video, fragment = saved(3), saved(6)
        self.assertEqual(video.watched, 100)
        self.assertIsNotNone(module_ids(video.next_url))
        self.assertIsNotNone(module_ids(fragment.next_url))
        self.assertNotEqual(video.next_url, fragment.next_url)

    def test_identifies_each_dialog_by_context(self):
        self.assertEqual(saved(4).dialog, Dialog.PRESENCE)
        self.assertTrue(saved(4).dialog_can_confirm)
        self.assertEqual(saved(5).dialog, Dialog.COMPLETION)
        self.assertTrue(saved(5).dialog_can_confirm)

    def test_reads_module_type_under_modal_without_enabling_background_link(self):
        popup = read_fixture(4)
        page = (
            '<div aria-hidden="true"><main><h2>Modulo video: Esempio</h2>'
            '<a href="9002">Prossimo modulo</a></main></div>' + popup
        )
        screen = read_screen(page, MODULE_URL)
        self.assertEqual(screen.module, Module.VIDEO)
        self.assertEqual(screen.dialog, Dialog.PRESENCE)
        self.assertTrue(screen.dialog_can_confirm)
        self.assertIsNone(screen.next_url)

        assessment = read_screen(page.replace("Modulo video:", "Modulo test:"), MODULE_URL)
        self.assertEqual(assessment.module, Module.ASSESSMENT)

    def test_mismatched_dialog_requires_attention(self):
        page = read_fixture(4).replace("Controllo presenza", "Notifica")
        screen = read_screen(page, MODULE_URL)
        self.assertEqual(screen.dialog, Dialog.UNKNOWN)
        self.assertFalse(screen.dialog_can_confirm)

    def test_only_the_known_pair_can_be_handled_as_overlapping_dialogs(self):
        presence = read_fixture(4, synthetic=True)
        completion = read_fixture(5, synthetic=True)
        warning = completion.replace("Bene!", "Attenzione!!! Ci sono parti non viste.")
        for html in (presence + completion, completion + presence):
            with self.subTest(html=html):
                screen = read_screen(html, MODULE_URL)
                self.assertEqual(screen.dialog_count, 2)
                self.assertEqual(screen.dialog, Dialog.PRESENCE)
                self.assertTrue(screen.dialog_can_confirm)

        for html in (presence + warning, completion + warning, presence + presence, presence + completion + warning):
            with self.subTest(html=html):
                screen = read_screen(html, MODULE_URL)
                self.assertEqual(screen.dialog, Dialog.UNKNOWN)
                self.assertFalse(screen.dialog_can_confirm)

        closing = read_screen(presence.replace("swal2-show", "swal2-hide") + completion, MODULE_URL)
        self.assertEqual(closing.dialog, Dialog.TRANSITION)
        self.assertFalse(closing.dialog_can_confirm)

    def test_identifies_presence_dialog_during_close_animation(self):
        page = read_fixture(4).replace("swal2-show", "swal2-hide")
        screen = read_screen(page, MODULE_URL)
        self.assertEqual(screen.dialog, Dialog.TRANSITION)
        self.assertFalse(screen.dialog_can_confirm)

    def test_recognizes_dispensation_without_searching_for_player(self):
        screen = saved(7)
        self.assertEqual(screen.module, Module.FILE)
        self.assertTrue(screen.title)
        self.assertFalse(screen.has_player)
        self.assertIsNotNone(screen.next_url)
        self.assertEqual(len(screen.handouts), 1)
        self.assertTrue(screen.handouts[0].endswith(".pdf"))
        self.assertEqual(saved(1).handouts, ())

    def test_assessment_on_page_or_link(self):
        screen = read_screen("<main><h2>Modulo test: Verifica</h2><button>Inizia</button></main>", MODULE_URL)
        self.assertEqual(screen.module, Module.ASSESSMENT)
        screen = read_screen(
            '<main><h2>Modulo file: Dispensa</h2><a href="9002" title="Modulo quiz">Prossimo modulo</a></main>',
            MODULE_URL,
        )
        self.assertTrue(screen.next_is_assessment)

    def test_disallows_next_outside_current_subscription_or_origin(self):
        for url in (
            MODULE_URL,
            MODULE_URL.replace("/9000/", "/9003/"),
            MODULE_URL.replace("classroom.conflavoro.it", "other.example"),
        ):
            with self.subTest(url=url):
                screen = read_screen(f'<main><a href="{url}">Prossimo modulo</a></main>', MODULE_URL)
                self.assertIsNone(screen.next_url)

    def test_relative_next_and_disabled_variants(self):
        for attrs, allowed in (("", True), ('aria-disabled="true"', False), ('class="is-disabled"', False)):
            with self.subTest(attrs=attrs):
                screen = read_screen(f'<main><a href="9002" {attrs}>Prossimo modulo</a></main>', MODULE_URL)
                self.assertEqual(screen.next_url is not None, allowed)
