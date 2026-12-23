# Mozia-infer architecture

Mozia-infer is a modular monolith. The CLI is a thin adapter over application services. Services coordinate workflows, adapters isolate external systems, and domain models carry stable data between them.

```text
CLI
  -> services
       -> adapters (HTTP, subprocess, filesystem)
       -> domain models
```

## Boundaries

- `mozia_infer/config` loads and validates user configuration.
- `mozia_infer/domain` contains run lifecycle models that do not depend on transport or shell details.
- `mozia_infer/adapters` wraps OpenAI-compatible HTTP services and subprocess execution.
- `mozia_infer/services` coordinates deployment acceptance and test execution.
- `mozia_infer/archive.py` remains a compatibility entry point for the artifact archive API.
- `mozia_infer/cli.py` preserves the existing commands and formats their output.

New model-server checks should be implemented behind an adapter. New test types should be added as services or plugins and should return domain result objects. CLI changes should only add parsing and presentation.
