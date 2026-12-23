# mozia-infer 目录职责

项目使用 src 布局。安装入口 mozia-infer 对应 mozia_infer.cli:main。

| 文件 | 职责 |
| --- | --- |
| cli.py | 解析命令、格式化输出、设置退出码 |
| config.py | 配置模型、读取、合并、校验和模板生成 |
| environment.py | 本地依赖、设备数量及逐卡显存门槛、外部命令、输出目录和服务预检查 |
| hardware.py | 用 nvidia-smi、rocm-smi 或独立 PyTorch 进程识别设备并统一显存单位 |
| runner.py | 校验任务选择、统一批次目录、分发任务、写执行摘要 |
| executors/acceptance.py | OpenAI 兼容接口客户端、三项基础和八项扩展验收 |
| executors/performance.py | 生成五种负载计划，调用 inference-perf，判定阈值和记录明细 |
| artifacts.py | 解析结果目录、日志脱敏、写 JSON/YAML、生成 ZIP 和文件清单 |
| validation.py | 核对请求数、分阶段汇总、吞吐、延迟、SLO、引擎校验结果和 ZIP 内容 |

accept 和 run 共用验收逻辑。run 负责预检、执行顺序、跳过与中断状态、报告一致性及归档复核。单个用例直接写入项目目录，多用例按 case-0001 等目录隔离。performance-summary.json 记录参数、阈值判定、逐阶段数据和测试结论。verify 使用归档内的清单检查文件完整性。

相对输出路径按配置文件目录解析，该目录也是引擎工作目录。性能引擎由 PATH 或显式命令定位。单元测试位于 tests/unit，集成测试位于 tests/integration，模拟命令位于 tests/fixtures。

## Python 调用迁移

原 executor.run_test、executor.run_tests、acceptance.run_acceptance 统一从 mozia_infer.runner 导入。原 archive.archive_results 和 archive.verify_archive 分别从 mozia_infer.artifacts 和 mozia_infer.validation 导入。配置对象和加载函数统一从 mozia_infer.config 导入。
