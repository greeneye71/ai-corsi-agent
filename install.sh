#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    printf '%s\n' 'Uso: ./install.sh' \
        'Crea o aggiorna .venv, installa le dipendenze Python e prepara Chromium.' \
        'Su Fedora installa anche python3-tkinter se manca.'
    exit 0
fi
if (( $# > 0 )); then
    printf '%s\n' 'Uso: ./install.sh' >&2
    exit 2
fi

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
venv_python="$project_dir/.venv/bin/python"
python=python3
if [[ -x "$venv_python" ]]; then
    python=$venv_python
fi
if ! command -v "$python" >/dev/null; then
    printf '%s\n' 'Installa Python 3 e riprova. La versione minima richiesta è indicata in pyproject.toml.' >&2
    exit 1
fi

if ! "$python" -c 'import tkinter' >/dev/null 2>&1; then
    if ! command -v dnf >/dev/null; then
        printf '%s\n' 'Installa il pacchetto Tkinter per il tuo interprete Python e riprova.' >&2
        exit 1
    fi
    printf '%s\n' 'Installazione di Tkinter tramite DNF…'
    if (( EUID == 0 )); then
        dnf install python3-tkinter
    else
        sudo dnf install python3-tkinter
    fi
    if ! "$python" -c 'import tkinter' >/dev/null 2>&1; then
        printf '%s\n' 'Tkinter è ancora indisponibile per l’interprete Python usato dall’app.' >&2
        exit 1
    fi
fi

if [[ ! -x "$venv_python" ]]; then
    printf '%s\n' 'Creazione dell’ambiente virtuale…'
    "$python" -m venv "$project_dir/.venv"
fi
if ! "$venv_python" -m pip --version >/dev/null 2>&1; then
    "$venv_python" -m ensurepip --upgrade
fi

printf '%s\n' 'Installazione o aggiornamento dal file pyproject.toml…'
"$venv_python" -m pip install --upgrade --upgrade-strategy eager --editable "$project_dir"
printf '%s\n' 'Installazione di Chromium per la versione di Playwright in uso…'
"$venv_python" -m playwright install chromium
"$venv_python" -m ai_corsi_agent --check
printf '%s\n' 'Verifica di Chromium…'
"$venv_python" - <<'PY'
from playwright.sync_api import sync_playwright

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="chromium", headless=True, timeout=10_000)
    browser.close()
PY
printf '%s\n' 'Ambiente pronto. Avvia l’app con ./run.sh.'
