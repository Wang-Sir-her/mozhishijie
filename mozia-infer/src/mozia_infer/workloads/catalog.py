from .capacity import Capacity
from .common import Strategy
from .matrix import Matrix
from .replay import Replay
from .soak import Soak
from .stress import Stress


PERFORMANCE_TESTS: dict[str, Strategy] = {
    "matrix": Matrix(),
    "capacity": Capacity(),
    "stress": Stress(),
    "soak": Soak(),
    "replay": Replay(),
}
