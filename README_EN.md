# AutoDL-Backup

[简体中文](README.md)

AutoDL-Backup is a Python 3.9+ CLI for uploading research datasets, model checkpoints, logs, and code directly from Linux or AutoDL servers to Baidu Netdisk. It runs without a GPU or desktop environment.

## Launch the web workbench

Run these commands in your server terminal, outside the directory you plan to back up.

~~~bash
git clone https://github.com/wuw308774-del/autodl-backup.git
cd autodl-backup
bash scripts/start.sh --source /root/autodl-tmp
~~~

Replace the source path with your data directory as needed. The first run installs the Python package and prompts before downloading a missing BaiduPCS-Go client. Forward local port 8765 over SSH to `127.0.0.1:8765` on the server. Open the full URL printed by the server, connect your account, choose a folder in each pane and start the transfer. [Web workbench guide (Chinese)](docs/web-quickstart.md)

## CLI setup and usage

~~~bash
bash scripts/install.sh
. "$HOME/.local/share/autodl-backup/venv/bin/activate"
autodl-backup install-backend
autodl-backup doctor
autodl-backup login --method interactive
autodl-backup auth-status
autodl-backup scan --source /path/to/research --paths
autodl-backup plan --source /path/to/research
autodl-backup backup --source /path/to/research --destination /AutoDL_Backup/research --background
autodl-backup status
autodl-backup logs --follow
~~~

On Ubuntu the system python3-venv package may be required. You can also install with `python -m pip install .` in a virtual environment and use a compatible BaiduPCS-Go from PATH. The backend installer downloads the v4.0.2 Linux x86_64 or aarch64 release and verifies its SHA-256. [Upstream release](https://github.com/qjfoidnh/BaiduPCS-Go/releases/tag/v4.0.2)

## Features and roadmap

Uploads preserve the source contents under the selected destination. Preview them with `scan --paths` and use repeatable `--exclude` patterns. Symlinks, common caches, and known credential stores are excluded. The scanner reports file classes, size distribution, and first- and second-level directory sizes.

The CLI detects cgroup limits, chooses an initial upload configuration, and records tasks in SQLite. A detached worker supports background uploads. Use `tasks`, `status`, `logs`, `pause`, and `report` to inspect and manage jobs. SQLite state and logs default to `~/.local/state/autodl-backup`.

Both `--mode direct` and `--mode auto` upload files directly in this MVP. Success requires client receipts for the selected files. Remote size and hash verification, file-level resumption, TAR batches, mixed mode, and restore are planned for subsequent phases.

## Authentication and troubleshooting

The CLI uses a private, separate BaiduPCS-Go profile. Prefer interactive login. The optional Cookie method reads hidden input and discloses the upstream client's process-argument exposure before login. [Authentication](docs/authentication.md)

Error -9 can have several causes. The uploader creates directories one level at a time, uses `--norapid` by default, and retries selected transient failures. Existing files are treated as conflicts and existing directories are reused. [Troubleshooting](docs/troubleshooting.md)

[Architecture](docs/architecture.md) · [Test and benchmark notes](docs/benchmark.md)

AutoDL-Backup is an unofficial community tool. It is licensed under the [MIT License](LICENSE) and calls the separately installed [BaiduPCS-Go](https://github.com/qjfoidnh/BaiduPCS-Go).
