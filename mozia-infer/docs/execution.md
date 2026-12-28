# 独立执行器与验收

在 `mozia-infer` 目录执行。仅安装使用的组件；不要将外部引擎装入 CLI 环境。

```bash
uv sync --locked
uv venv --python 3.12 .venv-perf
uv pip install --python .venv-perf/bin/python 'inference-perf==0.7.1'
uv venv --python 3.12 .venv-eval
uv pip install --python .venv-eval/bin/python 'evalscope==1.16.0'
export INFERENCE_PERF="$PWD/.venv-perf/bin/inference-perf"
export EVALSCOPE="$PWD/.venv-eval/bin/evalscope"
uv run --locked mozia-infer config validate examples/delivery.yaml
uv run --locked mozia-infer environment examples/delivery.yaml
uv run --locked mozia-infer run examples/delivery.yaml --format json
```

设置 `MODEL_URL`、`MODEL_NAME`、`MODEL_TOKENIZER`，凭据用 `MODEL_API_KEY`。配置路径相对 YAML 所在目录。示例仅启用基础验收，按需打开其他任务。只跑精度时启用 `accuracy` 后执行 `mozia-infer run examples/delivery.yaml accuracy`；已启用的部署验收仍优先执行，失败阻断后续任务。

## 性能与容量

Inference Perf 原生 `load.sweep` 不能与 `stages` 或手动档位混用。探测会突发发压，`num_requests` 是探测请求数，不是全程速率上限。只在获准的隔离环境启用。不能接受突发时使用固定档位。`options.slo` 和 `report.goodput.constraints` 二选一，延迟单位秒。

扫描按目标速率从高到低复验实际达标档位。成功率和联合达标率均以全部提交请求为分母。复验还要求请求数量、实际速率和发送跨度达标；`capacity_rps` 为通过复验的目标档，实际值看 `achieved_rate`。业务下限由 `target_rps` 指定。保留原生 validation.json；仅对原生动态档位被误报为声明零档的特定错误，按实际文件、档位数和请求总量重新核验。

可选在 `capacity.options` 下增加 `overload: {rate: 20, max_rate: 20, seconds: 30, window_seconds: 30, windows: 2}`。该上限只约束追加的过载档。过载和恢复共用一次引擎运行，过载档只记录服务质量，实际负载不足视为无效。恢复档回到复验速率，连续窗口须达标。这里验证的是请求质量，不证明进程无重启或无需人工干预。原有 `stress` 为独立兼容模式。

连续长稳用单次发压，按首个调度时间对齐窗口，按请求开始时间归窗。逐窗核对实发与调度数，单独校验全程请求总量。空窗或窗口外的请求使测试无效。`max_drift` 限制各窗平均延迟和「成功数 / 调度数」相对首窗的最大变化，随机到达造成的原始 RPS 波动仅记录。长任务需要额外留出排队、写盘和退出时间，先以小规模评估逐请求文件的内存和磁盘成本。

## 精度回归

`accuracy` 使用 OpenAI 兼容服务与规则评分，支持 `gsm8k`、`mmlu`、`cmmlu`、`ifeval`。默认下载数据集；离线目录用 `local_paths: {gsm8k: ./data/gsm8k}`，本地模式禁用 few-shot。题集请固定版本。首次未给下限时仅记录，不代表质量达标。

追加 `min_scores: {gsm8k: 0.8}` 或 `baseline: ./reference/accuracy.json` 与 `max_drop: 0.01`；同时指定时取较严下限。分数为 0 到 1，下降 0.01 表示一个百分点。比对主指标、样本数、题面与参考答案指纹、引擎版本、随机种子和生成配置。中途报错、缺题或口径不同不通过；这是任务分数回归，不是逐 token 数值对拍。

## 可选监控与交付物

使用已有 Prometheus 与 Exporter。添加顶层配置，每条查询需返回唯一时间序列，查询范围为任务执行起止时间，包括进程启动与结果处理。示例标签必须替换为真实实例。

```yaml
monitoring:
  url: http://127.0.0.1:9090
  step_s: 15
  required: true
  queries:
    主机内存可用量（字节）: 'node_memory_MemAvailable_bytes{instance="host:9100"}'
    GPU 利用率峰值（%）: 'max(DCGM_FI_DEV_GPU_UTIL{instance="host:9400"})'
```

监控缺测不补零。`required` 检查查询点是否齐全，不验证 Exporter 的业务值。不要在 URL 或查询中写凭据。原始结果可能含题面和响应，归档限内部使用。

`run` 的各任务目录包含 `run-summary.json`（或 YAML）、`report.json` 与自包含 `report.html`。`raw/prometheus.json` 保存时序，精度目录保存 `accuracy.json`、`raw/reports` 和 `raw/reviews`。性能原生证据见 `performance-summary.json` 的各 case 目录。模拟引擎不产出 token 时仅提供请求级统计。离线重绘和归档验证无需安装引擎：

```bash
mozia-infer report ./results/RUN/accuracy/report.json -o ./accuracy.html
mozia-infer verify ./results/RUN.zip
```
