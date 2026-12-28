# 性能基线报告

```sh
uv run --locked mozia-infer report examples/reports/matrix/raw -o report.json
uv run --locked mozia-infer report report.json -o report.html
```

`raw/` 存放明细，CLI 聚合为[统计报告](../examples/reports/matrix/report.json)，Jinja2 只展示统计结果。示例使用模拟数据。单独复制 `report.json` 即可重新渲染；浏览器可直接打印 HTML 为 PDF。报告不生成评价或建议。

## 产物与兼容性

- 标准 `run` 矩阵在任务目录生成 `raw/inference-perf.json` 索引和 `raw/case-*/` 下的引擎原始结果、逐请求指标、日志及引擎实际导出的时序。引擎配置和运行校验文件仍按原路径保存。自定义原生 `load.stages` 没有统一矩阵坐标，沿用原执行流程。
- 默认请求引擎输出 `computed_metrics`，不请求保存提示词、回复及流式正文。引擎时间由秒转毫秒。缺少明细时仅使用原生汇总中可用的指标；未取得的 Prefill、MTP 或硬件数据不推算。引擎原始监控文件仅归档，资源图使用标准化的 `resources` 数据。`keep_raw: false` 在报告生成后清理成功用例的逐请求和时序文件，此时应以 `report.json` 重建 HTML，不保证从残留原始文件恢复全部统计。
- [标准化原始目录](../examples/reports/matrix/raw) 用 `benchmark.json` 记录元数据和轮次，用 `requests.jsonl`、`monitor.jsonl` 分别存逐请求数据与设备时序。每行以目标输入、输出、并发及从 1 开始的 `round` 关联到轮次，实际数据在 `data` 内。保留原始目录时注意访问权限，不要把它作为对外报告分享。
- `mozia-infer report 旧版矩阵.json -o 新目录` 可一次导出以上标准化目录和两份报告。旧版 `-o 文件.html` 保持兼容。目录模式拒绝覆盖已有目录。
- [统计 Schema](../src/mozia_infer/reports/schemas/matrix-report.schema.json) 为 `matrix-report-1.0.0`。`totals` 为工况与轮次统计，`points` 为每工况的速率、延迟分布、设备与引擎统计、MTP 及 Pareto 标记，`usage` 为跨工况的设备统计和覆盖范围。统计文件不含逐请求数据、逐 token 间隔或原始采样序列。

## 原始数据约定

- [JSON Schema](../src/mozia_infer/reports/schemas/matrix.schema.json) 定义 `matrix-1.0.0`。`demo` 标识模拟数据。`info` 与部署验收共用基础信息，启动命令与环境变量在写入 JSON 前应先脱敏。
- `config` 固定一套来源、版本、数据集、缓存与预热策略，负载为固定并发闭环。不同工具或策略分文件记录。
- `points` 由测试者指定。目标输入 token、目标输出 token、并发构成唯一工况，重复测试追加到 `rounds`。不同输出长度分组统计，不补测点。基础信息与测试结果始终展示，性能矩阵、性能曲线和资源利用率按可用数据生成。单路数据纳入并发为 1 的工况。
- `requests` 为正式请求数，未执行时填计划数。`ok` 要求所有请求成功，`partial` 至少一个成功但未全部成功，两者在 `successful` 中逐条记录成功请求。`partial`、`oom`、`timeout`、`request_error`、`not_run` 在结果表中标注状态，不参与基线统计。
- `resources` 按轮次及设备记录，需设置 `config.sample_interval_s`。数组为等间隔观测；整数计数器填本轮增量。资源页按设备汇总有采样的成功轮次，展示利用率、功耗及容量占用。逐轮明细及其他指标保留在输入 JSON 中。
- 并发曲线固定目标输入和输出长度。每档 GPU 利用率取成功轮次所有卡的采样均值；单卡峰值显存取其中最高实测值，MiB 除以 1024 转为 GiB。每项指标至少两个并发档位有数据才展示，缺测和失败处断线，不插值。

## 统计口径

- 延迟分布按工况对比 P50、P95、P99。仅 P95 使用色条。样本不足 100 时最近秩 P99 即样本最大值，加星号提示，不代表稳定的线上尾延迟。
- 资源覆盖按设备与指标分别统计。有成功轮次采到该指标的工况计一次，分母为报告中全部工况数。重复轮次不重复计数，失败轮次不计入覆盖。
- 吞吐扩展效率以相同目标输入与输出长度、并发为 1 的实测输出吞吐为参照。理论值为该参照乘以并发数；缺少单路结果不绘制理想线。理论值不代表已成功执行。
- 吞吐与单路性能权衡仅比较同一输入和输出长度的工况。横轴按并发数从低到高等距排列，纵轴为输出吞吐，每路 Decode 标在对应档位下方。折线只连接相邻有效档位，蓝点标记每路 Decode 与输出吞吐的 Pareto 前沿，不自动推荐并发数。
- 引擎按设备标识、工况和成功轮次统计。`kv_pct`、`waiting` 取已采样峰值，`preemptions` 填每轮窗口增量，仅成功轮次均有该设备计数时求和；缺测不等于零。
- MTP 仅在 `config.mtp_enabled` 为 `true` 时展示。`rounds[].mtp` 填正式窗口的 `draft_tokens`（草稿 token 数）、`accepted_tokens`（被接受的草稿 token 数）和 `verification_steps`（按序列计的非空草稿验证次数）。各成功轮次计数先求和，接受率为接受数除以草稿数，平均接受长度为接受数除以验证次数，不含额外 token。无草稿或部分成功轮次缺少计数时显示缺测；不使用通用 `acceptance_pct` 采样均值代替。

单点、单一输入长度和完整矩阵均在测试结果中展示 Prefill、每路 Decode 和四类服务吞吐。缺少引擎 Prefill 计数时显示 `—`，不以输入吞吐替代。

`duration_s` 从首个正式请求发出到末个请求结束，含失败等待，不含预热。输入、输出、总吞吐分别用成功请求实际输入 token 总数、输出 token 总数、两者之和除以该时长。请求吞吐为成功请求数除以该时长。

Prefill 为引擎实测 `prefill.tokens × 1000 / prefill.execution_ms`，不从首字延迟推算。`decode_ms` 为首个输出 token 到最后一个的时长，令间隔数为实际输出 token 数减一。仅间隔数与时长均为正时，计算每路 Decode（间隔数 × 1000 / 时长，按请求取均值）与 TPOT（时长 / 间隔数）。

吞吐及每路速度跨成功轮次取中位数。效率为输出吞吐除以同输入输出的单路输出吞吐与并发的乘积。TTFT、E2E 和 TPOT 按请求统计；ITL 按实际 token 间隔统计，不用流式分块时间代替。合并成功轮次中同类原始样本后，按升序第 `ceil(p × 样本数)` 项取分位数，单位为毫秒。
