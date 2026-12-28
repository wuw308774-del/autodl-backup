#!/usr/bin/env bash
set -euo pipefail
umask 077

project_dir="$(cd -- "$(dirname -- "$0")/.." && pwd)"
install_dir="${AUTODL_BACKUP_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/autodl-backup}/venv"
cli="$install_dir/bin/autodl-backup"

if [[ ! -x "$cli" || ! -x "$install_dir/bin/python" || "$project_dir/pyproject.toml" -nt "$cli" ]] ||
   [[ -n "$(find "$project_dir/src/autodl_backup" -type f ! -name '*.pyc' -newer "$cli" -print -quit)" ]]; then
    bash "$project_dir/scripts/install.sh"
fi

exec "$cli" web --install-backend "$@"
