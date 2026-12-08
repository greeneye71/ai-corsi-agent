import hashlib
import json
from base64 import urlsafe_b64encode
from io import BytesIO
from pathlib import Path
from stat import S_IMODE
from tempfile import TemporaryDirectory
from threading import Event
from time import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

from ai_corsi_agent import chatgpt


_CALLBACK = "http://127.0.0.1:12345/auth/callback"
_TOKENS = {
    "access_token": "simulated-access-token",
    "refresh_token": "simulated-refresh-token",
    "id_token": "simulated-id-token",
    "expires_in": 3600,
    "token_type": "Bearer",
    "scope": "openid resource.invoke chatgpt.tokens.use.direct",
}


class ChatGPTSettingsTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "ia" / "chatgpt.json"
        self.settings = chatgpt.ChatGPTSettings(self.path)
        self.enterContext(patch.object(chatgpt, "_load_jwt"))
        self.authorize = self.enterContext(patch.object(
            chatgpt, "_authorize", return_value=("example-code", "oaiapp_example", _CALLBACK),
        ))
        self.request = self.enterContext(patch.object(chatgpt, "_request_json", return_value=_TOKENS))
        self.identity = self.enterContext(patch.object(
            chatgpt, "_verify_identity", return_value={"sub": "example", "email": "utente@example.com"},
        ))

    def test_connect_saves_verified_account_and_reuses_client_and_host(self):
        self.assertFalse(self.settings.status().linked)
        self.settings.connect(Event())
        status = chatgpt.ChatGPTSettings(self.path).status()
        self.assertTrue(status.plan_allowed)
        self.assertEqual(status.email, "utente@example.com")
        self.assertEqual(S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(S_IMODE(self.path.parent.stat().st_mode), 0o700)
        arguments, client, _ = self.authorize.call_args.args
        self.assertEqual(arguments["client_id"], "dynamic_agent_client")
        self.assertIsNone(client)
        self.assertEqual(arguments["code_challenge_method"], "S256")
        data = self.request.call_args.args[1]
        challenge = urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest()).decode().rstrip("=")
        self.assertEqual(arguments["code_challenge"], challenge)
        self.assertEqual(data["redirect_uri"], _CALLBACK)
        self.assertEqual(data["client_id"], "oaiapp_example")
        self.assertEqual(self.identity.call_args.args[-1], arguments["nonce"])

        self.settings.connect(Event())
        returning, client, _ = self.authorize.call_args.args
        self.assertEqual(client, "oaiapp_example")
        self.assertEqual(returning["ext_agent_host_id"], arguments["ext_agent_host_id"])
        self.assertEqual(returning["id_token_hint"], _TOKENS["id_token"])
        self.assertNotEqual(returning["nonce"], arguments["nonce"])

    def test_declined_scope_does_not_authorize_model_listing(self):
        self.request.return_value = {"id_token": _TOKENS["id_token"], "scope": "openid"}
        self.settings.connect(Event())
        self.assertTrue(self.settings.status().linked)
        self.assertFalse(self.settings.status().plan_allowed)
        with self.assertRaisesRegex(chatgpt.ChatGPTError, "Autorizza"):
            self.settings.models()
        self.assertEqual(self.request.call_count, 1)

    def test_failed_identity_verification_preserves_active_connection(self):
        self.settings.connect(Event())
        original = self.path.read_bytes()
        self.identity.return_value = {"sub": "different", "email": "altro@example.com"}
        with self.assertRaisesRegex(chatgpt.ChatGPTError, "diverso"):
            self.settings.connect(Event())
        self.assertEqual(self.path.read_bytes(), original)

    def test_reloads_models_with_a_renewed_token_and_persists_choice(self):
        self.settings.connect(Event())
        settings = json.loads(self.path.read_text())
        settings["account"]["expires_at"] = time() - 1
        self.path.write_text(json.dumps(settings))
        self.request.side_effect = [
            dict(_TOKENS, access_token="renewed-access", refresh_token="renewed-refresh"),
            {"models": [
                {"slug": "one", "display_name": "Modello 1", "visibility": "list"},
                {"slug": "hidden", "display_name": "Nascosto", "visibility": "hide"},
                {"slug": "two", "display_name": "Modello 2", "visibility": "list"},
            ]},
        ]
        catalog = self.settings.models()
        self.assertEqual(catalog.models, (("one", "Modello 1"), ("two", "Modello 2")))
        refresh, listing = self.request.call_args_list[-2:]
        self.assertEqual(refresh.args[1]["refresh_token"], _TOKENS["refresh_token"])
        self.assertEqual(listing.kwargs, {"hostname": "api.openai.com", "bearer": "renewed-access"})
        with self.assertRaisesRegex(chatgpt.ChatGPTError, "disponibile"):
            self.settings.save_model(catalog, "hidden")
        self.settings.save_model(catalog, "two")
        self.assertEqual(chatgpt.ChatGPTSettings(self.path).status().preferred_model, "two")
        self.assertEqual(json.loads(self.path.read_text())["account"]["refresh_token"], "renewed-refresh")

    def test_disconnect_revokes_session_and_keeps_model_preference(self):
        self.settings.connect(Event())
        catalog = chatgpt.ModelCatalog("oaiapp_example", (("one", "Modello 1"),))
        self.settings.save_model(catalog, "one")
        self.request.side_effect = [{"revocation_endpoint": "https://auth.openai.com/revoke"}, {}]
        self.assertTrue(self.settings.disconnect())
        self.assertEqual(self.request.call_args.args[1]["token"], _TOKENS["refresh_token"])
        status = self.settings.status()
        self.assertFalse(status.linked)
        self.assertEqual(status.preferred_model, "one")
        for value in _TOKENS.values():
            if isinstance(value, str) and value.startswith("simulated-"):
                self.assertNotIn(value, self.path.read_text())
        with self.assertRaisesRegex(chatgpt.ChatGPTError, "cambiato"):
            self.settings.save_model(catalog, "one")

    def test_analysis_uses_the_saved_model_and_streaming_plan_request(self):
        self.settings.connect(Event())
        self.settings.save_model(chatgpt.ModelCatalog("oaiapp_example", (("one", "Modello 1"),)), "one")
        with patch.object(chatgpt, "_stream_text", return_value="risposta") as stream:
            cancelled = Event()
            self.assertEqual(self.settings.generate_text("istruzioni", "domande", cancelled), "risposta")
        token, payload, event = stream.call_args.args
        self.assertEqual(token, _TOKENS["access_token"])
        self.assertEqual(payload, {
            "model": "one", "instructions": "istruzioni", "input": [{"role": "user", "content": "domande"}],
            "store": False, "stream": True,
        })
        self.assertIs(event, cancelled)


