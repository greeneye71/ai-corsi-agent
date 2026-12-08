from dataclasses import replace
from unittest import TestCase

from ai_corsi_agent.classroom import Dialog, DialogState, Module, Screen
from ai_corsi_agent.session import Action, Mode, PlaybackClock, Player, Session

BASE = "https://classroom.conflavoro.it/user/user_subscriptions/100/play_courses/play_modules/"
VIDEO = Screen(BASE + "200", "Lezione", Module.VIDEO, 28, True)
NEXT = BASE + "201"


class PlaybackClockTests(TestCase):
    def test_unpaused_player_must_advance_before_being_reported_as_playing(self):
        clock = PlaybackClock()

        def sample(seconds, now, *, paused=False, seeking=False):
            return clock.observe(seconds, paused=paused, ended=False, seeking=seeking, now=now)

        self.assertEqual(sample(14, 0, paused=True), Player.PAUSED)
        self.assertEqual(sample(14, 1), Player.STARTING)
        self.assertEqual(sample(14, 6), Player.STARTING)
        self.assertEqual(sample(14.4, 6.4), Player.PLAYING)
        self.assertEqual(sample(14.4, 7), Player.PLAYING)
        self.assertEqual(sample(14.4, 8), Player.STARTING)
        self.assertEqual(sample(90, 8.3, seeking=True), Player.STARTING)
        self.assertEqual(sample(90, 8.7), Player.STARTING)


