#!/usr/bin/env bash
set -euo pipefail
umask 077

project_dir="$(cd -- "$(dirname -- "$0")/.." && pwd)"
install_dir="${AUTODL_BACKUP_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/autodl-backup}/venv"
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else "AutoDL-Backup requires Python 3.9+")'
python3 -m venv "$install_dir"
"$install_dir/bin/python" -m pip install "$project_dir"
printf 'CLI: %s\n' "$install_dir/bin/autodl-backup"
