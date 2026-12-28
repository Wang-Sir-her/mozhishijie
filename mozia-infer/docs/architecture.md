# mozia-infer 架构与扩展

## 数据流

`CLI → Runner → 任务工作流 → raw/ → analyze → report.json → report → report.html`

批次先预检，再按注册表选择任务及阻断规则。实际执行和采集完成后再生成报告，避免渲染影响下一次测量。实时判定用于停止加压、选择复验档、验收阻断和失败退出，不依赖模板。离线统计不重新调用模型、压测引擎或 Prometheus。

## 模块边界

以下路径相对 `src/mozia_infer/`。

| 模块 | 职责 |
| --- | --- |
| `core/` | 配置与结果类型、执行契约、错误、基础校验和脱敏；不反向导入注册表 |
| `config/` | YAML 解析、合并、环境变量替换，调用注册的参数校验 |
| `registry.py` | 组装任务、依赖引擎、前置验收与阻断策略 |
| `runner.py` | 批次生命周期、预检、顺序、取消、证据、交付与归档 |
| `workloads/` | 负载计划、场景规则和按观测选择下一档的策略 |
| `workflows/` | 协调执行器与实时分析；不渲染报告 |
| `executors/` | `acceptance` 执行确定性验收，`inference_perf` 和 `evalscope` 调用独立进程 |
| `collectors/` | 硬件探测与 Prometheus 时间序列采集 |
| `analysis/` | 指标、分窗、分位数、精度基线、报告数据和证据校验；不导入执行器或 Jinja2 |
| `reports/` | `renderer.py` 读取报告，`templates/`、`assets/`、`schemas/` 管理模板、资源、数据契约 |
| `infrastructure/` | HTTP、子进程组、文件、归档与完整性验证 |

旧的 `performance/`、`acceptance/` 和若干单文件入口仅用于导入兼容。新增实现使用新路径。旧版矩阵的原始数据转换命令保留在 `reports/bundle.py`，新流程优先用 `analyze`。

## 执行与重建

```sh
mozia-infer environment config.yaml
mozia-infer run config.yaml --no-report --format json
mozia-infer analyze "$TASK/raw" -o "$TASK/report.json"
mozia-infer report "$TASK/report.json" -o "$TASK/report.html"
mozia-infer archive "$BATCH" --output delivery.zip
mozia-infer verify delivery.zip
```

`BATCH` 是批次目录，`TASK` 是其中单个任务目录。`raw/run.json` 使用 `mozia.raw/1`，记录窗口、参数、引擎结果定位和现场决策。验收读取 `checks.json`；精度读取 `evaluation.json`、`reviews/`、`reports/`；性能读取每个工况的 `settings.json`、原生汇总和逐请求文件。监控读取 `prometheus.json`。复算可复制整个 `raw/` 到另一台机器，不得仅复制清单。旧版没有清单的原生矩阵兼容 `inference-perf.json`；其他旧版任务需保留原报告。

`--no-report` 不删除原始文件，不禁止第三方引擎写出自己的结果。默认生成报告时，`keep_raw: false` 会在成功交付后清除引擎逐请求等明细，不能保证再次完整复算。需要追溯时保持默认 `true`。原始资料仅限内部使用。

任务状态见 `run-summary.json` 或 YAML。报告单独失败会记录 `report` 错误并使批次非零退出，不将任务改判为模型失败。归档校验只证明文件完整，不代表业务达标。POSIX 下取消外部测试会终止整个进程组，等待后回收。

## 扩展和验证

新增性能策略实现 `workloads/common.py` 的 `Strategy`，加入 `workloads/catalog.py`。新增验收项在 `executors/acceptance/` 编写检查并登记到 `checks.py`。新的引擎以 `core/contracts.py` 的 `Context` 接收输入，在注册表组装，不在 Runner 写专用分支。专用判据和报告字段由分析层实现。

运行 `uv run --locked python -m unittest discover -s tests`。依赖方向由 `tests/unit/test_boundaries.py` 检查，离线重建、模板故障隔离和 POSIX 子进程取消见 `tests/integration/test_pipeline.py`。
