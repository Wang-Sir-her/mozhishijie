# mozia-infer

本地模型部署验收与性能测试 CLI。Python 3.10+，依赖 PyYAML、Jinja2 和 jsonschema。使用 uv 可根据 uv.lock 安装。

```bash
uv sync --locked
uv run mozia-infer config init
uv run mozia-infer config validate
uv run mozia-infer environment --skip-target
uv run python -m unittest discover -s tests -v
```

也可以用 python -m pip install -e . 安装，随后直接执行 mozia-infer。迁移到 src 布局后请重新安装。示例见 [examples/mozia-infer.yaml](examples/mozia-infer.yaml)。

## 首轮 Linux 实机测试

配套的 inference-perf 0.7.1 使用 Python 3.12+。在 mozia-infer 目录中执行以下命令，示例按同级目录安装引擎。将 MODEL_NAME 设为 /v1/models 返回的部署名。使用本地分词器时填写 MODEL_TOKENIZER，鉴权时通过环境变量 MODEL_API_KEY 传入密钥。

```bash
uv venv --python 3.12 .venv-perf
uv pip install --python .venv-perf/bin/python 'inference-perf==0.7.1'
export INFERENCE_PERF="$PWD/.venv-perf/bin/inference-perf"
export MODEL_URL=http://127.0.0.1:8000
export MODEL_NAME=Qwen/Qwen3-8B
uv run mozia-infer config validate examples/smoke.yaml
uv run mozia-infer environment examples/smoke.yaml --format json
uv run mozia-infer run examples/smoke.yaml --format json
```

smoke.yaml 先检查服务并验收普通对话、SSE 流式对话，再以并发 1 发送 2 个性能请求。结果位于 examples/results 下。require_linux 和 require_gpu 检查运行 CLI 的机器，同机部署时可把 require_gpu 改为 true。加速卡检测依次尝试 nvidia-smi、rocm-smi 和 PyTorch。CUDA 版本来自 NVIDIA 驱动输出。verify_tls 用于 Python HTTP 探测与验收，引擎使用自身 TLS 设置。

## DeepSeek 与 PPU 双机验收

使用 [deepseek-ppu.yaml](examples/deepseek-ppu.yaml) 在两个节点分别运行硬件检查。在运行 SGLang 路由的节点执行部署验收。示例默认通过本机 31002 端口调用路由，MODEL_URL 可指定实际地址。

```bash
mozia-infer environment examples/deepseek-ppu.yaml --skip-target
mozia-infer run examples/deepseek-ppu.yaml --format json
```

- execution.accelerator_type 接受 auto、nvidia、amd、ppu。auto 使用首个成功的探测结果。指定设备类型、设置数量或显存下限、开启 require_gpu，任一条件都会强制检查设备。默认配置下缺少设备会显示警告。
- min_device_count 为最低设备数，min_device_memory_gib 对每张检测到的卡分别判定。示例要求每节点至少 8 张 PPU，每张至少 96 GiB。
- hardware_python 指定能导入适配版 PyTorch 的 Python 解释器。相对路径按配置文件目录解析，默认使用 CLI 的解释器。示例可用 HARDWARE_PYTHON 覆盖。探测运行在独立进程，超时 30 秒。
- tests.accept.options.checks 包含 thinking 时，thinking_parameter 默认用 auto，依次验证 enable_thinking 和 thinking。也可直接指定其中一个。验收检查开启和关闭时的可见推理字段或标签、正常结束标志和最终算术答案。报告的 thinking_parameter 记录通过验收的参数名。

## 测试选择

独立执行器、完整示例与判定口径见 [运行指南](docs/execution.md)。验收不依赖外部引擎，性能使用 Inference Perf，精度使用 EvalScope，Prometheus 按需配置。

完整示例 examples/mozia-infer.yaml 默认启用 accept。配置 tests 后只执行列出且启用的项目。修改 enabled 后可在 run 的配置路径后指定项目名。启用 accept 后，批次会先验收，预检或验收失败会跳过后续任务。独立命令 accept 直接执行验收并写报告。使用 run 生成完整批次和归档。

