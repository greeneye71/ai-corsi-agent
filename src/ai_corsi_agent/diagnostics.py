"""Registro locale degli stati e delle azioni dell’app."""

import logging
import re
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Iterator

from . import __version__

_URL = re.compile(r"(?:\b[a-z][a-z0-9+.-]*://|\bwww\.)[^\s<>\"']+", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)
_SECRET = re.compile(
    r"\b(?:bearer\s+[^\s,;]+|sk-[a-z0-9_-]{8,}|"
    r"(?:password|token|api[_ -]?key|session[_ -]?id)\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;]+))",
    re.I,
)


def diagnostic_text(value: str, limit: int) -> str:
    value = " ".join(value.split())
    value = _SECRET.sub("[segreto omesso]", value)
    value = _URL.sub("[URL omesso]", value)
    value = _EMAIL.sub("[email omessa]", value)
    return value if len(value) <= limit else value[:limit - 1] + "…"


@contextmanager
def diagnostic_log(path: Path) -> Iterator[None]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=256 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.getLogger("ai_corsi_agent")
    previous_level, previous_propagate = logger.level, logger.propagate
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(handler)
    try:
        logger.info("Avvio applicazione versione=%s", __version__)
        yield
    finally:
        logger.info("Chiusura applicazione")
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate
