import argparse
import json
import sys
from pathlib import Path
import yaml
from .config import ConfigError, load_config, render_config, write_example_config

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="mozia-infer")
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config", help="manage test configuration")
    sub = config.add_subparsers(dest="config_command", required=True)
    init = sub.add_parser("init"); init.add_argument("path", nargs="?", default="mozia-infer.yaml")
    validate = sub.add_parser("validate"); validate.add_argument("path", nargs="?", default="mozia-infer.yaml")
    show = sub.add_parser("show"); show.add_argument("path", nargs="?", default="mozia-infer.yaml"); show.add_argument("--format", choices=("json", "yaml"), default="yaml")
    args = parser.parse_args(argv)
    try:
        if args.config_command == "init":
            if Path(args.path).exists(): raise ConfigError(f"refusing to overwrite existing file: {args.path}")
            write_example_config(args.path); print(f"created {args.path}")
        elif args.config_command == "validate":
            cfg = load_config(args.path); print(f"valid configuration: {args.path} ({sum(x.enabled for x in cfg.tests.values())} enabled test types)")
        else:
            data = render_config(load_config(args.path)); print(json.dumps(data, ensure_ascii=False, indent=2) if args.format == "json" else yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
        return 0
    except (ConfigError, OSError, yaml.YAMLError) as exc:
        print(f"mozia-infer: error: {exc}", file=sys.stderr); return 2

if __name__ == "__main__": raise SystemExit(main())
