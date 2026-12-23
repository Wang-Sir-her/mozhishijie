# mozia-infer

本地模型部署验收与性能测试 CLI。Python 3.10+，依赖 PyYAML。使用 uv 可根据 uv.lock 安装。

```bash
uv sync --locked
uv run mozia-infer config init
uv run mozia-infer config validate
uv run mozia-infer environment --skip-target
uv run python -m unittest discover -s tests -v
```

也可以用 python -m pip install -e . 安装，随后直接执行 mozia-infer。迁移到 src 布局后请重新安装。示例见 [examples/mozia-infer.yaml](examples/mozia-infer.yaml)。

修改服务地址和模型名后，用 mozia-infer accept 执行部署验收。用 mozia-infer run mozia-infer.yaml 批量执行启用项。配置初始化时仅启用 accept。性能测试需要单独安装 inference-perf 并在 YAML 中启用对应项，配置其负载与数据。当前配套引擎要求 Python 3.12+，可以通过 execution.inference_perf_command 指向独立环境中的可执行文件。

```bash
mozia-infer accept mozia-infer.yaml --format json
mozia-infer run mozia-infer.yaml matrix
mozia-infer archive results --output results.zip
mozia-infer verify results.zip
```

结果写入 stdout，命令诊断写入 stderr。退出码 0 表示成功，1 表示检查或测试失败，2 表示输入或文件操作错误。外部引擎的输出保存在对应任务的 stdout.log 和 stderr.log。运行目录可能包含模型输入和凭据，请在分享归档前检查内容。

[目录职责与迁移说明](docs/architecture.md)
