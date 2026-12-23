# 大模型推理服务部署能力验收报告

运行目录为 mozia-infer。报告独立读取约定的 JSON，不读取当前机器环境、不发起服务请求、不调用模型。测试执行器的原始结果与本输入约定不同，不能直接替换。运行下方命令可从[模拟 JSON](../examples/reports/acceptance.json) 在本地生成样张。

```sh
uv run --locked mozia-infer report examples/reports/acceptance.json -o acceptance.html
```

渲染代码和用例集位于 `src/mozia_infer/reports/`。所有报告只填入可核验的配置、观测、固定判据和确定性统计。不得补写背景说明、失败分析和优化建议。缺失不推断。

在浏览器中打开输出文件，点击「导出 PDF」，选择 A4、原始比例、关闭浏览器页眉页脚。离线脚本 `paginate.js` 在浏览器中按 A4 实际行高分页，保留章节起页，续页使用紧凑页眉并复用表头。目录在分页后生成。不要禁用 JavaScript。

## 采集与导出

在项目目录执行以下命令。示例使用 MODEL_URL 指定对话服务，用 MODEL_NAME 指定部署名。SGLang 的工作节点与路由地址可分别设置。

```sh
uv sync --locked
export MODEL_URL=http://127.0.0.1:31002
export MODEL_NAME=deepseek-v4.1-flash
uv run --locked mozia-infer run examples/report-accept.yaml --sglang-info http://127.0.0.1:30000
```

- `accept` 在验收目录写入报告，`run` 在批次的 `accept/` 下写入，并按批次配置归档。原执行摘要为 `acceptance-report.json` 或 YAML。将 `acceptance.json` 交给 `report` 可以离线重建 HTML。旧摘要缺少结构化观测，需重新运行验收采集。
- 本机回环地址使用执行节点的设备、操作系统、CPU 与内存信息。多机部署的设备数按当前节点统计。`--sglang-info` 可选，只从指定节点读取引擎版本、上下文、最大并发序列、并行参数及量化方式。仅在本机运行 `accept` 时会重新探测硬件。
- 可选参数 `--report-info deployment.json` 接收下文 `info` 的字段对象，例如 `{"image":"my-serve:1.0","parameters":"32B"}`。请预先脱敏，变量按白名单过滤。模型名称、测试时间、工具版本由采集器填写。显式节点探测值优先，模型列表中的最大上下文优先级最高。
- 默认基础请求可提供模型列表、对话、SSE 和用量统计。示例另测缺参响应、算术、多轮、整数结构、库存工具、工具选择、并行工具、工具回传、思考开关、生成上限、字符、异常恢复及 16 路隔离。实际数据取决于服务提供的字段。报告记录每项耗时与结构化结果，默认省略原始提示词和模型原文。
- 命令退出码反映配置中的检查。报告按套件的独立判据和 43 项分母统计。缺失结束原因可使报告中的对话项失败。只有 16 路隔离符合套件的并发要求。证据不足时可在原执行摘要中查看异常。需要 SDK、其他协议、媒体样本或服务端跟踪的用例可以按下述规范补充观测后再次渲染。

## 采集覆盖范围

下表按 `accept-2.0.0` 的用例键列出 `report-accept.yaml` 可采集的 17 项。实际报告只记录证据完整的用例。

| 章节 | 示例可采集 | 仍需其他用例或服务端证据 |
| --- | --- | --- |
| 接口兼容性 | models、chat、openai-stream、openai-usage、openai-error | openai-sdk、messages、anthropic-stream、anthropic-usage、anthropic-sdk、anthropic-error |
| 功能验收 | dialog、history、schema、single-tool、select-tool、parallel-tool、tool-return、thinking | image、audio、video、effort |
| 生成控制 | limit | temperature、top-p、top-k、seed、penalty、stop、stream-stop、eos、stop-choice |
| 边界与可靠性 | unicode、isolation、recovery | context、needle、overflow、loop、cache、cancel、after-limit |

本机硬件探测、模型列表与 SGLang 节点信息可提供设备型号、数量、单卡显存、CPU、内存、操作系统、推理引擎、模型名、量化方式、上下文、并发序列、并行策略、时间和工具版本。驱动版本取决于硬件探测结果。可通过 `--report-info` 补录驱动、运行时、参数量、权重精度、镜像、脱敏启动命令和允许展示的环境变量。

## 输入约定

`examples/reports/acceptance.json` 展示的是报告所需字段，不是现有 CLI 的输出协议。生产数据从空的 `results` 开始填写，不能直接拿样张里的通过记录作默认值。

- `demo`：必填布尔值。模拟数据为 `true`，每页标记；真实记录才可填 `false`。
- `service`、`scenario`、`date`：受测服务、场景、报告日期（YYYY-MM-DD）。封面使用简短展示名，详细版本和配置在 `info` 中填写。
- `suite`：与 `suite.json` 的 `version` 一致。套件按章节、分类、用例名组织，依次保存展示名、测试输入摘要和预期结果。修改判据时发布新版本。此清单定义报告内容，不是测试执行脚本。
- `info`：硬件、软件、模型、部署、测试五组共 21 个可选输入，另由套件提供用例集版本。见 `examples/reports/acceptance.json`。缺省或 null 显示「未采集」。旧样张的扩展字段不再接受。
- `info.environment`：仅传入受测服务显式设置的部署变量，按变量名和单行字符串组成对象，如 `{"OMP_NUM_THREADS":"12"}`。不读取渲染进程的环境。仅展示 `PUBLIC_ENV` 中名称和格式均匹配的值，其余值隐藏；空对象显示「无」。不要传入凭据或完整环境转储。
- `gpu_count`、`context`（服务生效的最大上下文）、`max_sequences`（配置的最大并发序列数）填正整数，`vram_gib`、`memory_gib` 填正数。`startup` 保留脱敏的完整启动命令。单位写在标签中，不在数据值中附加解释或推断。模拟命令仅供排版。
- `disabled`：验收前声明的不适用用例键列表。未启用项不得同时提交结果。
- `results`：按 [JSON Schema](../src/mozia_infer/reports/results.schema.json) 校验。`accept-2.0.0` 不接受旧版结果文本。`pass` 和 `fail` 必须携带用例专属的 `actual` 对象；字段名、类型、范围和枚举固定，不接受额外字段。缺失用例计未执行，显式 `not_run` 只填状态。
- `results.<用例键>.observations`：可选逐次证据数组。请求参数使用 `parameters` 对象。仅 `raw_input`、`raw_output`、`expected_output`、`error_message` 存放输入、输出、标准答案和错误原文，`evidence` 填归档相对路径。逐次证据不重复计入用例总数。

以下是 `results` 的片段。标签、单位、布尔值显示方式由 `measurements.j2` 定义，正文与附录共用。不要从旧版中文描述猜测字段值。

```json
{
  "limit": {"status":"pass", "actual":{"output_tokens":32,"finish_reason":"length"}},
  "isolation": {"status":"pass", "actual":{"requests":16,"completed":16,"matched":16,"cross_contamination":0}},
  "effort": {"status":"not_run"}
}
```

所有输入必须在采集端先脱敏，尤其是命令、环境、URL、提示词和返回内容。报告只对常见凭据格式做额外遮挡，不保证识别自定义密钥。只存放允许交付的内容，大型输入、二进制附件、原始日志独立归档，用 `evidence` 记录定位信息。

状态由外部固定测试判据产生。报告不读取主观评价，不从文本推断状态。汇总按未通过、未完成、通过的优先顺序判定；全部未启用时标记「未启用」。通过率为通过数除以已启用数，分母为零显示「—」。附录包括所有用例。
