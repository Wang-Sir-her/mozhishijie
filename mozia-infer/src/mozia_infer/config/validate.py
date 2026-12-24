from ..core.checks import boolean, integer, keys, mapping, positive, string, fraction, ConfigError

APIS = {
    "completion",
    "chat",
    "anthropic_messages",
    "responses",
    "embeddings",
    "rerank",
    "sglang_generate",
    "ollama_generate",
    "ollama_chat",
    "audio_transcription",
    "audio_translation",
    "vllm_generate",
    "tgi_generate",
    "vllm_generative_scoring",
}
SERVERS = {"vllm", "sglang", "tgi", "ollama", "mock"}


def validate_engine(perf: dict, path: str):
    keys(
        perf,
        {
            "api",
            "server",
            "data",
            "load",
            "metrics",
            "tokenizer",
            "report",
            "circuit_breakers",
            "observability",
            "storage",
        },
        path,
    )
    for section, value in perf.items():
        if section != "circuit_breakers":
            mapping(value, f"{path}.{section}")
    keys(
        perf.get("server", {}),
        {"api_key", "ignore_eos", "cert_path", "key_path", "wait_for", "wait_timeout"},
        path + ".server",
    )
    if (
        string(perf.get("api", {}).get("type", "chat"), path + ".api.type", True)
        not in APIS
    ):
        raise ConfigError(f"{path}.api.type unsupported")
    storage = perf.get("storage", {})
    keys(storage, {"local_storage"}, path + ".storage")
    local = mapping(storage.get("local_storage", {}), path + ".local_storage")
    prefix = local.get("report_file_prefix") or ""
    if not isinstance(prefix, str) or any(c in prefix for c in "/\\:"):
        raise ConfigError("report_file_prefix must be a filename prefix")
    lifecycle = mapping(
        perf.get("report", {}).get("request_lifecycle", {}), path + ".request_lifecycle"
    )
    if lifecycle.get("summary", True) is not True:
        raise ConfigError("summary is required for result validation")
    load = perf.get("load", {})
    if "num_workers" in load:
        integer(load["num_workers"], "load.num_workers")
    if "stages" in load:
        stages = load["stages"]
        if not isinstance(stages, list) or not stages:
            raise ConfigError("load.stages must be a non-empty list")
        for stage in stages:
            mapping(stage, "stage")
            for key in ("duration", "num_requests", "rate", "concurrency_level"):
                if key in stage and not isinstance(stage[key], str):
                    positive(stage[key], key, key != "rate")


def validate_options(name, options, perf, target, enabled):
    from ..registry import ACCURACY, PERFORMANCE_TESTS, validate_acceptance

    path = f"tests.{name}"
    if name == "accept":
        validate_acceptance(options, perf, target)
        return
    if name == 'accuracy':
        keys(options, ACCURACY.options, path + '.options')
        ACCURACY.validate(options, perf, target, enabled)
        return
    strategy = PERFORMANCE_TESTS[name]
    keys(options, strategy.options | {"max_error_rate"}, path + ".options")
    validate_engine(perf, path + ".inference_perf")
    fraction(options.get("max_error_rate", 0.01), "max_error_rate")
    load = perf.get("load", {})
    native = "stages" in load
    if 'sweep' in load:
        if name != 'capacity' or native:
            raise ConfigError('load.sweep requires capacity without stages')
        strategy.validate(options, perf, target, enabled)
        return
    if native and set(options) - {"max_error_rate"}:
        raise ConfigError("choose native stages or generated workload options")
    if not native and {"type", "trace"}.intersection(load):
        raise ConfigError("custom load type or trace requires native stages")
    if native and load.get("type") == "concurrent" and load.get("num_workers") == 0:
        raise ConfigError("concurrent loads need at least one worker")
    strategy.validate(options, perf, target, enabled)
