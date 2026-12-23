# mozia-infer 目录职责与扩展指南

命令入口是 `mozia_infer.cli:main`。一次 `run` 先读取配置并检查环境，然后按任务顺序执行部署验收和性能测试，最后校验报告并按配置归档。相对输出路径和引擎工作目录以配置文件所在目录为准。

## 按需求定位代码

下表中的路径均相对于 `src/mozia_infer/`。

| 需求 | 文件 | 职责 |
| --- | --- | --- |
| 修改命令行 | `cli.py` | 解析参数、输出文本或 JSON、返回退出码 |
| 修改验收报告 | `reports/` | 校验报告输入，按固定套件汇总用例状态，通过 Jinja2 渲染离线 HTML |
| 新增通用配置 | `config/models.py`、`loader.py`、`validate.py` | 定义数据结构，读取与合并 YAML，校验字段及引擎参数 |
| 新增测试类型或验收项 | `registry.py` | 注册性能策略、基础验收和可选验收，供配置和执行代码共同使用 |
| 检查机器与服务 | `environment.py`、`hardware.py` | 检查命令、目录和目标服务，通过 nvidia-smi、rocm-smi 或 PyTorch 获取设备数量和逐卡显存 |
| 修改服务请求 | `client.py` | 处理模型列表、对话和 SSE 流式响应，供预检、验收和压力恢复探测复用 |
| 修改批次执行 | `runner.py` | 选择任务、组织执行顺序、阻断后续任务、记录中断、汇总与归档 |
| 修改状态与错误分类 | `results.py` | 定义批次任务结果、验收报告、状态和错误类型 |
| 调整输出与归档 | `artifacts.py` | 解析目录、脱敏日志、写入 JSON 或 YAML、生成文件清单和 ZIP |
| 调整结果校验 | `validation.py` | 校验请求计数、阶段指标、吞吐、延迟、SLO、报告一致性和 ZIP 清单 |

## 新增性能任务

`performance/common.py` 定义 `Strategy` 和公共负载生成函数。`performance/engine.py` 启动 inference-perf，控制超时，收集指标并写报告。五种策略各自管理专用参数、用例和判定规则。

| 策略文件 | 主要规则 |
| --- | --- |
| `matrix.py` | 组合输入长度、输出长度和并发数，限制用例数及上下文长度 |
| `capacity.py` | 按速率或并发逐级测试，依据 SLO 达标比例确定容量 |
| `stress.py` | 限制最大速率，失败时停止加压，按配置检查服务恢复 |
| `soak.py` | 按时间窗口运行，计算吞吐和延迟相对首个窗口的变化 |
| `replay.py` | 从轨迹文件生成回放负载，处理回放速度和请求间隔 |

1. 在 `performance/` 下实现 `Strategy` 子类。用 `options` 声明专用字段，在 `validate` 中校验。加载器会校验所有已注册类型，需要必填参数时先判断 `enabled`。
2. 让 `build_plans` 逐个返回用例参数和引擎配置。用户直接配置 `inference_perf.load.stages` 时，引擎采用原生阶段配置。
3. 按需要覆盖 `meets_threshold` 判定单个用例，或覆盖 `evaluate` 汇总任务。用 `failure(ErrorType.THRESHOLD, message)` 等明确指定错误类型。设置 `block_on_failure = True` 可以在任务失败后跳过后续任务。
4. 在 `registry.py` 的 `PERFORMANCE_TESTS` 中把 YAML 任务名映射到策略实例。实例由所有批次共享，每次运行的数据应保存在局部变量或本次报告中。

可运行示例见 `tests/integration/test_runner.py` 中的 `test_new_strategy_needs_only_a_registry_entry`。单用例结果位于任务目录，多用例按 `case-0001` 等目录隔离。查看 `case-result.json` 定位单次失败，查看 `performance-summary.json` 了解整个任务的判定。

## 新增部署验收项

`accept` 和 `run` 共用 `acceptance/__init__.py` 中的执行逻辑。每项检查单独计时，结果写入 `acceptance-report`。

- `basic.py` 检查模型列表、普通对话和流式对话。
- `tools.py` 检查工具调用和结构化输出。
- `thinking.py`、`multimodal.py`、`context.py` 分别检查思考模式、多模态输入和上下文能力。
- `reliability.py` 检查重复输出、并发隔离和异常后恢复。

在对应文件实现 `check(client, options, cwd)`。通过时可返回 `None` 或带有 `message` 的字典，验收失败时可抛出带说明的 `ValueError`。基础检查加入 `BASIC_CHECKS`，可选检查以 `Check(check, validate, options)` 加入 `OPTIONAL_CHECKS`。`validate` 接收选项和目标配置，`options` 声明专用字段名。将可选检查名称写入 YAML 的 `tests.accept.options.checks` 即可启用。集成示例见 `tests/integration/test_acceptance.py`。

## Python 导入与验证

- 从 `mozia_infer.config` 导入配置对象和 `load_config`。从 `mozia_infer.runner` 导入 `run_test`、`run_tests` 和 `run_acceptance`。
- 从 `mozia_infer.artifacts` 导入 `archive_results`，从 `mozia_infer.validation` 导入 `verify_archive`。
- `executors/acceptance.py` 和 `executors/performance.py` 兼容原有导入路径。业务逻辑在 `acceptance/` 和 `performance/` 中维护。

在项目根目录运行 `uv run python -m unittest discover -s tests -v`。`tests/unit` 检查参数及策略规则，`tests/integration` 验证服务和引擎调用，`tests/e2e` 通过 CLI 子进程检查命令、JSON 输出和退出码。`tests/fixtures` 提供模拟引擎。
