"""Offline-safe first integration of proposed RBAAC (equations 4–11).

Important: decisions here are recommendations ONLY. NO Kubernetes writes, network,
subprocess, live queue handling, or automatic action execution occur in this module.
This is *not* a validated complete RBAAC deployment or a substitute for trials.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from statistics import median
from typing import Mapping, Sequence, Optional
import math

STAGES = tuple(f'T{i}_T{i+1}' for i in range(8))
ACTIONS = ('A0','A1','A2','A3','A4','A5')
# These are proposed stage-to-action associations; only A1 has a concrete
# guarded HPA-floor recommendation in this package. A3 is NEXT EPISODE only.
ACTION_STAGE_MAP = {
    'A1': ('T1_T2',),
    'A2': ('T3_T4','T4_T5'),
    'A3': ('T3_T4','T4_T5','T5_T6'),
    'A4': ('T6_T7',),
    'A5': ('T7_T8',),
}

@dataclass(frozen=True)
class Policy:
    slo_p95_ms: float = 123.472
    breach_windows: int = 2
    recovery_windows: int = 8
    observation_window_seconds: int = 15
    horizon_seconds: float = 300.0
    replica_min: int = 1
    replica_max: int = 5
    # All below are illustrative policy defaults for OFFLINE development,
    # NOT claimed to be calibrated empirical settings.
    min_budget_seconds: float = 0.5
    mad_margin: float = 3.0
    eta: float = 0.20
    alpha: float = 0.70
    zeta: float = 0.05
    cpu_ceiling: float = 0.85
    memory_ceiling: float = 0.85
    cooldown_seconds: float = 30.0
    stabilization_seconds: float = 20.0

    def validate(self):
        if not (0 <= self.alpha <= 1): raise ValueError('alpha must be in [0,1]')
        if self.eta <= 0 or self.zeta < -1: raise ValueError('invalid thresholds')
        if self.replica_min < 1 or self.replica_max < self.replica_min: raise ValueError('replica limits')
        if self.min_budget_seconds <= 0 or self.mad_margin < 0: raise ValueError('budget parameters')
        if self.cooldown_seconds < 0 or self.stabilization_seconds < 0: raise ValueError('cooldown')
        for x in (self.cpu_ceiling, self.memory_ceiling):
            if not 0 < x <= 1: raise ValueError('utilization ceiling')

@dataclass(frozen=True)
class ActionEstimate:
    """Values from pilot calibration only. Do NOT fabricate them for a real paper."""
    benefit: float                 # median clipped stage-deficit reduction [0,1]
    incremental_cpu: float         # normalized, [0,1]
    incremental_memory: float      # normalized, [0,1]
    source: str = 'UNVALIDATED_DEVELOPMENT_EXAMPLE'

@dataclass(frozen=True)
class Telemetry:
    stage: str
    stage_elapsed_seconds: float
    p95_ms: Optional[float]
    window_complete: bool
    completed_requests: int
    client_errors: int
    current_replicas: int
    desired_replicas: int
    ready_endpoints: int
    cpu_utilization: Optional[float] = None       # normalized 0..1
    memory_utilization: Optional[float] = None    # normalized 0..1
    pending_pods: Optional[int] = None
    queue_depth: Optional[int] = None
    inflight_requests: Optional[int] = None
    throughput_rps: Optional[float] = None
    last_action_elapsed_seconds: Optional[float] = None
    supporting_checks: Optional[Mapping[str, Optional[bool]]] = None
    phase: str = 'high-challenge'

@dataclass(frozen=True)
class Decision:
    stage: Optional[str]
    action: str
    authorized_live: bool
    reason: str
    diagnosis_score: float
    budget_excess: float
    evidence: float
    actionability: int
    utility: Optional[float]
    target_min_replicas: Optional[int]
    mode: str
    def as_dict(self): return asdict(self)


def calibrated_budget(baseline: Sequence[float], policy: Policy) -> float:
    """Proposed Eq. 4: max(Bmin, median(D) + rho * MAD(D))."""
    if not baseline: raise ValueError('baseline episode list is empty')
    vals = [float(x) for x in baseline]
    if not all(math.isfinite(x) and x >= 0 for x in vals): raise ValueError('invalid baseline')
    med = median(vals)
    mad = median([abs(x-med) for x in vals])
    return max(policy.min_budget_seconds, med + policy.mad_margin*mad)


def normalized_excess(elapsed: float, budget: float) -> float:
    if not (math.isfinite(elapsed) and math.isfinite(budget) and elapsed >= 0 and budget > 0):
        raise ValueError('invalid elapsed/budget')
    return max(0.0, (elapsed-budget)/budget)


def evidence_fraction(checks: Mapping[str, Optional[bool]] | None) -> float:
    # Missing required checks are not silently treated as true.
    if not checks: return 0.0
    return sum(v is True for v in checks.values()) / len(checks)


def paired_benefit(baseline_excesses: Sequence[float], treatment_excesses: Sequence[float]) -> float:
    """Eq. 7: median clipped fractional deficit improvement in matched valid pairs."""
    if len(baseline_excesses)!=len(treatment_excesses): raise ValueError('pairs unbalanced')
    valid=[]
    for b,t in zip(baseline_excesses,treatment_excesses):
        b=float(b);t=float(t)
        if b <= 0: continue
        if not all(math.isfinite(x) and x >= 0 for x in (b,t)): raise ValueError('invalid excess')
        valid.append(max(0.0, min(1.0, (b-t)/b)))
    if not valid: raise ValueError('no valid matched baseline deficits')
    return median(valid)


def recovery_credit(baseline_excess: float, intervention_excess: float) -> float:
    """Eq. 11: post-hoc, complete, matched stages only. Negative values allowed."""
    if baseline_excess <= 0 or intervention_excess < 0: raise ValueError('invalid matched deficits')
    return (baseline_excess-intervention_excess)/baseline_excess


def action_cost(estimate: ActionEstimate, policy: Policy) -> float:
    if estimate.incremental_cpu < 0 or estimate.incremental_memory < 0: raise ValueError('negative resource increments')
    return .5*(min(1.0, estimate.incremental_cpu/policy.cpu_ceiling)+
                min(1.0, estimate.incremental_memory/policy.memory_ceiling))


def action_utility(estimate: ActionEstimate, policy: Policy) -> float:
    if not 0 <= estimate.benefit <= 1: raise ValueError('benefit outside [0,1]')
    return policy.alpha*estimate.benefit-(1-policy.alpha)*action_cost(estimate,policy)


def decide(obs: Telemetry, budget: Optional[float], estimates: Mapping[str,ActionEstimate], policy: Policy=Policy()) -> Decision:
    """Diagnosis→guarded action recommendation. Fail-closed if evidence is missing.

    - Single active stage is supplied by an external qualified stage detector.
    - No real action is live-authorized here; all decisions are OFFLINE PROTOTYPE.
    - Only A1 can emit a concrete safe HPA minimum target. Others remain unqualified.
    """
    policy.validate()
    def hold(reason, *, excess=0.0,evidence=0.0,h=0,q=0.0,action='A0',utility=None,target=None):
        return Decision(obs.stage if obs.stage in STAGES else None,action,False,reason,q,excess,evidence,h,utility,target,'OFFLINE_ONLY')
    if obs.stage not in STAGES: return hold('unknown_active_stage')
    values=(obs.stage_elapsed_seconds, obs.current_replicas, obs.desired_replicas, obs.ready_endpoints)
    if any(x<0 for x in values):return hold('negative_or_invalid_telemetry')
    if not (policy.replica_min <= obs.current_replicas <= policy.replica_max and
            policy.replica_min <= obs.desired_replicas <= policy.replica_max and
            0 <= obs.ready_endpoints <= policy.replica_max):return hold('replica_bounds_invalid')
    if not obs.window_complete or obs.p95_ms is None or obs.completed_requests<=0 or obs.client_errors>0:
        return hold('missing_or_incomplete_slo_evidence')
    if obs.p95_ms<=policy.slo_p95_ms:return hold('no_current_slo_violation')
    if budget is None or budget<=0:return hold('stage_budget_missing')
    excess=normalized_excess(obs.stage_elapsed_seconds,budget)
    g=evidence_fraction(obs.supporting_checks)
    # Proposed temporal-actionability: A1 can act only within T1_T2 and
    # only if an HPA-floor change could increase a minimum; other action
    # types require live qualification not provided here.
    eligible=tuple(a for a,stages in ACTION_STAGE_MAP.items() if obs.stage in stages)
    actionable_a1=(obs.stage=='T1_T2' and obs.current_replicas < policy.replica_max and
                   obs.desired_replicas == obs.current_replicas and
                   obs.ready_endpoints == obs.current_replicas)
    h=int(actionable_a1)
    score=excess*g*h
    if score < policy.eta:return hold('diagnostic_threshold_or_actionability_not_met',excess=excess,evidence=g,h=h,q=score)
    if obs.last_action_elapsed_seconds is not None and obs.stage_elapsed_seconds-obs.last_action_elapsed_seconds < policy.cooldown_seconds+policy.stabilization_seconds:
        return hold('stabilization_cooldown_active',excess=excess,evidence=g,h=h,q=score)
    if not actionable_a1:return hold('no_qualified_current_episode_action',excess=excess,evidence=g,h=h,q=score)
    if 'A1' not in estimates:return hold('matched_pilot_benefit_missing',excess=excess,evidence=g,h=h,q=score)
    est=estimates['A1']
    if est.source.startswith('UNVALIDATED'):
        return hold('pilot_estimate_unvalidated',excess=excess,evidence=g,h=h,q=score)
    if obs.cpu_utilization is None or obs.memory_utilization is None:return hold('cpu_memory_telemetry_missing',excess=excess,evidence=g,h=h,q=score)
    if obs.cpu_utilization+est.incremental_cpu>policy.cpu_ceiling or obs.memory_utilization+est.incremental_memory>policy.memory_ceiling:
        return hold('resource_ceiling_guard',excess=excess,evidence=g,h=h,q=score)
    utility=action_utility(est,policy)
    if utility<policy.zeta:return hold('action_utility_below_threshold',excess=excess,evidence=g,h=h,q=score,utility=utility)
    # Unlike a floor that merely repeats HPA's existing higher desired count,
    # this target would increase HPA's minimum above the current desired value.
    target=min(policy.replica_max, obs.current_replicas+1)
    if target<=obs.current_replicas:return hold('floor_target_noop',excess=excess,evidence=g,h=h,q=score,utility=utility)
    return Decision(obs.stage,'A1',False,'eligible_hpa_floor_recommendation_not_live_authorized',score,excess,g,h,utility,target,'OFFLINE_ONLY')
