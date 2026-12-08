"""Salvataggio locale delle dispense del modulo corrente."""

from __future__ import annotations

import os
import re
from hashlib import sha256
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

from .classroom import is_handout_url

if TYPE_CHECKING:
    from playwright.sync_api import APIRequestContext


class HandoutError(Exception):
    """La dispensa non è stata ricevuta come file valido."""


def save_handout(request: APIRequestContext, url: str, folder: Path) -> bool:
    """Salva un allegato e indica se è stato scritto un nuovo file."""
    if not is_handout_url(url):
        raise HandoutError("indirizzo della dispensa non previsto")
    path = urlsplit(url).path
    filename = PurePosixPath(unquote(path)).name
    name = re.sub(r"[^a-zA-Z0-9._-]+", "-", filename).strip(".-") or "dispensa"
    stem, suffix = os.path.splitext(name)
    identifier = sha256(path.encode()).hexdigest()[:10]
    destination = folder / f"{stem[:144]}-{identifier}{suffix[:16]}"
    if destination.is_file() and not destination.is_symlink() and destination.stat().st_size > 0:
        return False

    response = request.get(url, timeout=15_000, max_redirects=0)
    try:
        if not response.ok:
            raise HandoutError(f"risposta HTTP {response.status}")
        body = response.body()
        content_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if not body or content_type in {"text/html", "application/xhtml+xml", "application/json"}:
            raise HandoutError("il portale non ha restituito un file")
        if suffix.lower() == ".pdf" and not body.startswith(b"%PDF-"):
            raise HandoutError("il contenuto ricevuto non è un PDF")
    finally:
        response.dispose()

    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=folder, prefix=".dispensa-", delete=False) as temporary:
        pending = Path(temporary.name)
        try:
            temporary.write(body)
            temporary.flush()
            try:
                os.link(pending, destination)
            except FileExistsError:
                if destination.is_file() and not destination.is_symlink() and destination.stat().st_size > 0:
                    return False
                raise
        finally:
            pending.unlink()
    return True
