"""Read-only RBAAC episode loop; performs repeated as-of snapshots, never mutates HPA.

Run concurrently with the existing workload and SLO monitor. HPA/pod candidates are
not T0..T8 boundaries. Optional T0..T8 inputs require separate source verification.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Callable, Any

from .live_diagnosis import run as diagnose
from .evidence_adapter import load_jsonl
from .online_slo import utc, stamp
from .online_safe import load_budget, validate_arrivals, asof_observed_stage
from .stage_diagnosis import score_stage
from .stage_provenance import SCHEMA as PROVENANCE_SCHEMA
from .live_arrivals import capture as capture_arrivals
from .live_stage_binding import bind_live_candidates

SCHEMA = 'RBAAC-V1-EPISODE-LOOP-R01'


def interpret_tick(bundle: dict, decision: dict, *, max_window_age_seconds: float,
                   calibration: dict) -> dict:
    """Conservative interpretation of an evidence tick; never authorizes A1.

    Checks freshness by *window end*, not collector receipt, since an old phase
    can be uploaded hours later. Diagnostics remain non-authorizing even if a
    shadow A1 recommendation appears.
    """
    asof = utc(bundle['asof_utc'])
    if not 0 < max_window_age_seconds <= 3600:
        raise ValueError('freshness limit out of range')
    if bundle.get('schema') != 'RBAAC-V1-SHADOW-INPUT-R01':
        raise ValueError('unexpected input schema')
    if decision.get('schema') != 'RBAAC-V1-SHADOW-DECISION-R01':
        raise ValueError('unexpected decision schema')
    if utc(decision['asof_utc']) != asof:
        raise ValueError('decision timestamp does not match input')
    if decision.get('authorized_live') is not False or decision.get('kubernetes_mutations') != 0:
        raise ValueError('only immutable read-only decisions permitted')
    windows = bundle.get('slo_windows', [])
    # Shadow has already validated each SLO window; handle no-window case conservatively.
    ends = [utc(w['window_end_utc']) for w in windows if w.get('phase') == bundle['phase']
            and utc(w['observed_at_utc']) <= asof and utc(w['window_end_utc']) <= asof]
    if len(ends) != len({stamp(x) for x in ends}):
        raise ValueError('duplicate window ends')
    latest_end = max(ends) if ends else None
    age = (asof - latest_end).total_seconds() if latest_end else None
    fresh = age is not None and 0 <= age <= max_window_age_seconds
    validated = validate_arrivals(bundle.get('stage_events', []))
    stage = asof_observed_stage(validated, asof)
    stage_name = stage['stage']
    budget = (float(calibration['budgets'][stage_name]['budget_seconds'])
              if stage_name is not None else None)
    excess = (max(0.0, (float(stage['elapsed_seconds']) - budget) / budget)
              if budget is not None else None)
    algorithm1 = score_stage(stage_state=stage, calibration=calibration,
                             supporting_checks=bundle.get('supporting_checks'),
                             hpa=bundle.get('hpa'))
    blockers = list(decision.get('blocking_or_context_reasons', []))
    if not fresh: blockers.append('NO_FRESH_SLO_WINDOW')
    if stage['quality'] != 'OBSERVED_CONTIGUOUS_BOUNDARIES':
        blockers.append('NO_QUALIFIED_ACTIVE_STAGE')
    if decision['recommendation'] != 'A1':
        blockers.append('NO_A1_SHADOW_RECOMMENDATION')
    # Even an A1 shadow diagnosis is not a Kubernetes write authorization.
    blockers.append('LIVE_EXECUTION_NOT_AUTHORIZED_IN_EPISODE_LOOP')
    return {
        'schema': SCHEMA, 'asof_utc': stamp(asof), 'phase': bundle['phase'],
        'latest_window_end_utc': stamp(latest_end) if latest_end else None,
        'latest_window_age_seconds': round(age, 6) if age is not None else None,
        'slo_evidence_fresh': fresh,
        'online_stage': stage_name, 'stage_quality': stage['quality'],
        'known_contiguous_boundaries': stage['known_boundaries'],
        'stage_elapsed_seconds': stage['elapsed_seconds'],
        'algorithm1_diagnosis': algorithm1,
        'stage_budget_seconds': budget, 'stage_normalized_excess': excess,
        'shadow_recommendation': decision['recommendation'],
        'effective_action': 'A0', 'live_action_authorized': False,
        'kubernetes_mutations': 0, 'blockers': list(dict.fromkeys(blockers)),
        'limitations': ['Live stage provenance remains externally auditable',
                        'No HPA changes are performed',
                        'No measured recovery efficacy is established by this record'],
    }




def algorithm2_readiness(bundle: dict, decision: dict, tick: dict) -> dict:
    """Evidence gate connecting Algorithm 1 results to an Algorithm 2 *review*.

    It is intentionally not an authorization mechanism. In particular no
    score, shadow recommendation or unauthenticated provenance flag may be
    promoted to a real Kubernetes write by this function.
    """
    blockers = []
    def require(ok: bool, reason: str) -> None:
        if not ok:
            blockers.append(reason)
    diagnosis = tick['algorithm1_diagnosis']
    hpa = bundle.get('hpa') or {}
    pilot = bundle.get('matched_pilot_estimate')
    checks = bundle.get('supporting_checks')
    require(tick['slo_evidence_fresh'] is True, 'FRESH_SLO_WINDOW_NOT_PROVEN')
    require(decision.get('qualified_breach') is True and
            type(decision.get('qualifying_complete_violation_streak')) is int and
            decision['qualifying_complete_violation_streak'] >= 2,
            'TWO_COMPLETE_VIOLATING_WINDOWS_NOT_PROVEN')
    # The A1 HPA-floor action cannot shorten T1->T2 after T2 has occurred.
    # A completed-stage observation is useful for diagnosis, not a live mutation.
    # A missing/unaudited boundary is UNKNOWN, never proof that T2 is still pending.
    events = bundle.get('stage_events') or []
    seen_t2 = any(
        isinstance(e, dict) and e.get('event') == 'T2' and
        e.get('availability_proven') is True and
        isinstance(e.get('observed_at_utc'), str) and
        utc(e['observed_at_utc']) <= utc(tick['asof_utc'])
        for e in events)
    if seen_t2:
        blockers.append('T1_T2_COMPLETED_A1_CANNOT_REDUCE_PAST_DELAY')
    elif tick.get('online_stage') == 'T1_T2':
        # No assertion that T2 is absent at the cluster: polling is insufficient.
        blockers.append('T2_NOT_INDEPENDENTLY_EXCLUDED_AT_DECISION_TIME')
    hpa_current = hpa.get('current_replicas')
    hpa_desired = hpa.get('desired_replicas')
    if (type(hpa_current) is int and type(hpa_desired) is int and
            (hpa_current != 1 or hpa_desired != 1)):
        blockers.append('A1_EXECUTOR_1_TO_2_BASELINE_NOT_MET')
    require(tick['stage_quality'] == 'OBSERVED_CONTIGUOUS_BOUNDARIES' and
            tick['online_stage'] == 'T1_T2',
            'ACTIVE_T1_T2_BOUNDARIES_NOT_QUALIFIED')
    require(diagnosis.get('provisional_threshold_met') is True and
            diagnosis.get('temporal_actionability') == 1,
            'ALGORITHM1_THRESHOLD_OR_ACTIONABILITY_NOT_MET')
    # The current Algorithm 1 implementation explicitly declines to attest
    # canonical-event provenance. Do not mistake provisional scoring for it.
    require(diagnosis.get('qualified_live_diagnosis') is True,
            'ALGORITHM1_INDEPENDENT_PROVENANCE_NOT_ATTESTED')
    require(isinstance(checks, dict) and bool(checks) and
            all(type(k) is str and k.strip() and type(v) is bool for k, v in checks.items()),
            'INDEPENDENT_STAGE_CHECKS_UNVERIFIED')
    require(all(type(hpa.get(k)) is int for k in
                ('current_replicas','desired_replicas','ready_endpoints','min_replicas','max_replicas')),
            'HPA_REPLICA_STATE_INCOMPLETE')
    require(hpa.get('cpu_utilization') is not None and hpa.get('memory_utilization') is not None,
            'CPU_MEMORY_RESOURCE_COST_INCOMPLETE')
    require(isinstance(pilot, dict) and pilot.get('verified') is True and
            isinstance(pilot.get('source'), str) and bool(pilot.get('source').strip()),
            'MATCHED_ACTION_BENEFIT_NOT_VERIFIED')
    require(decision.get('recommendation') == 'A1' and
            decision.get('target_min_replicas') == 2,
            'NO_GUARDED_A1_SHADOW_RECOMMENDATION')
    require(tick.get('live_stage_candidate_context', {}).get('eligible_for_live_action') is not True,
            'CANDIDATE_SOURCE_WRONGLY_MARKED_AUTHORIZING')
    # A passed diagnostic checklist is a review artifact only; the real
    # transaction has additional live state, approval and restoration guards.
    return {'schema': 'RBAAC-V1-R5C-ALGORITHM2-READINESS-R01',
            'asof_utc': tick['asof_utc'],
            'diagnostic_prerequisites_met': not blockers,
            'eligible_for_live_action': False,
            'kubernetes_mutations': 0,
            'shadow_recommendation': decision.get('recommendation'),
            'blockers': blockers,
            'remaining_independent_checks': [
                'VERIFY_CANONICAL_EVENT_PROVENANCE_EXTERNALLY',
                'VERIFY_CALIBRATION_VERSION_AND_ETA',
                'REVALIDATE_CURRENT_HPA_AND_RESOURCE_VERSION',
                'CHECK_COOLDOWN_AND_RECOVERY_POLICY',
                'VERIFY_ROLLBACK_AND_CRASH_RECOVERY',
                'REQUIRE_SEPARATE_SUPERVISED_OPERATOR_APPROVAL'],
            'limitations': ['Non-authorizing diagnostic gate; never calls Kubernetes patch',
                            'Historical T1-T2 upper-bound calibration is not an observed online stage',
                            'C5/C5-R2 historical policies are not replaced by this gate']}


def summarize_provenance(provenance: dict[str, Any], *, asof_utc: str) -> dict[str, Any]:
    """Bind independent offline evidence to a tick as NON-AUTHORIZING context.

    The stage-provenance audit is retrospective; it cannot turn polling bounds
    into canonical events or establish that an online controller saw an event.
    """
    if provenance.get('schema') != PROVENANCE_SCHEMA:
        raise ValueError('unrecognized provenance report schema')
    if provenance.get('algorithm1_qualified') is not False:
        raise ValueError('unexpected externally qualified provenance report')
    if provenance.get('authorized_live') is not False or provenance.get('kubernetes_mutations') != 0:
        raise ValueError('provenance report is not read-only')
    if provenance.get('canonical_t0_t8_events') != []:
        raise ValueError('offline report cannot supply canonical stage events')
    n = provenance.get('sample_count')
    if type(n) is not int or n < 1:
        raise ValueError('invalid provenance sample count')
    missing = provenance.get('missing_evidence')
    if not isinstance(missing, list) or not missing or not all(type(x) is str and x for x in missing):
        raise ValueError('missing-evidence inventory invalid')
    transitions = provenance.get('observed_status_transitions', {})
    if not isinstance(transitions, dict):
        raise ValueError('invalid transition inventory')
    names = ('desired_replicas','current_replicas','ready_endpoints')
    count = 0
    for name in names:
        events = transitions.get(name, [])
        if not isinstance(events, list):
            raise ValueError('transition group not a list')
        for item in events:
            if item.get('canonical_stage_qualified') is not False:
                raise ValueError('polling transition unexpectedly canonical')
            if item.get('status') != 'POLL_INTERVAL_BOUND_NOT_EXACT_EVENT_TIME':
                raise ValueError('transition confidence is not bounded')
            if utc(item['last_prior_observed_at_utc']) > utc(item['first_new_observed_at_utc']):
                raise ValueError('reversed observation bound')
            count += 1
    pods = provenance.get('pod_creation_to_ready', [])
    if not isinstance(pods, list) or not all(
        item.get('measurement') == 'K8S_POD_OBJECT_SUBINTERVAL_NOT_FULL_CANONICAL_STAGE'
        for item in pods):
        raise ValueError('pod subinterval falsely promoted to full stage')
    return {'schema':'RBAAC-V1-R4-PROVENANCE-CONTEXT-R01',
            'asof_utc':stamp(utc(asof_utc)),
            'source_mode':'RETROSPECTIVE_POLLING_AUDIT',
            'sample_count':n, 'poll_bounded_transition_count':count,
            'pod_subinterval_count':len(pods),
            'missing_canonical_evidence':missing,
            'canonical_event_count':0, 'qualified_online_stage':False,
            'eligible_for_live_action':False}


def _read_json(path: Path) -> dict:
    with path.open(encoding='utf-8') as fh: return json.load(fh)


def run_loop(*, slo_path: Path, budget_path: Path, output_dir: Path, phase: str,
             max_ticks: int, interval_seconds: float, max_window_age_seconds: float,
             canonical_path: Path | None = None, provenance_path: Path | None = None,
             diagnosis_fn: Callable[..., Any] = diagnose,
             sleep_fn: Callable[[float], None] = time.sleep,
             capture_fn: Callable[..., Any] | None = None) -> dict:
    if not 1 <= max_ticks <= 10000: raise ValueError('ticks out of range')
    if not 0 <= interval_seconds <= 3600: raise ValueError('interval out of range')
    if not 0 < max_window_age_seconds <= 3600: raise ValueError('freshness out of range')
    if output_dir.exists(): raise FileExistsError('output directory must be new')
    if not slo_path.is_file() or not budget_path.is_file(): raise FileNotFoundError('required inputs missing')
    if canonical_path is not None and not canonical_path.is_file(): raise FileNotFoundError(canonical_path)
    if provenance_path is not None and not provenance_path.is_file(): raise FileNotFoundError(provenance_path)
    provenance = _read_json(provenance_path) if provenance_path else None
    calib = load_budget(budget_path)
    output_dir.mkdir(parents=True, exist_ok=False)
    manifest = {'schema': SCHEMA, 'mode': 'READ_ONLY', 'phase': phase,
                'max_ticks': max_ticks, 'interval_seconds': interval_seconds,
                'max_window_age_seconds': max_window_age_seconds,
                'slo_source': str(slo_path), 'calibration_source': str(budget_path),
                'canonical_arrivals_source': str(canonical_path) if canonical_path else None,
                'offline_provenance_source': str(provenance_path) if provenance_path else None,
                'kubernetes_mutations': 0}
    with (output_dir / 'manifest.json').open('x', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2)
    done = 0
    for tick in range(1, max_ticks + 1):
        tick_dir = output_dir / f'tick-{tick:04d}'
        # Optional read-only candidate capture occurs BEFORE the decision cutoff.
        # It is explicitly unqualified and cannot supply T0-T8 canonical events.
        live_capture = capture_fn('net470-v3', 'net470-v3', 'processing-hpa',
                                  'app.kubernetes.io/name=processing') if capture_fn else None
        # Each tick reacquires contemporary HPA/EndpointSlice snapshots and
        # reopens the growing SLO log. No simulation snapshots are substituted.
        diagnosis_fn(slo_path=slo_path, budget_path=budget_path, output_dir=tick_dir,
                     phase=phase, canonical_path=canonical_path)
        bundle = _read_json(tick_dir / 'live-evidence-input.json')
        decision = _read_json(tick_dir / 'live-shadow-decision.json')
        record = interpret_tick(bundle, decision, max_window_age_seconds=max_window_age_seconds,
                                calibration=calib)
        if live_capture is not None:
            live_context = bind_live_candidates(live_capture, asof_utc=record['asof_utc'])
            with (tick_dir / 'live-stage-candidates.json').open('x', encoding='utf-8') as f:
                json.dump(live_capture, f, indent=2, sort_keys=True)
            record['live_stage_candidate_context'] = live_context
            record['blockers'] = list(dict.fromkeys(record['blockers'] + live_context['blockers']))
        if provenance is not None:
            record['offline_provenance_context'] = summarize_provenance(provenance, asof_utc=record['asof_utc'])
            record['blockers'] = list(dict.fromkeys(record['blockers'] + ['OFFLINE_PROVENANCE_NOT_LIVE_AUTHORIZATION']))
        record['algorithm2_readiness'] = algorithm2_readiness(bundle, decision, record)
        record['tick'] = tick
        with (tick_dir / 'episode-diagnosis.json').open('x', encoding='utf-8') as f:
            json.dump(record, f, indent=2, sort_keys=True)
        print(f"TICK={tick} PHASE={phase} STAGE={record['online_stage']} "
              f"FRESH={record['slo_evidence_fresh']} "
              f"ACTION={record['effective_action']} MUTATIONS=0", flush=True)
        done += 1
        if tick < max_ticks: sleep_fn(interval_seconds)
    summary = {'schema': SCHEMA, 'ticks_completed': done,
               'output_dir': str(output_dir), 'kubernetes_mutations': 0,
               'live_action_authorized': False}
    with (output_dir / 'summary.json').open('x', encoding='utf-8') as f:
        json.dump(summary, f, indent=2)
    return summary


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--slo-jsonl', required=True, type=Path)
    p.add_argument('--budgets', required=True, type=Path)
    p.add_argument('--output-dir', required=True, type=Path)
    p.add_argument('--phase', required=True, choices=['high-challenge','low-recovery','post-observation'])
    p.add_argument('--canonical-arrivals-jsonl', type=Path)
    p.add_argument('--offline-provenance-report', type=Path)
    p.add_argument('--ticks', type=int, default=12)
    p.add_argument('--interval-seconds', type=float, default=5)
    p.add_argument('--max-window-age-seconds', type=float, default=45)
    p.add_argument('--capture-live-stage-candidates', action='store_true',
                   help='Read-only per-tick HPA/pod/EndpointSlice receipt evidence; never authorizes action')
    a = p.parse_args(argv)
    result = run_loop(slo_path=a.slo_jsonl, budget_path=a.budgets,
                      output_dir=a.output_dir, phase=a.phase, max_ticks=a.ticks,
                      interval_seconds=a.interval_seconds,
                      max_window_age_seconds=a.max_window_age_seconds,
                      canonical_path=a.canonical_arrivals_jsonl,
                      provenance_path=a.offline_provenance_report,
                      capture_fn=capture_arrivals if a.capture_live_stage_candidates else None)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
