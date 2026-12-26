#!/usr/bin/env bash
set -euo pipefail

# Resolve the directory containing this script so relative paths always work
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
venv_dir="${script_dir}/.venv"

# Create the virtual environment and install dependencies only on first run
if [[ ! -x "${venv_dir}/bin/python" ]]; then
  python3 -m venv "${venv_dir}"
  "${venv_dir}/bin/pip" install --upgrade pip
  "${venv_dir}/bin/pip" install -e "${script_dir}[dev]"
fi

# Replace the shell process with Python and forward all parameters verbatim
exec "${venv_dir}/bin/python" -m fiscal_assistant.cli "$@"
