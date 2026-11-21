"""Arrival-time-aware, observation-only SLO measurement.

A row is *known* only after its ingestion by this monitor. Windows remain
provisional until the observation watermark. Incomplete windows are NOT good.
No controller action is authorized by this module.
"""
from __future__ import annotations
from datetime import datetime, timezone, timedelta
import math
from typing import Any

THETA_MS=123.472
WINDOW_SECONDS=15

def utc(value: str) -> datetime:
    v=datetime.fromisoformat(value.replace('Z','+00:00'))
    if v.tzinfo is None: raise ValueError('naive timestamp')
    return v.astimezone(timezone.utc)

def stamp(v: datetime) -> str:
    return v.astimezone(timezone.utc).isoformat().replace('+00:00','Z')

class OnlineSLO:
    """Append-only observation record; never revises a decision already emitted."""
    def __init__(self, *, phase: str, phase_start_utc: str, rate_rps: int,
                 duration_seconds: int, grace_seconds: float=2.0):
        if phase not in ('high-challenge','low-recovery','post-observation'):
            raise ValueError('unsupported phase')
        if rate_rps<=0 or duration_seconds<=0 or duration_seconds%15:
            raise ValueError('rate or duration invalid')
        if not (0<=grace_seconds<=30):raise ValueError('grace out of range')
        self.phase=phase
        self.start=utc(phase_start_utc)
        self.rate=rate_rps
        self.duration=duration_seconds
        self.grace=grace_seconds
        self.rows={}
        self.next_index=0
        self.bad=0
        self.good=0
        self.breach=False
        self.recovered=False
        self.audit=[]

    def ingest(self, raw: dict[str,Any], observed_at_utc: str) -> bool:
        """Only include records that were available at their actual ingestion."""
        receipt=utc(observed_at_utc)
        if raw.get('phase_id')!=self.phase: return False
        request_id=str(raw.get('request_id') or '')
        if not request_id:raise ValueError('request_id missing')
        scheduled=utc(raw['scheduled_time_utc'])
        if scheduled<self.start or scheduled>=self.start+timedelta(seconds=self.duration):return False
        if receipt<scheduled:raise ValueError('receipt precedes schedule')
        # Do not create an arrival timestamp from the source event time.
        completion=raw.get('client_completed_at_utc')
        if completion and utc(completion)>receipt:raise ValueError('completion is in future')
        prior=self.rows.get(request_id)
        if prior is not None:return False # first-seen wins; duplicates cannot silently change evidence
        self.rows[request_id]=(dict(raw),receipt)
        return True

    def emit_due(self, asof_utc: str) -> list[dict[str,Any]]:
        asof=utc(asof_utc)
        emitted=[]
        while self.next_index < self.duration//15:
            idx=self.next_index
            start=self.start+timedelta(seconds=15*idx)
            end=start+timedelta(seconds=15)
            if asof<end+timedelta(seconds=self.grace):break
            relevant=[]
            for record,arrival in self.rows.values():
                schedule=utc(record['scheduled_time_utc'])
                if start<=schedule<end and arrival<=asof:
                    relevant.append(record)
            count=len(relevant)
            expected=self.rate*15
            done=[r for r in relevant if str(r.get('outcome','')).lower()=='completed'
                  and r.get('client_elapsed_ms') not in ('',None)]
            latencies=[]
            for row in done:
                ms=float(row['client_elapsed_ms'])
                if not math.isfinite(ms) or ms<0:raise ValueError('invalid latency')
                latencies.append(ms)
            latencies.sort()
            p95=latencies[max(0,math.ceil(.95*len(latencies))-1)] if latencies else None
            complete=(count==expected)
            # count mismatch, errors, and missing latency are never good.
            good=complete and len(done)==expected and p95 is not None and p95<=THETA_MS
            if self.phase=='high-challenge':
                self.bad=0 if good else self.bad+1
                if self.bad>=2:self.breach=True
            else:
                self.good=self.good+1 if good else 0
                if self.good>=8:self.recovered=True
            result={'schema':'RBAAC-ONLINE-SLO-R01','phase_id':self.phase,
                    'window_index_in_phase':idx,'window_start_utc':stamp(start),
                    'window_end_utc':stamp(end),'observed_at_utc':stamp(asof),
                    'expected':expected,'scheduled_seen':count,'completed_seen':len(done),
                    'p95_ms':p95,'complete_asof':complete,'slo_good_asof':good,
                    'breach_streak':self.bad,'recovery_streak':self.good,
                    'breach_confirmed_in_phase':self.breach,
                    'recovery_confirmed_in_phase':self.recovered,
                    'action':'A0','authorized_live':False,
                    'qualification':'PROVISIONAL_ARRIVAL_TIME_WINDOW_NO_LIVE_STAGE'}
            self.audit.append(result);emitted.append(result);self.next_index+=1
        return emitted
