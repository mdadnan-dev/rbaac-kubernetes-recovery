# Experimental Environment

This record was generated from the machine used to package the evaluated
implementation. Runtime versions marked unavailable were not reported by the
corresponding command during finalization; they are not inferred.

## Host

- Operating system: Microsoft Windows 11 Home Single Language, version 10.0.26200, build 26200
- CPU: AMD Ryzen 7 4800H with Radeon Graphics         
- Physical memory: 23.4 GB
- GPU(s): AMD Radeon(TM) Graphics; NVIDIA GeForce RTX 3050 Laptop GPU
- PowerShell: 5.1.26100.9818

## Toolchain captured on 2026-11-20

~~~text
Python: Python 3.14.6
Git: git version 2.43.0.windows.1
Docker client: 29.8.0
Minikube: v1.39.0
kubectl client: {
  "clientVersion": {
    "major": "1",
    "minor": "36",
    "gitVersion": "v1.36.1",
    "gitCommit": "756939600b9a7180fc2df6550a4585b638875e67",
    "gitTreeState": "clean",
    "buildDate": "2026-05-12T09:54:35Z",
    "goVersion": "go1.26.2",
    "compiler": "gc",
    "platform": "windows/amd64"
  },
  "kustomizeVersion": "v5.8.1"
}
Kubernetes context net470-v3: {
  "clientVersion": {
    "major": "1",
    "minor": "36",
    "gitVersion": "v1.36.1",
    "gitCommit": "756939600b9a7180fc2df6550a4585b638875e67",
    "gitTreeState": "clean",
    "buildDate": "2026-05-12T09:54:35Z",
    "goVersion": "go1.26.2",
    "compiler": "gc",
    "platform": "windows/amd64"
  },
  "kustomizeVersion": "v5.8.1",
  "serverVersion": {
    "major": "1",
    "minor": "37",
    "emulationMajor": "1",
    "emulationMinor": "37",
    "minCompatibilityMajor": "1",
    "minCompatibilityMinor": "36",
    "gitVersion": "v1.37.0",
    "gitCommit": "f54c212e3a2f75d674b717a9b29052b20b60aefc",
    "gitTreeState": "clean",
    "buildDate": "2026-08-26T10:44:25Z",
    "goVersion": "go1.26.6",
    "compiler": "gc",
    "platform": "linux/amd64"
  }
}
~~~

## Frozen experiment configuration

- Three FastAPI services: Ingestion, Processing, and Results.
- Single-node Minikube; Processing is the HPA target.
- HPA baseline: minimum 1, maximum 5, CPU target 55%.
- SLO: p95 latency at or below 123.472 ms over complete 15-second windows.
- Breach/recovery rule: two consecutive bad windows/eight consecutive good windows.
- Primary C1--C5 offered rates: 5, 10, 15, 20, and 25 requests/s.
- Final RBAAC phases: 300 s high challenge, 300 s low recovery, and 30 s post-observation.

The dependency lock is application/requirements/runtime-lock.txt. Kubernetes,
HPA, resource, and service definitions are under application/k8s/.
