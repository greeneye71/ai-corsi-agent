"""Collegamento locale a Sign in with ChatGPT."""

import base64
import hashlib
import json
import os
import secrets
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass
from fcntl import LOCK_EX, LOCK_NB, flock
from http.client import HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event
from time import monotonic, sleep, time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4


_HOST = "auth.openai.com"
_ISSUER = f"https://{_HOST}"
_TOKEN_PATH = "/api/accounts/oauth/token"
_CALLBACK_PATH = "/auth/callback"
_RESOURCE = "https://api.openai.com/v1"
_REGISTRATION_CLIENT = "dynamic_agent_client"
_PLAN_SCOPES = {"resource.invoke", "chatgpt.tokens.use.direct"}
_SCOPES = " ".join(sorted({"openid", "profile", "email", "offline_access"} | _PLAN_SCOPES))


class ChatGPTError(Exception):
    """Errore presentabile nel pannello senza dati di autenticazione."""


@dataclass(frozen=True)
class ChatGPTStatus:
    email: str = ""
    registered: bool = False
    linked: bool = False
    plan_allowed: bool = False
    preferred_model: str = ""

    @property
    def message(self) -> str:
        if not self.linked:
            return "Account ChatGPT non collegato."
        if not self.plan_allowed:
            return "Account collegato. Uso del piano ChatGPT da autorizzare."
        return "Account collegato. Uso del piano ChatGPT autorizzato."


@dataclass(frozen=True)
class ModelCatalog:
    client_id: str
    models: tuple[tuple[str, str], ...]


