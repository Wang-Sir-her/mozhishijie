import json
from pathlib import Path

import yaml

from .analysis.metrics import read_metrics, validate_reports, validate_summary
from .infrastructure.archive import verify_archive

def report_issues(results, fmt):
    issues = []
    for item in results:
        if item.status != "passed":
            issues.append(f"{item.test_type}: {item.error}")
            continue
        folder = Path(item.output_directory)
        try:
            parse = yaml.safe_load if fmt == "yaml" else json.loads
            saved = parse((folder / f"run-summary.{fmt}").read_text(encoding="utf-8"))
            if saved != item.to_dict():
                issues.append(f"{item.test_type}: inconsistent run summary")
            if item.test_type == "accept":
                report = parse(
                    (folder / f"acceptance-report.{fmt}").read_text(encoding="utf-8")
                )
                checks = report["checks"]
                if (
                    not report["passed"]
                    or not checks
                    or not all(c["status"] == "pass" for c in checks)
                ):
                    issues.append("inconsistent acceptance report")
            elif item.test_type == 'accuracy':
                report = json.loads((folder/'accuracy.json').read_text(encoding='utf-8'))
                if item.return_code != 0 or not report['scores'] or any(
                    row['passed'] is False for row in report['scores'].values()
                ):
                    issues.append('invalid accuracy result')
            else:
                summary = json.loads(
                    (folder / "performance-summary.json").read_text(encoding="utf-8")
                )
                if (
                    item.return_code != 0
                    or summary["status"] != "passed"
                    or not summary["cases"]
                    or len(summary["cases"]) != summary["planned"]
                ):
                    issues.append(f"{item.test_type}: inconsistent performance result")
        except (OSError, KeyError, ValueError, TypeError, yaml.YAMLError) as exc:
            issues.append(f"{item.test_type}: invalid result ({type(exc).__name__})")
    return issues