| 项目 | 配置与判定 |
| --- | --- |
| accept | 基础三项为模型列表、对话、流式内容与结束标志。options.checks 可添加下表中的检查 |
| matrix | 对输入长度、输出长度、并发数做笛卡尔积，requests 为每组总请求数 |
| capacity | 按 rates 和 seconds 或 concurrency 和 requests 逐档测试。slo 单位为秒。以达标请求数除以提交请求数，与 min_attainment 比较，报告实测最高合格档位 |
| stress | 递增 rates，max_rate 控制上限，某档失败后停止加压。启用 probe_target 时对真实服务发起恢复探测。压力测试失败会跳过批次剩余任务 |
| soak | 交付使用 continuous: true，一次发压按窗口校验实际负载、错误率和延迟变化。旧模式每窗各启一个进程，有启动间隔 |
| accuracy | EvalScope 规则评分，可指定最低分和同题集回归基线 |
| replay | 使用 trace.csv 的时间戳和输入输出长度生成随机请求。可指定 speed 倍速或 interval_ms 固定间隔。核对回放请求数与行数 |

| 扩展验收 | 检查内容 |
| --- | --- |
| tools / structured | 核对函数名和参数，校验严格 JSON Schema 输出 |
| multimodal | 用 media 指定本地 PNG、JPEG、WebP、WAV、MP3，expected_text 可核对回答中的关键词 |
| thinking / repetition | 对照开关检查服务返回的推理字段或标签，检查列表中的重复行与重复片段 |
| context | 依据 target.context_length 和 usage.prompt_tokens 探测临界请求，验证超限时返回 400、413 或 422 |
| isolation / recovery | 并发核对各自的随机标记，验证无效请求前后的有效对话 |

性能任务的 max_error_rate 默认为 0.01，失败和取消均计入。各档或窗口共用该任务的 timeout_seconds。使用 tests.<类型>.inference_perf 可补充引擎参数。使用原生 load.stages 时按一个引擎任务运行，options 仅可指定 max_error_rate。自定义引擎命令需支持 --config_file。标准入口会额外用引擎解释器校验配置和本地分词器。

## 报告与退出码

标准矩阵运行将原始结果写入 `raw/`，统计指标写入 `report.json`，离线样张写入 `report.html`。执行 `uv run --locked mozia-infer report examples/reports/matrix/report.json -o matrix.html` 可不带原始数据重新渲染。参见[输入格式与指标口径](docs/matrix-report.md)。

执行 `uv run --locked mozia-infer report examples/reports/acceptance.json -o acceptance.html` 生成离线 HTML。该命令使用独立的[验收报告输入格式](docs/acceptance-report.md)，不直接接受 `accept --format json` 的原始结果。示例使用模拟数据，渲染成功不代表验收通过。

run 写入配置快照、环境报告、任务目录、validation-report 和 run 总表。output.format 控制批次与任务报告格式，性能明细使用 JSON。keep_raw 关闭时会删除通过用例的逐请求、逐会话和原始时序明细。output.archive 默认开启，自动创建 ZIP、逐文件复核 SHA-256 并在 ZIP 旁写入 verification.json。手工归档可执行 mozia-infer archive 结果目录，复核可执行 mozia-infer verify 归档路径。归档完整性和测试是否通过分别见校验回执与批次总表。

默认 `run` 在整批测量结束后生成报告。分开执行时，`--no-report` 保留原始数据和实时门禁结果，跳过本工具的报告生成。把下面的 `TASK` 换成具体任务路径，例如 `examples/results/<时间戳>/matrix`。

```sh
mozia-infer run examples/delivery.yaml --no-report --format json
mozia-infer analyze "$TASK/raw" -o "$TASK/report.json"
mozia-infer report "$TASK/report.json" -o "$TASK/report.html"
```

命令结果写入 stdout，诊断写入 stderr。退出码 0 表示成功，1 表示检查、测试或交付失败，2 表示输入或文件操作错误，130 表示中断，143 表示收到 SIGTERM。引擎日志路径见任务摘要。配置快照隐藏密钥、环境变量值和额外命令参数。原始引擎报告可能含请求内容，分享前请检查。

[目录职责、扩展测试与 Python 导入说明](docs/architecture.md)
