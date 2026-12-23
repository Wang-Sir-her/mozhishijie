# mozia-infer 目录职责

项目使用 src 布局。安装入口 mozia-infer 对应 mozia_infer.cli:main。

| 文件 | 职责 |
| --- | --- |
| cli.py | 解析命令、格式化输出、设置退出码 |
| config.py | 配置模型、读取、合并、校验和模板生成 |
| environment.py | 本地依赖、外部命令、输出目录和服务预检查 |
| runner.py | 校验任务选择、统一批次目录、分发任务、写执行摘要 |
| executors/acceptance.py | 模型列表、普通对话、SSE 流式验收 |
| executors/performance.py | 构建引擎配置，运行 inference-perf，保存日志和超时信息 |
| artifacts.py | 解析结果目录、写 JSON、生成 ZIP 和文件清单 |
| validation.py | 校验性能摘要和 ZIP 内容 |

运行入口 accept 和 run 配置文件 accept 共用部署验收逻辑。独立验收写入批次根目录，批量验收写入 accept 子目录。性能类型 matrix、capacity、stress、soak、replay 共用外部引擎，负载由各项 inference_perf 配置给出。开启摘要时，成功条件包括进程退出码为 0 和摘要中 successes.count 为正整数。verify 只检查归档完整性。

相对输出路径按配置文件目录解析，该目录也是引擎工作目录。性能引擎由 PATH 或显式命令定位。单元测试位于 tests/unit，集成测试位于 tests/integration，模拟命令位于 tests/fixtures。

## Python 调用迁移

原 executor.run_test、executor.run_tests、acceptance.run_acceptance 统一从 mozia_infer.runner 导入。原 archive.archive_results 和 archive.verify_archive 分别从 mozia_infer.artifacts 和 mozia_infer.validation 导入。配置对象和加载函数统一从 mozia_infer.config 导入。
