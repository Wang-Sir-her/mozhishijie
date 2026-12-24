from .core.contracts import Context, Task
from .executors import acceptance
from .workflows import accuracy, performance
from .executors.acceptance.checks import (
    BASIC_CHECKS, OPTIONAL_CHECKS, Check, acceptance_options, validate_acceptance,
)
from .executors.evalscope import Accuracy
from .workloads.catalog import PERFORMANCE_TESTS

ACCURACY = Accuracy()


def test_types() -> tuple[str, ...]:
    return ("accept", *PERFORMANCE_TESTS, 'accuracy')


def _accuracy(context: Context):
    return accuracy.execute(context.config, context.directory, context.cwd)


def _performance(context: Context):
    return performance.execute(context.config, context.name, context.directory, context.cwd)


def task_for(config, name):
    if name == 'accept':
        return Task(acceptance.run, 'builtin', blocking=True, prerequisite=True)
    if name == 'accuracy':
        return Task(_accuracy, 'evalscope')
    strategy = PERFORMANCE_TESTS[name]
    return Task(_performance, 'inference_perf', strategy.blocks(config.tests[name]))


def select(config, names):
    required = [name for name, test in config.tests.items() if test.enabled
                and task_for(config, name).prerequisite
                and (name in names or config.target.server_type != 'mock')]
    return required + [name for name in names if name not in required]
