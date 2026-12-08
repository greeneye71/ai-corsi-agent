"""Esempi sintetici utilizzabili anche in una copia pulita del progetto."""

from pathlib import Path

_TESTS = Path(__file__).resolve().parent
_RECORDED = _TESTS.parent / "dati da studiare"
_SYNTHETIC = _TESTS / "fixtures"


def read_fixture(number: int, *, synthetic: bool = False) -> str:
    recorded = _RECORDED / f"{number}.html"
    if not synthetic and recorded.is_file():
        return recorded.read_text(encoding="utf-8")
    # 1 e 2 rappresentano lo stesso stato del video nei campioni registrati.
    example = _SYNTHETIC / f"{1 if number == 2 else number}.html"
    return example.read_text(encoding="utf-8")
