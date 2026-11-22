# Prerequisites

## Supported reproduction host

- Windows 11 x64
- PowerShell 5.1 or PowerShell 7
- Git
- Python 3.11 or later
- Docker Desktop with Linux containers
- Minikube
- `kubectl`
- At least 24 GB RAM recommended for the original local configuration
- Stable power and network connectivity for long campaigns

## Expected Kubernetes contract

- Context: `net470-v3`
- Namespace: `net470-v3`
- HPA: `processing-hpa`
- Baseline HPA: minimum 1, maximum 5, current 1, desired 1
- SLO p95 threshold: 123.472 ms
- SLO observation window: 15 seconds

The experiment scripts stop when the baseline is contaminated. They must not
silently repair an unknown cluster state.

## Storage

The Git repository contains code, configurations, processed tables and selected
evidence. New campaigns generate substantial raw evidence outside the tracked
publication files. Reserve at least 10 GB of free space and archive the output
separately.

