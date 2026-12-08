import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock

from ai_corsi_agent.assessment import Assessment, AssessmentError, analyze, read_questions

_URL = "https://classroom.conflavoro.it/user/user_subscriptions/9000/play_courses/play_modules/9001"
_FIXTURE = Path(__file__).with_name("fixtures") / "assessment.html"


class AssessmentTests(TestCase):
    def setUp(self):
        self.html = _FIXTURE.read_text(encoding="utf-8")
        self.assessment = Assessment(_URL, 123, read_questions(self.html))
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_reads_real_form_shape_and_keeps_visual_order_distinct_from_letters(self):
        self.assertEqual(len(self.assessment.questions), 2)
        first = self.assessment.questions[0].choices
        self.assertEqual([item.element_id for item in first], ["inspect-b", "inspect-a"])
        self.assertTrue(first[0].text.startswith("B)"))
        with self.assertRaises(AssessmentError):
            read_questions(self.html.replace('for="inspect-b"', 'for="inspect-a"'))

    def test_only_course_passages_and_verified_quotes_produce_proposals(self):
        course = self.root / "corso-9000" / "modulo-100"
        course.mkdir(parents=True)
        statement = "Per il controllo del dispositivo si esegue per prima la verifica visiva."
        (course / "procedura.txt").write_text(
            statement + " L’esito del controllo viene registrato subito nel registro operativo.", encoding="utf-8",
        )
        neighbor = self.root / "corso-9002" / "modulo-100"
        neighbor.mkdir(parents=True)
        (neighbor / "altro.txt").write_text("Materiale di un altro corso e risposte verificate.", encoding="utf-8")
        settings = Mock()

        def model(_instructions, prompt, _cancelled):
            self.assertNotIn("altro corso", prompt)
            self.assertNotIn("inspect-b", prompt)
            self.assertNotIn("synthetic-csrf-token", prompt)
            self.assertNotIn(_URL, prompt)
            data = json.loads(prompt)
            self.assertEqual(data["domande"][0]["opzioni"]["1"], "B) Verifica visiva.")
            reference = data["domande"][0]["fonti"][0]
            return json.dumps({"risposte": [
                {"domanda": 1, "opzione": 1, "fonte": reference, "citazione": statement},
                {"domanda": 2, "opzione": 1, "fonte": reference, "citazione": "Una citazione inventata."},
            ]})

        settings.generate_text.side_effect = model
        proposals = analyze(self.assessment, settings, self.root, Event()).proposals
        self.assertEqual([(answer.question, answer.option) for answer in proposals], [(1, 1)])
        self.assertEqual(proposals[0].passage.file, "procedura.txt")
        self.assertEqual(proposals[0].passage.page, 1)

    def test_accepts_general_answer_when_no_course_material_is_available(self):
        settings = Mock()
        settings.generate_text.return_value = json.dumps({"risposte": [
            {"domanda": 1, "opzione": 1, "fonte": None, "motivazione": "Si inizia da un controllo semplice."},
            {"domanda": 2, "opzione": 1, "motivazione": "Manca l’indicazione della fonte."},
        ]})
        analysis = analyze(self.assessment, settings, self.root, Event())
        self.assertIn("dispense", analysis.handouts_notice)
        prompt = json.loads(settings.generate_text.call_args.args[1])
        self.assertEqual(prompt["fonti"], {})
        self.assertEqual(len(analysis.proposals), 1)
        proposal = analysis.proposals[0]
        self.assertIsNone(proposal.passage)
        self.assertEqual(proposal.support, "Si inizia da un controllo semplice.")

    def test_prefers_citation_and_labels_general_answer_separately(self):
        course = self.root / "corso-9000" / "modulo-100"
        course.mkdir(parents=True)
        statement = "Per il controllo del dispositivo si esegue per prima la verifica visiva."
        (course / "procedura.txt").write_text(statement, encoding="utf-8")
        settings = Mock()

        def model(_instructions, prompt, _cancelled):
            reference = json.loads(prompt)["domande"][0]["fonti"][0]
            return json.dumps({"risposte": [
                {"domanda": 1, "opzione": 2, "fonte": None, "motivazione": "Proposta meno documentata."},
                {"domanda": 1, "opzione": 1, "fonte": reference, "citazione": statement},
                {"domanda": 2, "opzione": 1, "fonte": None, "motivazione": "Conviene registrare l’esito subito."},
            ]})

        settings.generate_text.side_effect = model
        cited, general = analyze(self.assessment, settings, self.root, Event()).proposals
        self.assertEqual((cited.question, cited.option, cited.passage.file), (1, 1, "procedura.txt"))
        self.assertEqual((general.question, general.option, general.passage), (2, 1, None))
