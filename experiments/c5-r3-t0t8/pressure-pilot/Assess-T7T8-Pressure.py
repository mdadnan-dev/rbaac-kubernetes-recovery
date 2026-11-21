"""Assess one read-only pressure pilot against the frozen candidate budget."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from audit_stage_capture import parse


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--episode', required=True, type=Path)
    p.add_argument('--audit', required=True, type=Path)
    p.add_argument('--budget', required=True, type=Path)
    p.add_argument('--output', required=True, type=Path)
    a = p.parse_args()
    if a.output.exists():
        p.error('output exists; refusing overwrite')
    try:
        audit = json.loads(a.audit.read_text(encoding='utf-8-sig'))
        budget = json.loads(a.budget.read_text(encoding='utf-8-sig'))
        recon = json.loads((a.episode / 'episode-final-reconciliation.json').read_text(encoding='utf-8-sig'))
        if audit.get('episode_id') is None or audit.get('schema') != 'NET470-C2-T0T8-PILOT-COVERAGE-R03':
            raise ValueError('R03 coverage audit required')
        if budget.get('schema') != 'NET470-C5R3-C2-T7T8-CANDIDATE-CALIBRATION-R01':
            raise ValueError('unexpected budget')
        phase_files = list((a.episode / 'phases/high-challenge').rglob('workload_phase.jsonl'))
        if len(phase_files) != 1:
            raise ValueError('high-challenge native phase record missing or ambiguous')
        phase_rows = [json.loads(line) for line in phase_files[0].read_text(encoding='utf-8-sig').splitlines() if line.strip()]
        if len(phase_rows) != 1:
            raise ValueError('high-challenge native phase record must be unique')
        native = phase_rows[0]
        if (native.get('phase_id') != 'high-challenge' or native.get('target_rate_rps') != 20.0
                or native.get('work_units') != 50000
                or native.get('source_version') != 'C5R3-T7T8-PRESSURE-R01'):
            raise ValueError('pressure workload contract mismatch')
        phases = {x['phase']: x for x in recon['phases']}
        high = phases.get('high-challenge') or {}
        if high.get('request_records') != 3600 or high.get('expected_records') != 3600:
            raise ValueError('high-challenge final coverage is incomplete')
        for phase, expected in (('low-recovery', 1500), ('post-observation', 150)):
            row = phases.get(phase) or {}
            if row.get('request_records') != expected or row.get('expected_records') != expected:
                raise ValueError(f'{phase} final coverage is incomplete')
        if recon.get('kubernetes_mutations_by_rbaac') != 0:
            raise ValueError('unexpected RBAAC mutation')
        t7s = audit['t0_t8']['T7']['candidate_examples']
        if not t7s:
            raise ValueError('T7 application trace candidate missing')
        t7 = min(t7s, key=lambda x: parse(x[2]))
        t8s = audit['t0_t8']['T8']['candidate_examples']
        phase_start = parse(audit['t0_t8']['T0']['occurred_at_utc'])
        phase_end = phase_start.timestamp() + 180
        if t8s:
            t8 = min(t8s, key=lambda x: parse(x[1]))
            duration = (parse(t8[1]) - parse(t7[2])).total_seconds()
            censored = False
        else:
            duration = max(0.0, phase_end - parse(t7[2]).timestamp())
            censored = True
        threshold = float(budget['budget_seconds'])
        pressure = censored or duration > threshold
        result = {
            'schema': 'NET470-C5R3-T7T8-PRESSURE-ASSESSMENT-R01',
            'qualification': 'READ_ONLY_SCENARIO_FEASIBILITY_NOT_ACTION_EFFICACY',
            'episode_id': audit['episode_id'],
            'work_units': 50000,
            't7_pod_uid': t7[0], 't7_pod_name': t7[1],
            't7_utc': t7[2], 't7_available_utc': t7[3],
            't8_utc': t8[1] if t8s else None,
            't7_t8_seconds_or_censored_followup': round(duration, 6),
            't8_right_censored_at_challenge_end': censored,
            'candidate_budget_seconds': threshold,
            'pressure_threshold_crossed': pressure,
            'sustained_challenge_recovery_observed': audit.get('challenge_eight_window_recovery_end_utc') is not None,
            'live_action_authorized': False,
            'kubernetes_mutations_by_rbaac': 0,
            'next_gate': ('REVIEW_FOR_MATCHED_TREATMENT_DESIGN' if pressure
                          else 'PRESSURE_NOT_ESTABLISHED_DO_NOT_RUN_TREATMENT')
        }
        a.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        print('T7_T8_PRESSURE_ESTABLISHED=' + str(pressure).upper())
        print('LIVE_ACTION_AUTHORIZED=FALSE')
        print('OUTPUT=' + str(a.output))
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        p.error(str(exc))


if __name__ == '__main__':
    main()
