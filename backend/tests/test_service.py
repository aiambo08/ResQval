"""Invariantes del núcleo operativo."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import DIRECTOR, OPERATOR, Clock, cid

from resqval import commands as c
from resqval.domain import AssignmentAction as A
from resqval.domain import DomainError, Role
from resqval.festival import load_festival
from resqval.service import Service


def incident(svc: Service, text: str = "Persona desmayada en la pista", **kw) -> int:
    return svc.execute(c.CreateIncident(command_id=cid(), text=text, **kw), OPERATOR).incident_id


def actor(svc: Service, name: str = "Marta", roles=(Role.sanitario,), **kw) -> int:
    cmd = c.CreateActor(command_id=cid(), name=name, roles=list(roles), **kw)
    return svc.execute(cmd, OPERATOR).actor_id


def offer(svc: Service, iid: int, aid: int, role: Role = Role.sanitario, **kw) -> int:
    cmd = c.Offer(command_id=cid(), incident_id=iid, actor_id=aid, role=role, **kw)
    return svc.execute(cmd, OPERATOR).assignment_id


def act(svc: Service, asg_id: int, action: A, **kw) -> None:
    version = next(a.version for a in svc.snapshot().assignments if a.id == asg_id)
    cmd = c.UpdateAssignment(
        command_id=cid(), assignment_id=asg_id, expected_version=version, action=action, **kw
    )
    svc.execute(cmd, OPERATOR)


def assignment(svc: Service, asg_id: int):
    return next(a for a in svc.snapshot().assignments if a.id == asg_id)


def get_incident(svc: Service, iid: int):
    return next(i for i in svc.snapshot().incidents if i.id == iid)


def errcode(excinfo: pytest.ExceptionInfo[DomainError]) -> str:
    return excinfo.value.code


# ---------------------------------------------------------------- incidentes


def test_create_incident_applies_triage_and_coverage(service: Service) -> None:
    iid = incident(service, "Chica inconsciente, no respira, en los aseos")
    inc = get_incident(service, iid)
    assert inc.life_threat and inc.severity == 4
    assert inc.zone_id == "banos"
    assert inc.coverage[Role.sanitario].needed == 2
    assert inc.uncovered == 2
    assert inc.triage and "riesgo vital" in inc.triage.explanation


def test_operator_values_override_triage(service: Service) -> None:
    iid = incident(
        service, "Persona desmayada", severity=1, needs={Role.seguridad: 1}, zone_id="vip"
    )
    inc = get_incident(service, iid)
    assert inc.severity == 1 and inc.zone_id == "vip"
    assert inc.needs == {Role.seguridad: 1}
    assert inc.triage and inc.triage.suggested_severity >= 2


def test_unknown_zone_is_rejected(service: Service) -> None:
    with pytest.raises(DomainError) as e:
        incident(service, zone_id="luna")
    assert errcode(e) == "unknown_zone"


def test_life_threat_forces_critical_severity_on_update(service: Service) -> None:
    iid = incident(service, "Un chico se ha caído")
    inc = get_incident(service, iid)
    cmd = c.UpdateIncident(
        command_id=cid(),
        incident_id=iid,
        expected_version=inc.version,
        life_threat=True,
        severity=2,
    )
    service.execute(cmd, OPERATOR)
    assert get_incident(service, iid).severity == 4


def test_stale_version_is_a_conflict(service: Service) -> None:
    iid = incident(service)
    v = get_incident(service, iid).version
    first = c.UpdateIncident(command_id=cid(), incident_id=iid, expected_version=v, severity=3)
    service.execute(first, OPERATOR)
    second = c.UpdateIncident(command_id=cid(), incident_id=iid, expected_version=v, severity=1)
    with pytest.raises(DomainError) as e:
        service.execute(second, DIRECTOR)
    assert errcode(e) == "version_conflict" and e.value.status == 409
    assert get_incident(service, iid).severity == 3


def test_idempotent_command_and_reused_id(service: Service) -> None:
    cmd = c.CreateIncident(command_id="cmd-fijo-0001", text="Robo de un móvil")
    first = service.execute(cmd, OPERATOR)
    again = service.execute(cmd, OPERATOR)
    assert again.duplicate and again.incident_id == first.incident_id
    assert len(service.snapshot().incidents) == 1
    with pytest.raises(DomainError) as e:
        service.execute(c.CreateIncident(command_id="cmd-fijo-0001", text="Otro"), OPERATOR)
    assert errcode(e) == "command_id_reused"


def test_close_completes_on_scene_and_cancels_the_rest(service: Service) -> None:
    iid = incident(service, "Pelea con un herido sangrando")
    medic, guard = actor(service), actor(service, "Pablo", (Role.seguridad,))
    a1 = offer(service, iid, medic)
    a2 = offer(service, iid, guard, Role.seguridad)
    act(service, a1, A.accept)
    act(service, a1, A.arrive)
    v = get_incident(service, iid).version
    service.execute(
        c.CloseIncident(command_id=cid(), incident_id=iid, expected_version=v, reason="resolved"),
        OPERATOR,
    )
    assert assignment(service, a1).status == "completed"
    assert assignment(service, a2).status == "cancelled"
    assert all(a.active_assignment_id is None for a in service.snapshot().actors)
    with pytest.raises(DomainError) as e:
        offer(service, iid, medic)
    assert errcode(e) == "incident_closed"


def test_duplicate_requires_target(service: Service) -> None:
    first, second = incident(service), incident(service)
    v = get_incident(service, second).version
    bad = c.CloseIncident(
        command_id=cid(), incident_id=second, expected_version=v, reason="duplicate"
    )
    with pytest.raises(DomainError):
        service.execute(bad, OPERATOR)
    ok = c.CloseIncident(
        command_id=cid(),
        incident_id=second,
        expected_version=v,
        reason="duplicate",
        duplicate_of=first,
    )
    service.execute(ok, OPERATOR)
    assert get_incident(service, second).duplicate_of == first


# ---------------------------------------------------------------- asignaciones


def test_full_lifecycle_records_each_fact(service: Service, clock: Clock) -> None:
    iid, aid = incident(service), actor(service)
    asg = offer(service, iid, aid)
    assert get_incident(service, iid).coverage[Role.sanitario].offered == 1
    clock.advance(10)
    act(service, asg, A.accept)
    act(service, asg, A.en_route, eta_minutes=4)
    act(service, asg, A.arrive)
    a = assignment(service, asg)
    assert a.status == "on_scene" and a.eta_minutes == 4
    assert a.accepted_at and a.en_route_at and a.on_scene_at
    act(service, asg, A.complete)
    assert assignment(service, asg).status == "completed"
    assert next(x for x in service.snapshot().actors if x.id == aid).active_assignment_id is None


def test_cannot_skip_steps(service: Service) -> None:
    iid, aid = incident(service), actor(service)
    asg = offer(service, iid, aid)
    with pytest.raises(DomainError) as e:
        act(service, asg, A.complete)
    assert errcode(e) == "invalid_transition"


def test_en_route_requires_eta(service: Service) -> None:
    iid, aid = incident(service), actor(service)
    asg = offer(service, iid, aid)
    act(service, asg, A.accept)
    with pytest.raises(DomainError) as e:
        act(service, asg, A.en_route)
    assert errcode(e) == "eta_required"


def test_one_active_assignment_per_person(service: Service) -> None:
    i1, i2, aid = incident(service), incident(service), actor(service)
    offer(service, i1, aid)
    with pytest.raises(DomainError) as e:
        offer(service, i2, aid)
    assert errcode(e) == "actor_busy"


def test_offer_checks_role_and_availability(service: Service) -> None:
    iid = incident(service)
    guard = actor(service, "Pablo", (Role.seguridad,))
    with pytest.raises(DomainError) as e:
        offer(service, iid, guard, Role.sanitario)
    assert errcode(e) == "role_mismatch"
    off = actor(service, "Eva", available=False)
    with pytest.raises(DomainError) as e:
        offer(service, iid, off)
    assert errcode(e) == "actor_unavailable"


def test_decline_frees_person_and_need_reappears(service: Service) -> None:
    iid, aid = incident(service), actor(service)
    asg = offer(service, iid, aid)
    assert get_incident(service, iid).uncovered == 0
    act(service, asg, A.decline, reason="atendiendo a otra persona")
    assert get_incident(service, iid).uncovered == 1
    assert next(x for x in service.snapshot().actors if x.id == aid).active_assignment_id is None


def test_unanswered_offer_expires(service: Service, clock: Clock) -> None:
    iid, aid = incident(service), actor(service)
    asg = offer(service, iid, aid, ttl_seconds=60)
    clock.advance(59)
    assert service.maintain() is False
    clock.advance(2)
    assert service.maintain() is True
    assert assignment(service, asg).status == "expired"
    assert any(e.kind == "assignment.expired" for e in service.snapshot().events)
    offer(service, iid, aid)  # vuelve a estar libre


def test_accepted_offer_does_not_expire(service: Service, clock: Clock) -> None:
    iid, aid = incident(service), actor(service)
    asg = offer(service, iid, aid, ttl_seconds=60)
    act(service, asg, A.accept)
    clock.advance(3600)
    service.maintain()
    assert assignment(service, asg).status == "accepted"


def test_reducing_needs_keeps_active_team(service: Service) -> None:
    iid = incident(service, "Persona inconsciente, no respira")
    m1, m2 = actor(service, "M1"), actor(service, "M2")
    a1, a2 = offer(service, iid, m1), offer(service, iid, m2)
    act(service, a1, A.accept)
    v = get_incident(service, iid).version
    service.execute(
        c.UpdateIncident(
            command_id=cid(),
            incident_id=iid,
            expected_version=v,
            life_threat=False,
            severity=2,
            needs={Role.sanitario: 1},
            reason="ya respira",
        ),
        OPERATOR,
    )
    inc = get_incident(service, iid)
    assert inc.uncovered == 0 and inc.severity == 2
    # Nadie se retira de golpe: el operador decide a quién liberar.
    assert assignment(service, a1).status == "accepted"
    assert assignment(service, a2).status == "offered"


# ---------------------------------------------------------------- aprobaciones


def test_grave_action_needs_director(service: Service) -> None:
    iid = incident(service, "Avalancha en la valla del escenario principal")
    res = service.execute(
        c.ProposeApproval(
            command_id=cid(),
            kind="evacuate",
            reason="Riesgo de aplastamiento",
            incident_id=iid,
            zone_id="escenario_1",
        ),
        OPERATOR,
    )
    approval = service.snapshot().approvals[0]
    assert approval.status == "pending"
    decide = c.DecideApproval(
        command_id=cid(),
        approval_id=res.approval_id,
        expected_version=approval.version,
        approved=True,
    )
    with pytest.raises(DomainError) as e:
        service.execute(decide, OPERATOR)
    assert errcode(e) == "director_required" and e.value.status == 403
    service.execute(decide, DIRECTOR)
    decided = service.snapshot().approvals[0]
    assert decided.status == "approved" and decided.decided_by == "Ana"


def test_pending_approval_expires(service: Service, clock: Clock) -> None:
    service.execute(
        c.ProposeApproval(command_id=cid(), kind="stop_show", reason="Tormenta eléctrica"),
        OPERATOR,
    )
    clock.advance(601)
    service.maintain()
    approval = service.snapshot().approvals[0]
    assert approval.status == "expired"
    late = c.DecideApproval(
        command_id=cid(), approval_id=approval.id, expected_version=approval.version, approved=True
    )
    with pytest.raises(DomainError) as e:
        service.execute(late, DIRECTOR)
    assert errcode(e) == "approval_closed"


# ---------------------------------------------------------------- persistencia y consultas


def test_state_survives_restart(tmp_path: Path, clock: Clock) -> None:
    path = tmp_path / "persist.sqlite"
    svc = Service(path, load_festival(), clock=clock)
    iid, aid = incident(svc), actor(svc)
    asg = offer(svc, iid, aid)
    act(svc, asg, A.accept)
    revision = svc.revision
    svc.close()

    again = Service(path, load_festival(), clock=clock)
    state = again.snapshot()
    assert state.revision == revision
    assert [i.id for i in state.incidents] == [iid]
    assert state.assignments[0].status == "accepted"
    assert state.actors[0].active_assignment_id == asg
    again.close()


def test_candidates_prefer_same_zone_and_skip_busy(service: Service) -> None:
    iid = incident(service, "Mareo en los aseos")
    near = actor(service, "Cerca", zone_id="banos")
    actor(service, "Lejos", zone_id="parking")
    busy = actor(service, "Ocupada", zone_id="banos")
    actor(service, "Vigilante", (Role.seguridad,), zone_id="banos")
    offer(service, incident(service), busy)
    names = [x.name for x in service.candidates(iid)]
    assert names == ["Cerca", "Lejos"]
    assert service.candidates(iid)[0].actor_id == near


def test_revision_increases_only_on_change(service: Service) -> None:
    start = service.revision
    incident(service)
    assert service.revision == start + 1
    service.maintain()
    assert service.revision == start + 1


def test_completed_task_keeps_its_need_covered(service: Service) -> None:
    iid = incident(service, "Mareo en la pista", needs={Role.sanitario: 1})
    aid = actor(service)
    asg_id = offer(service, iid, aid)
    for action in (A.accept, A.arrive, A.complete):
        act(service, asg_id, action)
    inc = get_incident(service, iid)
    assert inc.uncovered == 0 and inc.coverage[Role.sanitario].done == 1
    assert service.candidates(iid) == []
