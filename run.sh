#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
venv_python="$project_dir/.venv/bin/python"
if [[ ! -x "$venv_python" ]] || ! "$venv_python" -c 'import ai_corsi_agent' >/dev/null 2>&1; then
    printf 'Ambiente assente o incompleto. Esegui "%s/install.sh".\n' "$project_dir" >&2
    exit 1
fi

exec "$venv_python" -m ai_corsi_agent "$@"
