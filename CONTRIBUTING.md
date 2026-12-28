# 贡献指南

在独立虚拟环境中运行以下检查。

~~~bash
python -m pip install -e '.[dev]'
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
~~~

网络和认证行为使用模拟后端测试。真实网盘测试需要明确授权及单独远端测试目录。提交代码前检查暂存区及发行包中的认证文件、私钥和私人科研资料。
