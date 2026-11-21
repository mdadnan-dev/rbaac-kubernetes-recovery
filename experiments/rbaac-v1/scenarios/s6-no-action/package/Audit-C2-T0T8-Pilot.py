"""Read-only pilot coverage report; raw candidates never become canonical stages."""
import argparse
import csv
import json
from pathlib import Path

from audit_stage_capture import audit_file, parse


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def candidate_time(value, t0):
    try:
        return value and parse(value) >= parse(t0)
    except (ValueError, TypeError):
        return False


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--episode', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    if a.output.exists():
        p.error('output exists; refusing overwrite')
    root = a.episode
    try:
        stage = audit_file(root / 'canonical-stage-events.jsonl')
        t0 = stage['boundaries']['T0']['occurred_at_utc']
        candidates = {f'T{i}': set() for i in range(2, 9)}
        new_pods = {}
        sample_dirs = sorted((root / 'k8s-raw').glob('sample-*'))
        receipts = [folder for folder in sample_dirs if (folder / 'receipt.json').is_file()]
        if not receipts:
            raise ValueError('no Kubernetes raw capture samples')
        for folder in receipts:
            receipt = read(folder / 'receipt.json')['captured_at_utc']
            events = read(folder / 'events.json')['items']
            for ev in events:
                if ev.get('reason') != 'SuccessfulRescale':
                    continue
                ts = ev.get('eventTime') or ev.get('lastTimestamp') or ev.get('firstTimestamp')
                owner = ev.get('involvedObject') or {}
                if candidate_time(ts, t0) and owner.get('kind') == 'HorizontalPodAutoscaler' and owner.get('name') == 'processing-hpa':
                    # One Kubernetes Event can appear in many successive snapshots.
                    candidates['T2'].add((ev.get('metadata', {}).get('uid', ''), ts, ev.get('message', '')))
            pods = read(folder / 'pods.json')['items']
            for pod in pods:
                name = pod.get('metadata', {}).get('name', '')
                created = pod.get('metadata', {}).get('creationTimestamp')
                if not candidate_time(created, t0):
                    continue
                if not name.startswith('processing-'):
                    continue
                uid = pod.get('metadata', {}).get('uid', '')
                new_pods[uid] = name
                candidates['T3'].add((uid, name, created))
                for cond in pod.get('status', {}).get('conditions') or []:
                    if cond.get('type') == 'PodScheduled' and cond.get('status') == 'True':
                        ts = cond.get('lastTransitionTime')
                        if candidate_time(ts, t0):
                            candidates['T4'].add((uid, name, ts))
                    if cond.get('type') == 'Ready' and cond.get('status') == 'True':
                        ts = cond.get('lastTransitionTime')
                        if candidate_time(ts, t0):
                            candidates['T6'].add((uid, name, ts))
                for cs in pod.get('status', {}).get('containerStatuses') or []:
                    ts = (cs.get('state', {}).get('running') or {}).get('startedAt')
                    if candidate_time(ts, t0):
                        candidates['T5'].add((uid, name, ts))
        response_files = sorted(root.glob('phases/*/workload/*.csv'))
        response_rows = 0
        response_identity_keys = set()
        first_activation_by_pod = {}
        for f in response_files:
            with f.open(encoding='utf-8-sig', newline='') as handle:
                for row in csv.DictReader(handle):
                    if row.get('response_json'):
                        response_rows += 1
                        body = json.loads(row['response_json'])
                        processing = (body.get('identities') or {}).get('processing') or {}
                        response_identity_keys.update(processing.keys())
                        uid = processing.get('pod_uid')
                        completed = (body.get('timestamps') or {}).get('processing_completed_at_utc')
                        available = row.get('client_completed_at_utc')
                        if (uid in new_pods and processing.get('pod_name') == new_pods[uid]
                                and body.get('request_id') == row.get('request_id')
                                and candidate_time(completed, t0) and available
                                and parse(available) >= parse(completed)):
                            candidate = (uid, new_pods[uid], completed, available, row['request_id'])
                            if uid not in first_activation_by_pod or parse(completed) < parse(first_activation_by_pod[uid][2]):
                                first_activation_by_pod[uid] = candidate
        candidates['T7'].update(first_activation_by_pod.values())
        high_file = root / 'phases/high-challenge/observation/online-slo.jsonl'
        high = [json.loads(line) for line in high_file.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
        breach = next((r for r in high if r.get('breach_confirmed_in_phase') is True), None)
        first_t7 = min((parse(r[2]) for r in candidates['T7']), default=None)
        first_high_compliant = None
        high_stable = None
        streak = 0
        for row in high:
            end = parse(row['window_end_utc'])
            if breach is None or end < parse(breach['window_end_utc']):
                continue
            good = (row.get('complete_asof') is True and row.get('slo_good_asof') is True
                    and first_t7 is not None and parse(row['window_start_utc']) >= first_t7)
            streak = streak + 1 if good else 0
            if good and first_high_compliant is None:
                first_high_compliant = row
                candidates['T8'].add((str(row['window_index_in_phase']), row['window_end_utc'], row['observed_at_utc']))
            if streak >= 8 and high_stable is None:
                high_stable = row
        low_file = root / 'phases/low-recovery/observation/online-slo.jsonl'
        low = [json.loads(line) for line in low_file.read_text(encoding='utf-8-sig').splitlines() if line.strip()] if low_file.is_file() else []
        low_first = next((r for r in low if r.get('complete_asof') is True and r.get('slo_good_asof') is True), None)
        low_stable = next((r for r in low if r.get('recovery_confirmed_in_phase') is True), None)
        coverage = {}
        for boundary in ('T0', 'T1'):
            coverage[boundary] = stage['boundaries'][boundary]
        for boundary in (f'T{i}' for i in range(2, 9)):
            items = sorted(candidates[boundary])
            coverage[boundary] = {'status': 'CANDIDATE_UNQUALIFIED' if items else 'MISSING',
                                  'candidate_count': len(items), 'candidate_examples': items[:5]}
        coverage['T7']['reason'] = 'Nested processing pod UID and request timestamp found in response; independently verify source provenance and causal sequence.' if candidates['T7'] else 'No request trace matched a newly created processing pod.'
        result = {'schema': 'NET470-C2-T0T8-PILOT-COVERAGE-R03',
                  'qualification': 'READ_ONLY_COVERAGE_NOT_CANONICAL_T2_T8',
                  'episode_id': stage['episode_id'], 'k8s_sample_count': len(receipts),
                  'incomplete_raw_sample_count': len(sample_dirs) - len(receipts),
                  'response_rows': response_rows, 'response_identity_keys': sorted(response_identity_keys),
                  'challenge_breach_window_end_utc': breach['window_end_utc'] if breach else None,
                  'challenge_first_compliant_after_breach_window_end_utc': first_high_compliant['window_end_utc'] if first_high_compliant else None,
                  'challenge_eight_window_recovery_end_utc': high_stable['window_end_utc'] if high_stable else None,
                  'low_recovery_first_compliant_window_end_utc': low_first['window_end_utc'] if low_first else None,
                  'low_recovery_eight_window_recovery_end_utc': low_stable['window_end_utc'] if low_stable else None,
                  't0_t8': coverage, 'kubernetes_mutations_by_pilot': 0,
                  'limitations': ['T2–T6 native candidates need deployment/pod causal matching, timestamp precision and sequence audit.',
                                  'T7 response trace is a candidate until independently verified and recorded with its online availability.',
                                  'T8 is first complete compliant high-challenge window after breach and T7; eight consecutive complete compliant windows establish sustained recovery separately.',
                                  'Low-recovery compliance is a different workload stratum and is not substituted for challenge T8.',
                                  'No missing boundary is assigned zero duration; no C5-R3 efficacy inferred.']}
        a.output.parent.mkdir(parents=True, exist_ok=True)
        a.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        print('T0_T1_QUALIFIED=' + str(all(coverage[t].get('qualified_and_attested') for t in ('T0', 'T1'))).upper())
        print('FULL_T0_T8_QUALIFIED=FALSE')
        print('OUTPUT=' + str(a.output))
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
        p.error(str(exc))


if __name__ == '__main__':
    main()
