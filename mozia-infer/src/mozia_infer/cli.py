import argparse
import json
import sys
from pathlib import Path

import yaml

from .artifacts import archive_results
from .config import ConfigError, load_config, render_config, write_example_config
from .environment import run_environment_check
from .results import Status
from .runner import run_acceptance, run_tests
from .validation import verify_archive


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="mozia-infer")
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config", help="manage test configuration")
    sub = config.add_subparsers(dest="config_command", required=True)
    init = sub.add_parser("init")
    init.add_argument("path", nargs="?", default="mozia-infer.yaml")
    validate = sub.add_parser("validate")
    validate.add_argument("path", nargs="?", default="mozia-infer.yaml")
    show = sub.add_parser("show")
    show.add_argument("path", nargs="?", default="mozia-infer.yaml")
    show.add_argument("--format", choices=("json", "yaml"), default="yaml")
    environment = commands.add_parser(
        "environment", help="check the local test environment"
    )
    environment.add_argument("path", nargs="?", default="mozia-infer.yaml")
    environment.add_argument("--format", choices=("text", "json"), default="text")
    environment.add_argument(
        "--skip-target",
        action="store_true",
        help="skip the model service connectivity probe",
    )
    run = commands.add_parser("run", help="execute configured inference tests")
    run.add_argument("--format", choices=("text", "json"), default="text")
    run.add_argument("path", nargs="?", default="mozia-infer.yaml")
    run.add_argument(
        "tests", nargs="*", help="test types to run, defaults to all enabled types"
    )
    accept = commands.add_parser("accept", help="验收模型部署能力")
    accept.add_argument("path", nargs="?", default="mozia-infer.yaml")
    accept.add_argument("--format", choices=("text", "json"), default="text")
    for command in (accept, run):
        command.add_argument("--report-info", type=Path, help="已脱敏的部署信息 JSON")
        command.add_argument(
            "--sglang-info", metavar="URL", help="从指定 SGLang 节点采集部署参数"
        )
    report_parser = commands.add_parser("report", help="从验收报告 JSON 生成离线 HTML")
    report_parser.add_argument("data", type=Path)
    report_parser.add_argument("-o", "--output", type=Path, required=True)
    archive = commands.add_parser("archive", help="archive and checksum test results")
    archive.add_argument("result_directory")
    archive.add_argument("--output", help="zip archive path")
    verify = commands.add_parser("verify", help="verify an archived result package")
    verify.add_argument("archive_path")
    args = parser.parse_args(argv)
    try:
        if args.command in ("accept", "run"):
            from .reports.collect import load_info, sglang_info

            report_info = load_info(args.report_info) if args.report_info else {}
            if args.sglang_info:
                report_info.update(sglang_info(args.sglang_info))
        if args.command == "report":
            from .reports.acceptance import load, render

            if (
                args.output.suffix.lower() != ".html"
                or args.output.resolve() == args.data.resolve()
            ):
                raise ValueError("输出应为独立的 .html 文件")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                render(load(args.data)), encoding="utf-8", newline="\n"
            )
            print(f"created {args.output}")
            return 0
        if args.command == "config" and args.config_command == "init":
            if Path(args.path).exists():
                raise ConfigError(f"refusing to overwrite existing file: {args.path}")
            write_example_config(args.path)
            print(f"created {args.path}")
        elif args.command == "config" and args.config_command == "validate":
            cfg = load_config(args.path)
            print(
                f"valid configuration: {args.path} ({sum(x.enabled for x in cfg.tests.values())} enabled test types)"
            )
        elif args.command == "config":
            data = render_config(load_config(args.path))
            print(
                json.dumps(data, ensure_ascii=False, indent=2)
                if args.format == "json"
                else yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
            )
        if args.command == "environment":
            report = run_environment_check(args.path, probe_target=not args.skip_target)
            if args.format == "json":
                print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            else:
                for check in report.checks:
                    print(f"[{check.status.upper()}] {check.name}: {check.message}")
                print("environment check: " + ("FAILED" if report.failed else "OK"))
            return 1 if report.failed else 0
        if args.command == "run":
            results = run_tests(args.path, args.tests or None, report_info=report_info)
            if args.format == "json":
                print(
                    json.dumps(
                        [row.to_dict() for row in results], ensure_ascii=False, indent=2
                    )
                )
            for result in results if args.format == "text" else []:
                print(
                    f"[{result.status.upper()}] {result.test_type}: {result.output_directory}"
                )
                if result.error:
                    print(f"{result.test_type}: {result.error}", file=sys.stderr)
            if any(row.status == Status.CANCELLED for row in results):
                return 130
            return 0 if all(result.status == Status.PASSED for result in results) else 1
        if args.command == "accept":
            report = run_acceptance(args.path, report_info=report_info)
            if args.format == "json":
                print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            else:
                if report.html_path:
                    print(f"HTML: {report.html_path}")
                for check in report.checks:
                    suffix = (
                        f" ({check.latency_ms:.1f} ms)"
                        if check.latency_ms is not None
                        else ""
                    )
                    print(
                        f"[{check.status.upper()}] {check.name}: {check.message}{suffix}"
                    )
                print(
                    "deployment acceptance: "
                    + ("PASSED" if report.passed else "FAILED")
                )
            return 0 if report.passed else 1
        if args.command == "archive":
            destination = archive_results(args.result_directory, args.output)
            print(f"created {destination}")
            return 0
        if args.command == "verify":
            valid, errors = verify_archive(args.archive_path)
            if valid:
                print(f"archive verified: {args.archive_path}")
                return 0
            for error in errors:
                print(f"[FAIL] {error}", file=sys.stderr)
            return 1
        return 0
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except (ValueError, OSError, yaml.YAMLError) as exc:
        print(f"mozia-infer: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
