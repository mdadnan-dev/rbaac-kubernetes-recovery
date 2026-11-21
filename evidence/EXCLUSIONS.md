# Evidence Exclusions and Claim Boundaries

The public snapshot excludes:

- failed or incomplete development pilots preceding the final R06D, R07C,
  R08B, R09B, R10A, and R11B packages;
- superseded backup/staging directories and pre-fix scripts;
- raw request traces, repeated `k8s-raw` snapshots, runner logs, and local
  virtual environments;
- machine-local collection logs and absolute local filesystem paths; and
- credentials, kubeconfigs, private keys, caches, and generated archives.

Only episodes named in
`analysis/scripts/rbaac-master-r13a/master-analysis/episode_manifest.json` are
part of the final RBAAC evaluation. The validation report records one admitted
right-censored T8 episode, scenario-specific S3 restoration warnings, and two
S4 decision warnings. These warnings are retained in the reported 16/18
decision-correctness result rather than silently removed.
