from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from ai_corsi_agent.handouts import HandoutError, save_handout

URL = "https://classroom.conflavoro.it/storage/file_modules/dispensa.pdf"


class HandoutTests(TestCase):
    def test_saves_file_and_reuses_it_on_later_visits(self):
        request = Mock()
        response = request.get.return_value
        response.ok = True
        response.headers = {"content-type": "application/pdf"}
        response.body.return_value = b"%PDF-1.6\n"
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / "dispense"
            self.assertTrue(save_handout(request, URL, folder))
            self.assertFalse(save_handout(request, URL + "?retry=1", folder))
            saved, = folder.iterdir()
            self.assertEqual(saved.suffix, ".pdf")
            self.assertEqual(saved.read_bytes(), b"%PDF-1.6\n")
        request.get.assert_called_once_with(URL, timeout=15_000, max_redirects=0)
        response.dispose.assert_called_once()

    def test_does_not_save_an_html_response_as_a_pdf(self):
        request = Mock()
        response = request.get.return_value
        response.ok = True
        response.headers = {"content-type": "text/html; charset=utf-8"}
        response.body.return_value = b"<html>Login</html>"
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / "dispense"
            with self.assertRaises(HandoutError):
                save_handout(request, URL, folder)
            self.assertFalse(folder.exists())
        response.dispose.assert_called_once()

    def test_rejects_addresses_outside_the_handout_directory(self):
        request = Mock()
        for url in (
            URL.replace("classroom.conflavoro.it", "other.example"),
            URL.replace("file_modules/", "file_modules/%2e%2e/"),
        ):
            with self.subTest(url=url), self.assertRaises(HandoutError):
                save_handout(request, url, Path("unused"))
        request.get.assert_not_called()
