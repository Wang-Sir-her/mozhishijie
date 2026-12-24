"""Rule-scored EvalScope tasks. The external CLI owns all scoring."""
import json
import os
import shutil
import subprocess
from pathlib import Path

from ...infrastructure.artifacts import clean_file, secrets, write_json
from ...core.models import ConfigError
from ...core.checks import fraction, integer, keys, mapping, string
from ...core.results import ErrorType, failure
from ...infrastructure.process import launch


VERSION = '1.16.0'
DATASETS = {'gsm8k', 'mmlu', 'ifeval', 'cmmlu'}


class Accuracy:
    options = frozenset({'datasets', 'limit', 'seed', 'batch_size', 'baseline', 'max_drop', 'min_scores', 'local_paths'})
    block_on_failure = False

    def validate(self, options, perf, target, enabled):
        if perf:
            raise ConfigError('accuracy does not use inference_perf')
        if enabled and not target.model:
            raise ConfigError('accuracy requires target.model')
        datasets = options.get('datasets', ['gsm8k'])
        if (not isinstance(datasets, list) or not datasets or
                any(not isinstance(name, str) or name not in DATASETS for name in datasets)
                or len(set(datasets)) != len(datasets)):
            raise ConfigError('choose distinct rule-scored datasets: gsm8k, mmlu, cmmlu, ifeval')
        for key in ('limit', 'batch_size', 'seed'):
            if key in options:
                integer(options[key], key, 0 if key == 'seed' else 1)
        if 'max_drop' in options and not options.get('baseline'):
            raise ConfigError('max_drop requires baseline')
        if 'baseline' in options:
            string(options['baseline'], 'baseline', True)
        fraction(options.get('max_drop', 0), 'max_drop')
        for key in ('local_paths', 'min_scores'):
            values = mapping(options.get(key, {}), key)
            keys(values, set(datasets), key)
            for name, value in values.items():
                if key == 'local_paths':
                    string(value, name, True)
                else:
                    fraction(value, name)


def executable(config, cwd):
    program = config.execution.evalscope_command
    if os.path.dirname(program):
        program = str(cwd / program)
    resolved = shutil.which(program, path=config.execution.env.get('PATH'))
    if not resolved:
        raise ConfigError('evalscope executable not found')
    return Path(resolved).absolute()


def check_engine(config, cwd):
    command = executable(config, cwd)
    interpreter = command.with_name('python.exe' if os.name == 'nt' else 'python')
    probe = subprocess.run([str(interpreter), '-I', '-c',
                            'from importlib.metadata import version;print(version("evalscope"))'],
                           capture_output=True, text=True, timeout=20)
    if probe.returncode or probe.stdout.strip() != VERSION:
        raise ConfigError(f'install evalscope=={VERSION} in a dedicated environment')
    return 'evalscope ' + VERSION


def execute(config, directory, cwd):
    options = config.tests['accuracy'].options
    names = options.get('datasets', ['gsm8k'])
    raw = directory / 'raw'
    raw.mkdir(mode=0o700, exist_ok=True)
    mock = config.target.server_type == 'mock'
    protocol = dict(version=VERSION, seed=options.get('seed', 42), limit=options.get('limit'),
                    generation={'temperature': 0}, mock=mock)
    baseline = None
    if 'baseline' in options:
        baseline = json.loads((cwd / options['baseline']).read_text(encoding='utf-8'))
        if (not isinstance(baseline, dict) or baseline.get('protocol') != protocol
                or not isinstance(baseline.get('scores'),dict) or set(baseline['scores']) != set(names)
                or any(not isinstance(item,dict) or not item for item in baseline['scores'].values())):
            raise ConfigError('incompatible accuracy baseline')
    args = {}
    for name, local in options.get('local_paths', {}).items():
        location = (cwd / local).resolve(strict=True)
        args[name] = {'local_path': str(location), 'few_shot_num': 0}
    command = [str(executable(config, cwd)), 'eval', '--model', config.target.model,
               '--model-id', 'candidate', '--datasets', *names, '--dataset-args', json.dumps(args),
               '--seed', str(protocol['seed']), '--eval-batch-size', str(options.get('batch_size', 1)),
               '--generation-config', json.dumps(protocol['generation']), '--work-dir', str(raw), '--no-timestamp']
    if protocol['limit']:
        command.extend(['--limit', str(protocol['limit'])])
    env = {**os.environ, **config.execution.env}
    if mock:
        command.extend(['--eval-type', 'mock_llm'])
    else:
        url = config.target.base_url.rstrip('/').removesuffix('/v1') + '/v1'
        env['EVALSCOPE_API_KEY'] = config.target.api_key or 'EMPTY'
        command.extend(['--eval-type', 'openai_api', '--api-url', url, '--api-key', ''])
    result = dict(command=command, stdout_file=str(raw/'stdout.log'), stderr_file=str(raw/'stderr.log'))
    try:
        code = launch(command, cwd, env, config.execution.timeout_seconds, raw/'stdout.log', raw/'stderr.log')
    except subprocess.TimeoutExpired:
        return result | failure(ErrorType.TIMEOUT, 'EvalScope timeout')
    finally:
        hidden = secrets(config)
        for path in raw.rglob('*'):
            if path.is_file() and not path.is_symlink() and path.suffix in {'.log','.json','.jsonl','.yaml','.html'}:
                clean_file(path, hidden)
    result['return_code'] = code
    if code:
        return result | failure(ErrorType.EXECUTION, f'EvalScope exited with code {code}')
    write_json(raw/'evaluation.json', dict(protocol=protocol, names=names, baseline=baseline,
               options={key:options[key] for key in ('min_scores', 'max_drop') if key in options}))
    return result | {'status': 'passed'}
