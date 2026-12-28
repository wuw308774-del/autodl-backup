# 百度网盘认证

`autodl-backup login` 检查隔离配置里已有的会话。检查需要有效账号、非零配额以及能够列出根目录。空根目录允许文件数和目录数为零。

- `autodl-backup login --method interactive` 启动 BaiduPCS-Go 自带的交互登录。按上游提示完成账号校验。
- `autodl-backup login --method cookie` 使用来自本人百度网盘会话的完整 Cookie 值。CLI 会先告知上游命令行参数暴露风险并询问是否继续，然后隐藏输入。输入应为一行 Cookie 值，其中包含 BDUSS。凭证交给上游进程后，同用户或管理员可能在登录期间读取进程参数。
- `autodl-backup switch-account` 在隔离配置内切换已登录账号。 `autodl-backup logout` 退出当前会话。
- `autodl-backup auth-status` 主动检查当前会话。已有上游独立配置可通过 `AUTODL_BACKUP_PCS_CONFIG_DIR` 指定绝对路径复用。请使用当前用户拥有的私有目录，尤其要避开正在被其他传输工具使用的配置。

默认认证目录为状态目录下的 `pcs`，Linux 目录权限为 0700，配置文件权限为 0600。请通过所在机器的交互终端输入凭证。运行测试和记录故障时使用模拟数据。

关于上游命令和配置路径，参阅 [BaiduPCS-Go README](https://github.com/qjfoidnh/BaiduPCS-Go/blob/v4.0.2/README.md)。