class ChatGPTSettings:
    def __init__(self, path: Path) -> None:
        self.path = path

    def status(self) -> ChatGPTStatus:
        account = self._read().get("account", {})
        return ChatGPTStatus(
            email=account.get("email", ""),
            registered=bool(account.get("client_id")),
            linked=bool(account.get("id_token")),
            plan_allowed=_PLAN_SCOPES.issubset(account.get("scopes", [])) and bool(account.get("access_token")),
            preferred_model=account.get("preferred_model", ""),
        )

    def connect(self, cancelled: Event, *, new_account: bool = False) -> None:
        jwt = _load_jwt()
        with self._lock():
            settings = self._read()
            account = {} if new_account else settings.get("account", {})
            if new_account and settings.get("account", {}).get("id_token"):
                raise ChatGPTError("Disconnetti l’account attivo prima di collegarne un altro.")
            if "host_id" not in settings:
                settings["host_id"] = f"urn:uuid:{uuid4()}"
                self._write(settings)

            saved_client = account.get("client_id")
            pending_client = settings.get("pending_client_id")
            client_id = saved_client or pending_client
            nonce = secrets.token_urlsafe(32)
            verifier = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            parameters = {
                "client_id": client_id or _REGISTRATION_CLIENT,
                "ext_agent_host_id": settings["host_id"],
                "response_type": "code",
                "scope": _SCOPES,
                "resource": _RESOURCE,
                "nonce": nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
            if not client_id:
                parameters["agent_name_hint"] = "Corsi Conflavoro"
            elif account.get("id_token"):
                parameters["id_token_hint"] = account["id_token"]
            code, issued_client, redirect_uri = _authorize(parameters, client_id, cancelled)
            _check_cancelled(cancelled)
            if not saved_client:
                settings["pending_client_id"] = issued_client
                self._write(settings)

            tokens = _request_json(_TOKEN_PATH, {
                "grant_type": "authorization_code",
                "client_id": issued_client,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
                "resource": _RESOURCE,
            })
            id_token = tokens.get("id_token")
            if not isinstance(id_token, str) or not id_token:
                raise ChatGPTError("OpenAI non ha restituito un’identità verificabile.")
            identity = _verify_identity(jwt, id_token, issued_client, nonce)
            if account.get("subject", identity["sub"]) != identity["sub"]:
                raise ChatGPTError("L’account selezionato è diverso da quello già registrato.")

            scopes = tokens["scope"].split() if isinstance(tokens.get("scope"), str) else []
            email = identity.get("email")
            settings["account"] = {
                "client_id": issued_client,
                "subject": identity["sub"],
                "email": email if isinstance(email, str) else "",
                "id_token": id_token,
                "scopes": scopes,
                "preferred_model": account.get("preferred_model", ""),
            }
            if _PLAN_SCOPES.issubset(scopes):
                settings["account"].update(_plan_credentials(tokens))
            elif isinstance(tokens.get("refresh_token"), str):
                settings["account"]["refresh_token"] = tokens["refresh_token"]
            settings.pop("pending_client_id", None)
            self._write(settings)

    def models(self) -> ModelCatalog:
        with self._lock():
            account = self._plan_account(self._read())
            response = _request_json("/v1/models", hostname="api.openai.com", bearer=account["access_token"])
            if not isinstance(response.get("models"), list):
                raise ChatGPTError("OpenAI non ha restituito un elenco di modelli valido.")
            models = {
                item["slug"]: item["display_name"]
                for item in response["models"]
                if isinstance(item, dict) and item.get("visibility") == "list"
                and isinstance(item.get("slug"), str) and item["slug"]
                and isinstance(item.get("display_name"), str) and item["display_name"]
            }
            return ModelCatalog(account["client_id"], tuple(models.items()))

    def generate_text(self, instructions: str, prompt: str, cancelled: Event) -> str:
        with self._lock():
            settings = self._read()
            model = settings.get("account", {}).get("preferred_model")
            if not model:
                raise ChatGPTError("Collega ChatGPT e scegli un modello nelle Impostazioni IA prima dell’analisi.")
            account = self._plan_account(settings)
        if cancelled.is_set():
            return ""
        return _stream_text(account["access_token"], {
            "model": model,
            "instructions": instructions,
            "input": [{"role": "user", "content": prompt}],
            "store": False,
            "stream": True,
        }, cancelled)

    def _plan_account(self, settings: dict) -> dict:
        account = settings.get("account", {})
        if not _PLAN_SCOPES.issubset(account.get("scopes", [])) or not account.get("access_token"):
            raise ChatGPTError("Autorizza l’uso del piano ChatGPT nelle Impostazioni IA.")
        if account.get("expires_at", 0) > time() + 60:
            return account
        try:
            replacement = _request_json(_TOKEN_PATH, {
                "grant_type": "refresh_token",
                "client_id": account["client_id"],
                "refresh_token": account["refresh_token"],
                "resource": _RESOURCE,
            })
        except ChatGPTError as error:
            raise ChatGPTError(f"Rinnovo ChatGPT non riuscito. {error}") from None
        account.update(_plan_credentials(replacement))
        if isinstance(replacement.get("scope"), str):
            account["scopes"] = replacement["scope"].split()
        self._write(settings)
        if not _PLAN_SCOPES.issubset(account["scopes"]):
            raise ChatGPTError("Ricollega ChatGPT per autorizzare l’uso del piano.")
        return account

    def save_model(self, catalog: ModelCatalog, model: str) -> None:
        with self._lock():
            settings = self._read()
            account = settings.get("account", {})
            if account.get("client_id") != catalog.client_id or not account.get("access_token"):
                raise ChatGPTError("L’account ChatGPT è cambiato. Aggiorna l’elenco dei modelli.")
            if model not in dict(catalog.models):
                raise ChatGPTError("Scegli un modello disponibile nell’elenco.")
            account["preferred_model"] = model
            self._write(settings)

    def disconnect(self) -> bool:
        """Rimuove la sessione locale e indica se la revoca è stata confermata."""
        with self._lock():
            settings = self._read()
            account = settings.get("account", {})
            refresh_token = account.get("refresh_token")
            revoked = not (refresh_token or account.get("access_token"))
            if refresh_token:
                for delay in (0, 0.4):
                    sleep(delay)
                    try:
                        discovery = _request_json("/.well-known/openid-configuration")
                        endpoint = urlsplit(discovery.get("revocation_endpoint", ""))
                        if endpoint.scheme != "https" or endpoint.netloc != _HOST or not endpoint.path:
                            raise ChatGPTError("Endpoint di revoca non valido.")
                        _request_json(endpoint.path, {
                            "client_id": account["client_id"],
                            "token": refresh_token,
                            "token_type_hint": "refresh_token",
                        })
                    except (ChatGPTError, ValueError):
                        continue
                    revoked = True
                    break
            if account:
                settings["account"] = {
                    key: account.get(key, "") for key in ("client_id", "subject", "email", "preferred_model")
                }
                self._write(settings)
            return revoked

    def _read(self) -> dict:
        try:
            with self.path.open(encoding="utf-8") as file:
                settings = json.load(file)
            if not isinstance(settings, dict) or not isinstance(settings.get("account", {}), dict):
                raise ValueError
            account = settings.get("account", {})
            if (
                not isinstance(account.get("email", ""), str)
                or not isinstance(account.get("preferred_model", ""), str)
                or not isinstance(account.get("expires_at", 0), (int, float))
                or not isinstance(account.get("scopes", []), list)
            ):
                raise ValueError
            return settings
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise ChatGPTError("Impossibile leggere la configurazione ChatGPT locale.") from None

    @contextmanager
    def _lock(self):
        try:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            lock = self.path.with_suffix(".lock").open("a")
        except OSError:
            raise ChatGPTError("Impossibile aprire la configurazione ChatGPT locale.") from None
        with lock:
            try:
                flock(lock, LOCK_EX | LOCK_NB)
            except BlockingIOError:
                raise ChatGPTError("Configurazione ChatGPT in uso. Riprova tra poco.") from None
            yield

    def _write(self, settings: dict) -> None:
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as file:
                temporary = Path(file.name)
                json.dump(settings, file, ensure_ascii=False)
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(self.path)
        except OSError:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
            raise ChatGPTError("Impossibile salvare la configurazione ChatGPT locale.") from None


def _check_cancelled(cancelled: Event) -> None:
    if cancelled.is_set():
        raise ChatGPTError("Accesso a ChatGPT annullato.")


def _authorize(parameters: dict, client_id: str | None, cancelled: Event) -> tuple[str, str, str]:
    state = secrets.token_urlsafe(32)
    result: dict[str, str] = {}

    class Callback(BaseHTTPRequestHandler):
        def setup(self) -> None:
            self.request.settimeout(1)
            super().setup()

        def log_message(self, format, *args) -> None:
            pass

        def do_GET(self) -> None:
            if self.path.partition("?")[0] != _CALLBACK_PATH or self.headers.get("Host") != host:
                self._reply(404, "Pagina non disponibile.")
                return
            try:
                values = parse_qs(self.path.partition("?")[2], keep_blank_values=True, max_num_fields=20)
                if any(len(items) != 1 for items in values.values()):
                    raise ValueError
                data = {key: items[0] for key, items in values.items()}
            except ValueError:
                self._reply(400, "Risposta di accesso non valida.")
                return
            if not secrets.compare_digest(data.get("state", "").encode(), state.encode()):
                self._reply(400, "Risposta di accesso non valida.")
                return
            result.update(data)
            self._reply(200, "Risposta ricevuta. Torna a Corsi Conflavoro per vedere l’esito.")

        def _reply(self, status: int, message: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(message.encode())

    _check_cancelled(cancelled)
    try:
        with HTTPServer(("127.0.0.1", 0), Callback) as server:
            server.timeout = 0.2
            host = f"127.0.0.1:{server.server_port}"
            redirect_uri = f"http://{host}{_CALLBACK_PATH}"
            query = urlencode({**parameters, "state": state, "redirect_uri": redirect_uri})
            if not webbrowser.open_new_tab(f"{_ISSUER}/api/accounts/authorize?{query}"):
                raise ChatGPTError("Impossibile aprire il browser predefinito.")
            deadline = monotonic() + 300
            while not result and monotonic() < deadline:
                _check_cancelled(cancelled)
                server.handle_request()
    except (OSError, webbrowser.Error):
        raise ChatGPTError("Impossibile avviare l’accesso locale dal browser.") from None
    if not result:
        raise ChatGPTError("Tempo scaduto. Avvia un nuovo accesso a ChatGPT.")
    if "error" in result:
        raise ChatGPTError("Accesso annullato o autorizzazione non concessa da OpenAI.")
    received_client = result.get("client_id", client_id)
    if (
        not result.get("code") or not received_client or received_client == _REGISTRATION_CLIENT
        or (client_id is not None and client_id != received_client)
    ):
        raise ChatGPTError("OpenAI ha restituito un collegamento incompleto o diverso da quello richiesto.")
    return result["code"], received_client, redirect_uri


def _request_json(path: str, data: dict | None = None, *, hostname: str = _HOST, bearer: str = "") -> dict:
    connection = HTTPSConnection(hostname, timeout=8)
    try:
        headers = {"Accept": "application/json"}
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        if data is None:
            connection.request("GET", path, headers=headers)
        else:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            connection.request("POST", path, urlencode(data), headers=headers)
        response = connection.getresponse()
        if (path == _TOKEN_PATH and response.status == 400) or response.status in (401, 403):
            raise ChatGPTError("OpenAI ha rifiutato l’accesso. Ricollega l’account e verifica l’autorizzazione.")
        if response.status == 429:
            raise ChatGPTError("Limite di richieste ChatGPT raggiunto. Riprova più tardi.")
        if response.status != 200:
            raise ChatGPTError("OpenAI non ha completato la richiesta. Riprova tra poco.")
        body = response.read(1_048_577)
        if len(body) > 1_048_576:
            raise ValueError
        result = json.loads(body) if body else {}
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (OSError, ValueError, HTTPException):
        raise ChatGPTError("Impossibile comunicare con OpenAI. Controlla la rete e riprova.") from None
    finally:
        connection.close()


def _stream_text(access_token: str, payload: dict, cancelled: Event) -> str:
    connection = HTTPSConnection("api.openai.com", timeout=35)
    try:
        connection.request("POST", "/v1/responses", json.dumps(payload).encode(), headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
        })
        response = connection.getresponse()
        if response.status in (401, 403):
            raise ChatGPTError("OpenAI ha rifiutato l’accesso. Verifica il piano o ricollega ChatGPT.")
        if response.status in (400, 404):
            raise ChatGPTError("OpenAI ha rifiutato la richiesta. Controlla il modello nelle Impostazioni IA.")
        if response.status == 429:
            raise ChatGPTError("Limite di richieste ChatGPT raggiunto. Riprova più tardi.")
        if response.status != 200:
            raise ChatGPTError("ChatGPT è temporaneamente indisponibile.")
        return _read_text_events(response, cancelled)
    except (OSError, ValueError, HTTPException):
        raise ChatGPTError("Impossibile completare la risposta di ChatGPT. Controlla la rete e riprova.") from None
    finally:
        connection.close()


def _read_text_events(response, cancelled: Event) -> str:
    chunks = []
    characters = 0
    lines = []
    event_size = 0
    deadline = monotonic() + 120
    while monotonic() < deadline:
        if cancelled.is_set():
            return ""
        line = response.readline(2_000_001)
        if not line:
            break
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            item = line[5:].lstrip(b" ")
            event_size += len(item)
            if event_size > 2_000_000:
                raise ChatGPTError("La risposta di ChatGPT è troppo grande.")
            lines.append(item)
        elif not line and lines:
            event = json.loads(b"\n".join(lines))
            lines.clear()
            event_size = 0
            kind = event.get("type") if isinstance(event, dict) else None
            if kind == "response.output_text.delta" and isinstance(event.get("delta"), str):
                characters += len(event["delta"])
                if characters > 160_000:
                    raise ChatGPTError("La risposta di ChatGPT è troppo grande.")
                chunks.append(event["delta"])
            elif kind == "response.completed":
                return "".join(chunks)
            elif kind in ("response.failed", "response.incomplete", "error"):
                break
    raise ChatGPTError("ChatGPT non ha completato la risposta. Riprova l’analisi.")


def _plan_credentials(tokens: dict) -> dict:
    access_token, refresh_token, lifetime, token_type = (
        tokens.get(key) for key in ("access_token", "refresh_token", "expires_in", "token_type")
    )
    if not (
        isinstance(access_token, str) and access_token
        and isinstance(refresh_token, str) and refresh_token
        and type(lifetime) is int and lifetime > 0
        and isinstance(token_type, str) and token_type.lower() == "bearer"
    ):
        raise ChatGPTError("OpenAI ha restituito una sessione incompleta. Ricollega ChatGPT.")
    return {"access_token": access_token, "refresh_token": refresh_token, "expires_at": time() + lifetime}


def _load_jwt():
    try:
        import jwt
        from jwt.algorithms import has_crypto
    except ImportError:
        has_crypto = False
    if not has_crypto:
        raise ChatGPTError("Esegui ./install.sh per installare le dipendenze di accesso.")
    return jwt


def _verify_identity(jwt, token: str, client_id: str, nonce: str) -> dict:
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str) or not header["kid"]:
            raise jwt.InvalidTokenError
        keys = jwt.PyJWKSet.from_dict(_request_json("/.well-known/jwks.json"))
        key = keys[header["kid"]]
        if key.key_type != "RSA" or key.public_key_use not in (None, "sig"):
            raise jwt.InvalidTokenError
        identity = jwt.decode(
            token, key.key, algorithms=["RS256"], issuer=_ISSUER, audience=client_id,
            options={"require": ["iss", "aud", "sub", "exp", "iat", "nonce"]}, leeway=5,
        )
        if not isinstance(identity["nonce"], str) or not secrets.compare_digest(identity["nonce"].encode(), nonce.encode()):
            raise jwt.InvalidTokenError
        if not isinstance(identity["sub"], str) or not identity["sub"].strip():
            raise jwt.InvalidTokenError
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise ChatGPTError("Impossibile verificare l’identità restituita da OpenAI.") from None
    return identity
