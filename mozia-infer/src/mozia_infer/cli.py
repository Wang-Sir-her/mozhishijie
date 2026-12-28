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
from .infrastructure.process import termination_handler, Terminated


def main(argv=None) -> int:
    with termination_handler():
        return _main(argv)


def _main(argv=None) -> int:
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
    run.add_argument('--no-report', action='store_true', help='保留原始证据，跳过统计报告和 HTML')
    analyze = commands.add_parser('analyze', help='从任务 raw 目录离线重算统计报告')
    analyze.add_argument('data', type=Path)
    analyze.add_argument('-o', '--output', type=Path, required=True)
    run.add_argument("--format", choices=("text", "json"), default="text")
    run.add_argument("path", nargs="?", default="mozia-infer.yaml")
    run.add_argument(
        "tests", nargs="*", help="test types to run, defaults to all enabled types"
    )
    accept = commands.add_parser("accept", help="验收模型部署能力")
    accept.add_argument("path", nargs="?", default="mozia-infer.yaml")
    accept.add_argument("--format", choices=("text", "json"), default="text")
    report_parser = commands.add_parser("report", help="汇总矩阵原始数据或从各套件 report.json 生成离线 HTML")
    report_parser.add_argument("data", type=Path)
    report_parser.add_argument("-o", "--output", type=Path, required=True, help="新矩阵产物目录、统计 .json 或离线 .html")
    archive = commands.add_parser("archive", help="archive and checksum test results")
    archive.add_argument("result_directory")
    archive.add_argument("--output", help="zip archive path")
    verify = commands.add_parser("verify", help="verify an archived result package")
    verify.add_argument("archive_path")
    args = parser.parse_args(argv)
    try:
        if args.command == 'analyze':
            from .analysis.bundle import compute
            from .infrastructure.artifacts import write_json

            if args.output.suffix.lower() != '.json' or args.output.resolve() == args.data.resolve():
                raise ValueError('select a separate .json output')
            if args.data.is_dir() and args.output.resolve().is_relative_to(args.data.resolve()):
                raise ValueError('output must be outside raw evidence')
            write_json(args.output, compute(args.data))
            print(f'created {args.output}')
            return 0
        if args.command == "report":
            from .reports.bundle import generate

            generate(args.data, args.output)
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
            results = run_tests(args.path, args.tests or None, render=not args.no_report)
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
                return 143 if any(row.error == 'terminated' for row in results) else 130
            return 0 if all(result.status == Status.PASSED for result in results) else 1
        if args.command == "accept":
            report = run_acceptance(args.path)
            if args.format == "json":
                print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            else:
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
    except Terminated:
        print('terminated', file=sys.stderr)
        return 143
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except (ValueError, OSError, yaml.YAMLError) as exc:
        print(f"mozia-infer: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