class SessionTests(TestCase):
    def setUp(self):
        self.session = Session()
        self.session.start(VIDEO, 0)

    def step(self, screen, player, now):
        decision = self.session.decide(screen, player, now)
        if decision.action:
            self.session.record_action(decision.action, screen, player, now)
        return decision.action

    def test_full_path_from_playback_to_next_video(self):
        self.assertEqual(self.step(VIDEO, Player.PAUSED, 1), Action.PLAY)
        self.assertIsNone(self.step(VIDEO, Player.PAUSED, 2))
        self.assertIsNone(self.step(VIDEO, Player.PLAYING, 3))
        presence = replace(VIDEO, dialog=Dialog.PRESENCE, dialog_can_confirm=True)
        for t in (4, 10):
            self.assertEqual(self.step(presence, Player.PAUSED, t), Action.CONFIRM)
            self.assertIsNone(self.step(presence, Player.PAUSED, t + 0.4))
            closing = replace(presence, dialog=Dialog.TRANSITION, dialog_can_confirm=False)
            self.assertIsNone(self.step(closing, Player.PAUSED, t + 0.8))
            self.assertEqual(self.step(VIDEO, Player.PAUSED, t + 1), Action.PLAY)
            self.assertIsNone(self.step(VIDEO, Player.PLAYING, t + 2))
        completion = replace(VIDEO, dialog=Dialog.COMPLETION, dialog_can_confirm=True)
        self.assertEqual(self.step(completion, Player.ENDED, 13), Action.CONFIRM)
        self.assertIsNone(self.step(completion, Player.ENDED, 14))
        self.assertIsNone(self.step(VIDEO, Player.ENDED, 15))
        unlocked = replace(VIDEO, watched=100, next_url=NEXT)
        self.assertEqual(self.step(unlocked, Player.ENDED, 16), Action.NEXT)
        self.assertIsNone(self.step(unlocked, Player.ENDED, 17))
        self.assertEqual(self.step(replace(VIDEO, url=NEXT), Player.PAUSED, 18), Action.PLAY)

    def test_does_not_restart_when_user_pauses_video(self):
        self.step(VIDEO, Player.PLAYING, 1)
        self.assertIsNone(self.step(VIDEO, Player.PAUSED, 2))
        self.assertIsNone(self.step(VIDEO, Player.PAUSED, 15))
        self.assertEqual(self.session.mode, Mode.RUNNING)
        self.assertIsNone(self.step(VIDEO, Player.PLAYING, 16))

    def test_retries_a_stuck_start_once_using_pause_then_play(self):
        self.assertEqual(self.step(VIDEO, Player.PAUSED, 1), Action.PLAY)
        self.assertIsNone(self.step(VIDEO, Player.STARTING, 2))
        self.assertEqual(self.step(VIDEO, Player.STARTING, 6), Action.RESET_PLAYER)
        self.assertIsNone(self.step(VIDEO, Player.STARTING, 6.5))
        self.assertEqual(self.step(VIDEO, Player.PAUSED, 7), Action.PLAY)
        self.assertIsNone(self.step(VIDEO, Player.STARTING, 12))
        self.assertIsNone(self.step(VIDEO, Player.STARTING, 20))
        self.assertIsNone(self.step(VIDEO, Player.PLAYING, 21))

    def test_does_not_retry_a_manually_paused_or_buffering_video(self):
        self.step(VIDEO, Player.PLAYING, 1)
        self.assertIsNone(self.step(VIDEO, Player.STARTING, 10))
        self.assertIsNone(self.step(VIDEO, Player.STARTING, 20))
        self.assertIsNone(self.step(VIDEO, Player.PAUSED, 30))

    def test_retries_when_player_stays_stuck_after_presence_confirmation(self):
        self.step(VIDEO, Player.PLAYING, 1)
        presence = replace(VIDEO, dialog=Dialog.PRESENCE, dialog_can_confirm=True)
        self.assertEqual(self.step(presence, Player.LOADING, 2), Action.CONFIRM)
        self.assertIsNone(self.step(VIDEO, Player.STARTING, 3))
        self.assertEqual(self.step(VIDEO, Player.STARTING, 8), Action.RESET_PLAYER)

    def test_does_not_interpret_a_failed_play_request_as_running(self):
        self.assertEqual(self.step(VIDEO, Player.PAUSED, 1), Action.PLAY)
        self.assertIsNone(self.step(VIDEO, Player.PAUSED, 10))
        self.assertIsNone(self.step(VIDEO, Player.PAUSED, 20))

    def test_confirms_presence_if_the_player_pauses_before_dialog_appears(self):
        self.step(VIDEO, Player.PLAYING, 1)
        self.assertIsNone(self.step(VIDEO, Player.PAUSED, 2))
        presence = replace(VIDEO, dialog=Dialog.PRESENCE, dialog_can_confirm=True)
        self.assertEqual(self.step(presence, Player.LOADING, 3), Action.CONFIRM)
        self.assertEqual(self.step(VIDEO, Player.PAUSED, 4), Action.PLAY)

    def test_completed_video_playing_again_is_left_playing(self):
        completed = replace(VIDEO, watched=100, next_url=NEXT)
        self.assertIsNone(self.step(completed, Player.STARTING, 0))
        self.assertIsNone(self.step(completed, Player.PLAYING, 1))
        self.assertEqual(self.session.mode, Mode.RUNNING)

    def test_does_not_confirm_a_dialog_before_module_is_identified(self):
        loading = replace(VIDEO, module=Module.UNKNOWN, dialog=Dialog.PRESENCE, dialog_can_confirm=True)
        self.assertIsNone(self.step(loading, Player.LOADING, 1))
        self.assertIsNone(self.step(loading, Player.LOADING, 20))
        self.assertEqual(self.session.mode, Mode.PAUSED)

    def test_assessment_next_stops_before_navigation(self):
        screen = replace(VIDEO, watched=100, next_url=NEXT, next_is_assessment=True)
        self.assertIsNone(self.step(screen, Player.ENDED, 1))
        self.assertEqual(self.session.mode, Mode.ASSESSMENT)

    def test_assessment_detected_after_navigation_stops_before_actions(self):
        self.assertEqual(self.step(replace(VIDEO, next_url=NEXT), Player.ENDED, 1), Action.NEXT)
        screen = Screen(NEXT, "Verifica", Module.ASSESSMENT, dialog=Dialog.PRESENCE, dialog_can_confirm=True)
        self.assertIsNone(self.step(screen, Player.PAUSED, 2))
        self.assertEqual(self.session.mode, Mode.ASSESSMENT)

    def test_pause_and_stop_prevent_dialog_click(self):
        pending = replace(VIDEO, dialog=Dialog.PRESENCE, dialog_can_confirm=True)
        self.session.pause()
        self.assertIsNone(self.step(pending, Player.PAUSED, 1))
        self.session.stop()
        self.assertIsNone(self.step(pending, Player.PAUSED, 2))
        self.assertEqual(self.session.mode, Mode.MANUAL)

    def test_does_not_retry_pending_dialog_on_timeout_or_resume(self):
        pending = replace(VIDEO, dialog=Dialog.PRESENCE, dialog_can_confirm=True)
        self.assertEqual(self.step(pending, Player.PAUSED, 1), Action.CONFIRM)
        self.assertIsNone(self.step(pending, Player.PAUSED, 15))
        self.assertEqual(self.session.mode, Mode.PAUSED)
        self.session.resume(pending, 16)
        self.assertIsNone(self.step(pending, Player.PAUSED, 17))

    def test_waits_for_confirm_button_and_pauses_if_it_stays_unavailable(self):
        blocked = replace(VIDEO, dialog=Dialog.PRESENCE, dialog_can_confirm=False)
        self.assertIsNone(self.step(blocked, Player.PAUSED, 1))
        self.assertEqual(self.session.mode, Mode.RUNNING)
        self.assertIsNone(self.step(blocked, Player.PAUSED, 1 + Session.DIALOG_TIMEOUT))
        self.assertEqual(self.session.mode, Mode.PAUSED)

    def test_missing_parts_requires_manual_review_without_a_validated_next_module(self):
        missing = replace(VIDEO, watched=None, dialog=Dialog.INCOMPLETE, dialog_can_confirm=True, next_url=NEXT)
        combined = replace(
            missing, dialog=Dialog.COMPLETION, secondary_dialog=DialogState(Dialog.INCOMPLETE, True),
        )
        for screen in (missing, replace(combined, next_url=None), replace(combined, watched=99)):
            with self.subTest(screen=screen):
                self.session.start(VIDEO, 0)
                self.assertIsNone(self.step(screen, Player.PLAYING, 1))
                self.assertEqual(self.session.mode, Mode.PAUSED)

    def test_requires_the_same_enabled_link_after_dismissing_both_conflicting_dialogs(self):
        combined = replace(
            VIDEO, watched=100, dialog=Dialog.COMPLETION, dialog_can_confirm=True,
            secondary_dialog=DialogState(Dialog.INCOMPLETE, True), next_url=NEXT,
        )
        warning = replace(combined, dialog=Dialog.INCOMPLETE, secondary_dialog=None)
        other_destination = NEXT.removesuffix("201") + "202"
        for destination in (None, other_destination, NEXT):
            with self.subTest(destination=destination):
                self.session.start(VIDEO, 0)
                self.assertEqual(self.step(combined, Player.PLAYING, 1), Action.CONFIRM)
                self.assertEqual(self.step(warning, Player.PLAYING, 2), Action.CONFIRM)
                clear = replace(VIDEO, watched=100, next_url=destination)
                if destination == NEXT:
                    self.assertEqual(self.step(clear, Player.PLAYING, 3), Action.NEXT)
                else:
                    self.assertIsNone(self.step(clear, Player.PLAYING, 3))
                    self.assertIsNone(self.step(clear, Player.PLAYING, 2 + Session.DIALOG_TIMEOUT))
                    self.assertEqual(self.session.mode, Mode.PAUSED)

    def test_does_not_repeat_failed_navigation_after_timeout(self):
        completed = replace(VIDEO, watched=100, next_url=NEXT)
        self.assertEqual(self.step(completed, Player.ENDED, 1), Action.NEXT)
        self.assertIsNone(self.step(completed, Player.ENDED, 20))
        self.assertEqual(self.session.mode, Mode.PAUSED)
        self.session.resume(completed, 21)
        self.assertIsNone(self.step(completed, Player.ENDED, 22))

    def test_saves_handouts_before_advancing(self):
        file = Screen(
            VIDEO.url, "Dispensa", Module.FILE, next_url=NEXT,
            handouts=("https://classroom.conflavoro.it/storage/file_modules/dispensa.pdf",),
        )
        self.session.start(file, 0)
        self.assertEqual(self.session.decide(file, Player.LOADING, 1).action, Action.SAVE_HANDOUTS)
        self.assertEqual(self.step(file, Player.LOADING, 2), Action.SAVE_HANDOUTS)
        self.assertEqual(self.step(file, Player.LOADING, 3), Action.NEXT)

    def test_does_not_skip_file_module_while_waiting_for_its_links(self):
        file = Screen(VIDEO.url, "Dispensa", Module.FILE, next_url=NEXT)
        self.session.start(file, 0)
        self.assertIsNone(self.step(file, Player.LOADING, 1))
        self.assertIsNone(self.step(file, Player.LOADING, 15))
        self.assertEqual(self.session.mode, Mode.PAUSED)

    def test_unknown_dialog_and_expired_login_pause(self):
        states = (
            replace(VIDEO, dialog=Dialog.UNKNOWN),
            Screen("https://classroom.conflavoro.it/", module=Module.LOGIN),
        )
        for state in states:
            with self.subTest(state=state):
                self.session.start(VIDEO, 0)
                self.assertIsNone(self.step(state, Player.PAUSED, 1))
                self.assertEqual(self.session.mode, Mode.PAUSED)

    def test_foreign_page_pauses_until_user_returns_to_classroom(self):
        outside = replace(VIDEO, url="https://other.example/", dialog=Dialog.PRESENCE, dialog_can_confirm=True)
        self.assertIsNone(self.step(outside, Player.PAUSED, 1))
        self.assertEqual(self.session.mode, Mode.PAUSED)
        self.session.resume(outside, 2)
        self.assertEqual(self.session.mode, Mode.PAUSED)
        self.session.resume(VIDEO, 3)
        self.assertEqual(self.step(VIDEO, Player.PAUSED, 4), Action.PLAY)
