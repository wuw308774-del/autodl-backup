# AutoDL-Backup

[English](README_EN.md)

AutoDL-Backup 通过 BaiduPCS-Go 将数据集、模型权重、实验日志和代码从 AutoDL 及其他 Linux 服务器直接备份到百度网盘。运行环境为 Python 3.9+，无需 GPU 或图形桌面。

## 在 AutoDL 服务器启动工作台

登录服务器终端，在数据目录之外执行以下命令。

~~~bash
git clone https://github.com/wuw308774-del/autodl-backup.git
cd autodl-backup
bash scripts/start.sh --source /root/autodl-tmp
~~~

首次启动会安装 Python 依赖。若提示安装 BaiduPCS-Go，输入 `y` 确认。后续进入项目目录，执行最后一行即可。可将 `--source` 改为自己的数据目录。

在电脑上将 SSH 本地端口 8765 转发到服务器的 `127.0.0.1:8765`，然后在浏览器打开服务器终端打印的完整链接。点击「连接百度网盘」，左侧选来源，右侧选目标，核对路径后点击「开始传输」。文件从服务器直接传到网盘。[端口转发与登录步骤](docs/web-quickstart.md)

## 命令行方式

在项目目录执行以下命令。Ubuntu 可能需要先安装系统的 python3-venv 软件包。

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

已有兼容的客户端可直接放在 PATH 上。也可以在虚拟环境中运行 `python -m pip install .`。安装器使用 BaiduPCS-Go v4.0.2 的 Linux x86_64 或 aarch64 上游发行包及其 SHA-256。 [上游发行页](https://github.com/qjfoidnh/BaiduPCS-Go/releases/tag/v4.0.2)

目标目录接收源目录的内容。备份前用 `scan --paths` 核对隐藏文件和默认排除项。用可重复的 `--exclude` 指定相对 POSIX 路径或名称通配符。目录符号链接、文件符号链接、常见缓存和认证文件会跳过。状态和日志默认位于 `~/.local/state/autodl-backup`，可用 `AUTODL_BACKUP_STATE_DIR` 修改。

## 第一阶段功能

- `doctor` 检查 cgroup 资源限制、数据盘、客户端版本与参数，以及百度服务 TCP 连通性。
- `scan`、`plan` 统计数据和给出候选并发。`backup` 支持 `direct` 和 `auto`，当前均直接上传。
- `tasks`、`status`、`logs`、`pause`、`report` 查看任务状态，跟踪后台日志，在批次边界暂停和查看失败文件。
- 独立子进程和 SQLite 保留任务状态、文件级回执和日志。阶段一的成功表示上游客户端确认了文件上传。远端大小与哈希校验、文件级续跑、TAR、混合备份和恢复属于后续阶段。

## 登录和故障处理

认证使用权限受限的独立配置。交互登录由上游客户端处理。Cookie 方式为可选项，采用隐藏输入并提示进程参数暴露风险。 [认证指南](docs/authentication.md)

目录错误 -9 可能由不同原因引起。程序逐级创建目标路径，默认启用 `--norapid`，并对部分可恢复错误做有限重试。目标存在同名文件时，上游采用跳过策略，工具将其记为冲突。已存在的目录可以复用。 [故障排查](docs/troubleshooting.md)

[架构](docs/architecture.md) · [测试与性能评估](docs/benchmark.md)

本项目依照 [MIT](LICENSE) 授权。感谢 [BaiduPCS-Go](https://github.com/qjfoidnh/BaiduPCS-Go) 的开发者。AutoDL-Backup 是社区项目，与 AutoDL 或百度网盘无官方隶属关系。
