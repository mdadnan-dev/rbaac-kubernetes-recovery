"""Read-only implementation of proposed RBAAC Algorithm 1 diagnostic score.

Consumes an already validated as-of contiguous stage result, not raw Kubernetes
candidate events. Supporting checks remain externally supplied and must be
independently audited; this module NEVER authorizes a Kubernetes action.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .core import Policy, normalized_excess, evidence_fraction, ACTION_STAGE_MAP


def score_stage(*, stage_state: Mapping[str, Any], calibration: Mapping[str, Any],
                supporting_checks: Mapping[str, bool | None] | None,
                hpa: Mapping[str, Any] | None, eta: float = Policy().eta) -> dict[str, Any]:
    """Evaluate Eq. (5),(6) without treating diagnosis as action authorization.

    Only the existing A1/T1_T2 HPA-floor mapping has concrete actionability
    logic. The other A2-A5 catalog actions are proposed but not validated.
    """
    if not math.isfinite(eta) or eta <= 0:
        raise ValueError('eta must be positive and finite')
    if stage_state.get('quality') != 'OBSERVED_CONTIGUOUS_BOUNDARIES':
        return _result(None, None, None, 0, 0.0, False,
                       'STAGE_BOUNDARIES_NOT_QUALIFIED', eta)
    stage = stage_state.get('stage')
    if stage not in calibration.get('budgets', {}):
        return _result(None, None, None, 0, 0.0, False, 'STAGE_BUDGET_MISSING', eta)
    elapsed = float(stage_state['elapsed_seconds'])
    budget = float(calibration['budgets'][stage]['budget_seconds'])
    excess = normalized_excess(elapsed, budget)
    if not isinstance(supporting_checks, dict) or not supporting_checks:
        return _result(stage, budget, excess, 0, 0.0, False,
                       'INDEPENDENT_STAGE_CHECKS_MISSING', eta)
    if not all(isinstance(k, str) and k.strip() and type(v) in (bool, type(None))
               for k, v in supporting_checks.items()):
        raise ValueError('supporting checks must be named and boolean/None')
    g = evidence_fraction(supporting_checks)
    h = 0
    reason = 'STAGE_ACTION_UNIMPLEMENTED'
    if stage == 'T1_T2':
        if not isinstance(hpa, dict):
            reason = 'HPA_STATE_MISSING'
        else:
            cr = hpa.get('current_replicas')
            dr = hpa.get('desired_replicas')
            ready = hpa.get('ready_endpoints')
            lo = hpa.get('min_replicas')
            hi = hpa.get('max_replicas')
            if any(type(v) is not int for v in (cr, dr, ready, lo, hi)):
                reason = 'HPA_ACTIONABILITY_FIELDS_MISSING'
            elif 1 <= lo <= cr == dr == ready < hi <= 5 and lo <= cr:
                h = 1
                reason = 'SCORE_BELOW_ETA'
            else:
                reason = 'HPA_FLOOR_NOT_ACTIONABLE'
    score = excess * g * h
    if h and score >= eta:
        reason = 'PROVISIONAL_SCORE_MEETS_ETA_SOURCE_AUDIT_REQUIRED'
    return _result(stage, budget, excess, h, g, bool(h and score >= eta),
                   reason, eta)


def _result(stage, budget, excess, h, g, passes, reason, eta):
    score = (excess or 0.0) * g * h
    return {'schema': 'RBAAC-V1-ALGORITHM1-DIAGNOSIS-R01',
            'stage': stage, 'budget_seconds': budget,
            'normalized_excess': excess, 'evidence_fraction': g,
            'temporal_actionability': h, 'diagnosis_score': round(score, 8),
            'eta': eta, 'provisional_threshold_met': passes,
            'qualified_live_diagnosis': False,
            'authorized_live': False, 'reason': reason,
            'limitations': ['Supporting checks and stage identity require independent provenance audit',
                            'Eta is an uncalibrated development default unless separately validated',
                            'A2-A5 and recovery credit are not implemented live']}
