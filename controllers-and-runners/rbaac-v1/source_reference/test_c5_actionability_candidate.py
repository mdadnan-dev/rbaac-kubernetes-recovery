"""Unit-level verification only; no Kubernetes or measured recovery outcomes."""
from c5_actionability_candidate import Controller, State, observation


def breach(c, **kwargs):
    opts=dict(phase="high-challenge", client_p95_ms=500.0, current_replicas=3,
              desired_replicas=3, ready_endpoints=3)
    opts.update(kwargs)
    c.observe(observation(**opts))
    return c.observe(observation(**opts))


def test_no_nonactionable_initial_floor():
    c=Controller()
    r=breach(c)
    assert r["action"]=="HOLD" and not r["authorized"]
    assert r["reason"]=="no_immediate_capacity_gain"
    assert not c.floor_active


def test_ceil_at_five_no_action():
    c=Controller()
    r=breach(c,current_replicas=5,desired_replicas=5,ready_endpoints=5)
    assert not r["authorized"] and r["reason"]=="replica_ceiling_already_reached"
    r=c.observe(observation(phase="high-challenge",client_p95_ms=500,
                elapsed_recovery_seconds=110,current_replicas=5,
                desired_replicas=5,ready_endpoints=5))
    assert r["action"]=="HOLD" and r["reason"]=="replica_ceiling_already_reached"


def test_actionable_escalation_once():
    c=Controller()
    breach(c)
    r=c.observe(observation(phase="high-challenge",client_p95_ms=500,
               elapsed_recovery_seconds=90,current_replicas=3,
               desired_replicas=3,ready_endpoints=3))
    assert r["authorized"] and r["action"]=="HPA_MIN_TO_5"
    assert r["reason"]=="t7_t8_budget_exceeded_actionable_escalation"
    r=c.observe(observation(phase="high-challenge",client_p95_ms=500,
               elapsed_recovery_seconds=105,current_replicas=5,
               desired_replicas=5,ready_endpoints=5))
    assert r["action"]=="HOLD" and not r["authorized"]


def test_prebudget_and_readiness_gates():
    c=Controller()
    breach(c)
    r=c.observe(observation(phase="high-challenge",client_p95_ms=500,
               elapsed_recovery_seconds=60,current_replicas=3,
               desired_replicas=3,ready_endpoints=3))
    assert r["reason"]=="guarded_escalation_budget_pending"
    r=c.observe(observation(phase="high-challenge",client_p95_ms=500,
               elapsed_recovery_seconds=90,current_replicas=3,
               desired_replicas=4,ready_endpoints=3))
    assert r["reason"]=="desired_replicas_not_ready" and not r["authorized"]


def test_healthy_and_restore():
    c=Controller()
    r=c.observe(observation())
    assert r["action"]=="HOLD" and not r["authorized"]
    breach(c)
    for i in range(8):
        r=c.observe(observation(phase="low-recovery",client_p95_ms=100,
            elapsed_recovery_seconds=130+i*15,current_replicas=3,
            desired_replicas=3,ready_endpoints=3))
    assert r["state"]==State.RECOVERED.value
    assert r["action"]=="RESTORE_EXACT_HPA_SPEC" and r["authorized"]


def test_fail_safe_missing_and_censor():
    c=Controller()
    r=c.observe({})
    assert r["state"]==State.FAIL_SAFE.value and r["action"]=="RESTORE_EXACT_HPA_SPEC"
    c=Controller()
    breach(c)
    r=c.observe(observation(phase="low-recovery",elapsed_recovery_seconds=301,
            current_replicas=3,desired_replicas=3,ready_endpoints=3))
    assert r["state"]==State.CENSORED.value and r["action"]=="RESTORE_EXACT_HPA_SPEC"


if __name__=="__main__":
    tests=[value for name,value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print(f"PASS: {test.__name__}")
    print(f"TOTAL: {len(tests)} tests passed")
