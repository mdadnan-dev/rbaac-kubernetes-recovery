# Tests

Tests are stored beside the components they validate:

- `controllers-and-runners/rbaac-v1/tests/`
- `controllers-and-runners/rbaac-v1/r6_shadow_mode/tests/`
- `controllers-and-runners/primary-c1-c5/multistage-controller/tests/`
- `experiments/c5-r3-t0t8/full-online-r05/.../test_online_t2t8_watcher.py`
- each final RBAAC scenario package (`test_*.py`)

From `controllers-and-runners/rbaac-v1`, run the dependency-light core suite:

```powershell
python -m unittest discover -s tests -v
python -m unittest discover -s r6_shadow_mode\tests -v
```

Install the application dependency lock before running packages that import
the workload or telemetry stack. Live tests require the Kubernetes environment
described in `docs/ENVIRONMENT.md`.
