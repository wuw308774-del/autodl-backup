# 快速开始

准备 Python 3.9+、可访问百度服务的 Linux 服务器以及一个小型的非敏感样例目录。在项目根目录执行下列命令。

~~~bash
bash scripts/install.sh
. "$HOME/.local/share/autodl-backup/venv/bin/activate"
autodl-backup install-backend
autodl-backup doctor --source /path/to/small-sample
autodl-backup login --method interactive
autodl-backup scan --source /path/to/small-sample --paths
autodl-backup backup --source /path/to/small-sample --destination /AutoDL_Backup/phase1-test --background
autodl-backup status
autodl-backup logs --follow
~~~

将 `/path/to/small-sample` 换成样例路径。真实网盘测试请选用明确授权的账号与单独的远端目录。目录中的入选文件按相对路径上传，空目录通过创建目录命令保存。

`status` 的 `SUCCESS` 表示每个文件均有上游成功回执。真实数据迁移仍需在网盘核对内容并保留原始副本，直至完成适用的远端校验。任务排查见 [故障排查](troubleshooting.md)。