class ChatGPTCallbackTests(TestCase):
    def test_browser_callback_checks_state_and_matches_redirect(self):
        opened = {}
        responses = []

        def open_tab(url):
            provider = urlsplit(url)
            self.assertEqual(provider.netloc, "auth.openai.com")
            opened.update({key: value[0] for key, value in parse_qs(provider.query).items()})
            return True

        class FakeRequest:
            def __init__(self, path):
                self.output = BytesIO()
                self.input = BytesIO(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:12345\r\n\r\n".encode())

            def settimeout(self, _timeout):
                pass

            def makefile(self, mode, *_args):
                return self.input if mode == "rb" else self.output

            def sendall(self, value):
                self.output.write(value)

        class FakeServer:
            server_port = 12345

            def __init__(self, address, handler):
                self.address = address
                self.handler = handler

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def handle_request(self):
                state = opened["state"] if responses else "incorrect-state"
                query = urlencode({"state": state, "code": "code", "client_id": "oaiapp_id"})
                request = FakeRequest(f"/auth/callback?{query}")
                self.handler(request, self.address, self)
                responses.append(request.output.getvalue())

        with patch.object(chatgpt, "HTTPServer", FakeServer), patch.object(chatgpt.webbrowser, "open_new_tab", open_tab):
            result = chatgpt._authorize({"client_id": "dynamic_agent_client"}, None, Event())
        self.assertEqual(opened["redirect_uri"], _CALLBACK)
        self.assertEqual(result, ("code", "oaiapp_id", _CALLBACK))
        self.assertIn(b"400 Bad Request", responses[0])
        self.assertIn(b"200 OK", responses[1])

    def test_cancelled_sign_in_does_not_open_browser(self):
        cancelled = Event()
        cancelled.set()
        with patch.object(chatgpt.webbrowser, "open_new_tab") as open_tab:
            with self.assertRaisesRegex(chatgpt.ChatGPTError, "annullato"):
                chatgpt._authorize({}, None, cancelled)
        open_tab.assert_not_called()


class ChatGPTIdentityTests(TestCase):
    def test_verification_pins_signing_algorithm_issuer_and_audience_and_checks_nonce(self):
        class InvalidTokenError(Exception):
            pass

        key = SimpleNamespace(key_type="RSA", public_key_use="sig", key=object())
        jwt = SimpleNamespace(
            InvalidTokenError=InvalidTokenError,
            PyJWTError=InvalidTokenError,
            get_unverified_header=Mock(return_value={"alg": "RS256", "kid": "example-key"}),
            PyJWKSet=SimpleNamespace(from_dict=Mock(return_value={"example-key": key})),
            decode=Mock(return_value={"sub": "example", "nonce": "matching"}),
        )
        with patch.object(chatgpt, "_request_json", return_value={"keys": []}):
            self.assertEqual(chatgpt._verify_identity(jwt, "token", "client", "matching")["sub"], "example")
            with self.assertRaises(chatgpt.ChatGPTError):
                chatgpt._verify_identity(jwt, "token", "client", "different")
        verify = jwt.decode.call_args.kwargs
        self.assertEqual(verify["algorithms"], ["RS256"])
        self.assertEqual(verify["issuer"], "https://auth.openai.com")
        self.assertEqual(verify["audience"], "client")
        self.assertIn("exp", verify["options"]["require"])


class ChatGPTStreamingTests(TestCase):
    def test_accepts_text_only_from_a_completed_stream(self):
        deltas = (
            b'data: {"type":"response.output_text.delta","delta":"cia"}\r\n\r\n'
            b'data: {"type":"response.output_text.delta","delta":"o"}\n\n'
        )
        complete = b'data: {"type":"response.completed"}\n\n'
        self.assertEqual(chatgpt._read_text_events(BytesIO(deltas + complete), Event()), "ciao")
        with self.assertRaisesRegex(chatgpt.ChatGPTError, "completato"):
            chatgpt._read_text_events(BytesIO(deltas), Event())
