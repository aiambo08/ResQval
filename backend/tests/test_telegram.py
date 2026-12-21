"""Fase 2: Telegram (personal con botones, ciudadanos, escalado y outbox)."""

from __future__ import annotations

import asyncio
import itertools

import pytest
from conftest import OPERATOR, Clock, cid

from resqval import commands as c
from resqval.auth import citizen_operator, staff_operator
from resqval.bot import Bot
from resqval.channels import DeliveryError, Message
from resqval.channels.fake import FakeChannel
from resqval.domain import AssignmentAction as A
from resqval.domain import DomainError, Role
from resqval.service import Service
from resqval.worker import deliver_once

_updates = itertools.count(1000)
_callbacks = itertools.count(1)


# ---------------------------------------------------------------- utilidades


def message(chat_id: int, text: str | None = None, **extra) -> dict:
    m = {
        "message_id": next(_updates),
        "chat": {"id": chat_id, "type": "private"},
        "from": {"id": chat_id, "first_name": "Ana"},
        **extra,
    }
    if text is not None:
        m["text"] = text
    return {"update_id": next(_updates), "message": m}


def button(chat_id: int, data: str) -> dict:
    return {
        "update_id": next(_updates),
        "callback_query": {
            "id": f"cb{next(_callbacks)}",
            "from": {"id": chat_id, "first_name": "Ana"},
            "data": data,
            "message": {"message_id": 1, "chat": {"id": chat_id, "type": "private"}},
        },
    }


def pending(svc: Service, chat_id: int | None = None) -> list[dict]:
    sql = "SELECT * FROM deliveries WHERE status = 'pending'"
    params: tuple = ()
    if chat_id is not None:
        sql += " AND address = ?"
        params = (str(chat_id),)
    rows = svc.conn.execute(sql + " ORDER BY id", params).fetchall()
    return [{**dict(r), "message": Message.from_json(r["message"])} for r in rows]


def texts(svc: Service, chat_id: int) -> list[str]:
    return [d["message"].text for d in pending(svc, chat_id)]


def button_data(m: Message) -> list[str]:
    return [b.data for row in m.buttons for b in row]


def deliver(svc: Service, channel: FakeChannel) -> None:
    while asyncio.run(deliver_once(svc, channel)):
        pass


def new_actor(svc: Service, name: str, roles=(Role.sanitario,), zone: str | None = None) -> int:
    cmd = c.CreateActor(command_id=cid(), name=name, roles=list(roles), zone_id=zone)
    return svc.execute(cmd, OPERATOR).actor_id


def link(svc: Service, bot: Bot, actor_id: int, chat_id: int) -> None:
    svc.execute(c.InviteActor(command_id=cid(), actor_id=actor_id), OPERATOR)
    code = next(a.invite_code for a in svc.snapshot().actors if a.id == actor_id)
    bot.handle(message(chat_id, f"/start {code}"))


def new_incident(svc: Service, text: str = "Persona desmayada", **kw) -> int:
    return svc.execute(c.CreateIncident(command_id=cid(), text=text, **kw), OPERATOR).incident_id


def offer(svc: Service, iid: int, aid: int, role: Role = Role.sanitario) -> int:
    cmd = c.Offer(command_id=cid(), incident_id=iid, actor_id=aid, role=role)
    return svc.execute(cmd, OPERATOR).assignment_id


def asg(svc: Service, asg_id: int):
    return next(a for a in svc.snapshot().assignments if a.id == asg_id)


def inc(svc: Service, iid: int):
    return next(i for i in svc.snapshot().incidents if i.id == iid)


def events(svc: Service, kind: str) -> list[str]:
    return [e.summary for e in svc.snapshot().events if e.kind == kind]


@pytest.fixture
def bot(service: Service) -> Bot:
    return Bot(service)


MARTA, LUIS, CIUDADANO = 111, 222, 999


# ---------------------------------------------------------------- vinculación


def test_invite_links_staff_and_welcomes(service: Service, bot: Bot) -> None:
    aid = new_actor(service, "Marta")
    service.execute(c.InviteActor(command_id=cid(), actor_id=aid), OPERATOR)
    actor = service.snapshot().actors[0]
    code = actor.invite_code
    assert code and not actor.telegram_linked

    bot.handle(message(MARTA, f"/start {code}"))
    actor = service.snapshot().actors[0]
    assert actor.telegram_linked and actor.invite_code is None
    assert "Quedas vinculado/a" in texts(service, MARTA)[0]
    assert events(service, "actor.linked")

    # El código es de un solo uso.
    bot.handle(message(LUIS, f"/start {code}"))
    assert "no es válido" in texts(service, LUIS)[0]


def test_invite_expires(service: Service, bot: Bot, clock: Clock) -> None:
    aid = new_actor(service, "Marta")
    service.execute(c.InviteActor(command_id=cid(), actor_id=aid), OPERATOR)
    code = service.snapshot().actors[0].invite_code
    clock.advance(49 * 3600)
    assert service.snapshot().actors[0].invite_code is None
    bot.handle(message(MARTA, f"/start {code}"))
    assert not service.snapshot().actors[0].telegram_linked


def test_unlink_from_sala_and_from_chat(service: Service, bot: Bot) -> None:
    aid = new_actor(service, "Marta")
    link(service, bot, aid, MARTA)
    bot.handle(message(MARTA, "/salir"))
    assert not service.snapshot().actors[0].telegram_linked
    link(service, bot, aid, MARTA)
    service.execute(c.UnlinkTelegram(command_id=cid(), actor_id=aid), OPERATOR)
    assert not service.snapshot().actors[0].telegram_linked
    assert "desvinculado" in texts(service, MARTA)[-1]


def test_duplicate_update_is_ignored(service: Service, bot: Bot) -> None:
    update = message(CIUDADANO, "Pelea en la barra de la zona de restauración")
    bot.handle(update)
    bot.handle(update)
    assert len(service.snapshot().incidents) == 1


# ---------------------------------------------------------------- ofertas con botones


def test_offer_sends_card_and_buttons_drive_the_assignment(service: Service, bot: Bot) -> None:
    aid = new_actor(service, "Marta")
    link(service, bot, aid, MARTA)
    iid = new_incident(service, "Chico mareado en la pista")
    asg_id = offer(service, iid, aid)

    a = asg(service, asg_id)
    assert a.channel == "telegram" and a.expires_at is not None
    assert a.expires_at - a.offered_at == 90
    card = pending(service, MARTA)[-1]
    assert card["topic"] == f"assignment:{asg_id}"
    assert "Nueva tarea" in card["message"].text and "Aviso #" in card["message"].text
    assert button_data(card["message"]) == [f"a:{asg_id}:accept", f"a:{asg_id}:decline"]

    answer = bot.handle(button(MARTA, f"a:{asg_id}:accept"))
    assert answer and answer.text.startswith("Aceptada")
    assert asg(service, asg_id).status == "accepted"
    # La tarjeta aún no había salido: se envía directamente con el estado nuevo.
    cards = [d for d in pending(service, MARTA) if d["topic"] == f"assignment:{asg_id}"]
    assert len(cards) == 1 and "Tarea aceptada" in cards[0]["message"].text

    bot.handle(button(MARTA, f"a:{asg_id}:eta:5"))
    a = asg(service, asg_id)
    assert a.status == "en_route" and a.eta_minutes == 5
    bot.handle(button(MARTA, f"a:{asg_id}:arrive"))
    bot.handle(button(MARTA, f"a:{asg_id}:complete"))
    assert asg(service, asg_id).status == "completed"
    done = [e for e in service.snapshot().events if e.kind == "assignment.complete"]
    assert done[0].operator == "Marta (Telegram)" and done[0].summary == "Marta: termina"


def test_buttons_of_someone_else_or_stale_are_refused(service: Service, bot: Bot) -> None:
    marta, luis = new_actor(service, "Marta"), new_actor(service, "Luis")
    link(service, bot, marta, MARTA)
    link(service, bot, luis, LUIS)
    asg_id = offer(service, new_incident(service), marta)

    answer = bot.handle(button(LUIS, f"a:{asg_id}:accept"))
    assert answer and "no está a tu nombre" in answer.text
    assert asg(service, asg_id).status == "offered"

    a = asg(service, asg_id)
    cancel = c.UpdateAssignment(
        command_id=cid(), assignment_id=asg_id, expected_version=a.version, action=A.cancel
    )
    service.execute(cancel, OPERATOR)
    answer = bot.handle(button(MARTA, f"a:{asg_id}:accept"))
    assert answer and "ya cambió" in answer.text
    assert asg(service, asg_id).status == "cancelled"


def test_staff_cannot_cancel_or_touch_other_assignments(service: Service, bot: Bot) -> None:
    marta, luis = new_actor(service, "Marta"), new_actor(service, "Luis")
    asg_id = offer(service, new_incident(service), marta)
    version = asg(service, asg_id).version
    attempts = [(staff_operator(marta, "Marta", 1), A.cancel)]
    attempts.append((staff_operator(luis, "Luis", 2), A.accept))
    for op, action in attempts:
        cmd = c.UpdateAssignment(
            command_id=cid(), assignment_id=asg_id, expected_version=version, action=action
        )
        with pytest.raises(DomainError) as e:
            service.execute(cmd, op)
        assert e.value.code == "forbidden"
    # Ni aprobar acciones graves, ni ofrecer tareas.
    with pytest.raises(DomainError):
        service.execute(
            c.Offer(command_id=cid(), incident_id=1, actor_id=luis, role=Role.sanitario),
            staff_operator(marta, "Marta", 1),
        )


def test_reminder_then_expiry_offers_next_linked_person(
    service: Service, bot: Bot, clock: Clock
) -> None:
    marta = new_actor(service, "Marta", zone="pista")
    luis = new_actor(service, "Luis", zone="pista")
    otro = new_actor(service, "Otro", zone="vip")
    sin_tg = new_actor(service, "Sin Telegram", zone="pista")
    for aid, chat in ((marta, MARTA), (luis, LUIS), (otro, 333)):
        link(service, bot, aid, chat)
    iid = new_incident(service, "Mareo", zone_id="pista", needs={Role.sanitario: 1})
    first = offer(service, iid, marta)

    clock.advance(46)
    service.maintain()
    assert asg(service, first).reminded_at is not None
    assert "Recordatorio" in texts(service, MARTA)[-1]
    assert events(service, "assignment.reminded")

    clock.advance(45)
    service.maintain()
    assert asg(service, first).status == "expired"
    assert "caducada" in texts(service, MARTA)[-1]
    nxt = [a for a in service.snapshot().assignments if a.status == "offered"]
    # Misma zona primero; nunca alguien sin Telegram.
    assert [a.actor_id for a in nxt] == [luis] and nxt[0].auto
    assert sin_tg not in [a.actor_id for a in service.snapshot().assignments]
    assert any("Oferta automática a Luis" in e for e in events(service, "assignment.offered"))


def test_decline_passes_to_next_and_then_asks_for_a_call(service: Service, bot: Bot) -> None:
    marta, luis = new_actor(service, "Marta"), new_actor(service, "Luis")
    service.execute(
        c.UpdateActor(command_id=cid(), actor_id=luis, expected_version=1, phone="600111222"),
        OPERATOR,
    )
    link(service, bot, marta, MARTA)
    link(service, bot, luis, LUIS)
    iid = new_incident(service, needs={Role.sanitario: 1})
    first = offer(service, iid, marta)
    bot.handle(button(MARTA, f"a:{first}:decline"))
    second = next(a for a in service.snapshot().assignments if a.status == "offered")
    assert second.actor_id == luis
    bot.handle(button(LUIS, f"a:{second.id}:decline"))
    assert not [a for a in service.snapshot().assignments if a.status == "offered"]
    manual = events(service, "escalation.manual")
    # Luis dijo «no puedo»: no tiene sentido llamarle, así que no se da su teléfono.
    assert manual and "llamar a mano" in manual[0] and "600111222" not in manual[0]


def test_no_answer_escalation_gives_the_phone(service: Service, bot: Bot, clock: Clock) -> None:
    luis = new_actor(service, "Luis")
    service.execute(
        c.UpdateActor(command_id=cid(), actor_id=luis, expected_version=1, phone="600111222"),
        OPERATOR,
    )
    link(service, bot, luis, LUIS)
    offer(service, new_incident(service, needs={Role.sanitario: 1}), luis)
    clock.advance(91)
    service.maintain()
    manual = events(service, "escalation.manual")
    assert manual and "Luis no contestó: tel. 600111222" in manual[0]


def test_no_auto_offer_when_need_is_already_covered(service: Service, bot: Bot) -> None:
    marta, luis = new_actor(service, "Marta"), new_actor(service, "Luis")
    link(service, bot, marta, MARTA)
    link(service, bot, luis, LUIS)
    iid = new_incident(service, needs={Role.sanitario: 1})
    first = offer(service, iid, marta)
    service.execute(
        c.UpdateIncident(command_id=cid(), incident_id=iid, expected_version=1, needs={}),
        OPERATOR,
    )
    bot.handle(button(MARTA, f"a:{first}:decline"))
    assert not [a for a in service.snapshot().assignments if a.status == "offered"]


def test_manual_offer_to_person_without_telegram_keeps_long_ttl(service: Service) -> None:
    aid = new_actor(service, "Sin Telegram")
    asg_id = offer(service, new_incident(service), aid)
    a = asg(service, asg_id)
    assert a.channel is None and a.expires_at is not None and a.expires_at - a.offered_at == 180
    assert pending(service) == []


def test_staff_text_becomes_note_or_new_incident(service: Service, bot: Bot) -> None:
    marta = new_actor(service, "Marta", zone="vip")
    link(service, bot, marta, MARTA)
    bot.handle(message(MARTA, "Hay una persona caída"))
    created = service.snapshot().incidents[0]
    assert created.source == "telegram" and created.reporter == "Marta"
    assert created.zone_id == "vip"  # sin zona en el texto: la de la persona

    asg_id = offer(service, created.id, marta)
    bot.handle(button(MARTA, f"a:{asg_id}:accept"))
    bot.handle(message(MARTA, "Está consciente y respira"))
    notes = [e for e in service.snapshot().events if e.kind == "incident.note"]
    assert notes and notes[0].summary == "Está consciente y respira"
    assert notes[0].operator == "Marta (Telegram)"


def test_staff_availability_commands(service: Service, bot: Bot) -> None:
    marta = new_actor(service, "Marta")
    link(service, bot, marta, MARTA)
    bot.handle(message(MARTA, "/nodisponible"))
    assert not service.snapshot().actors[0].available
    bot.handle(message(MARTA, "/disponible"))
    assert service.snapshot().actors[0].available
    bot.handle(message(MARTA, "/tarea"))
    assert "ninguna tarea" in texts(service, MARTA)[-1]


# ---------------------------------------------------------------- ciudadanos


def test_citizen_report_ack_and_zone_question(service: Service, bot: Bot) -> None:
    bot.handle(message(CIUDADANO, "/start"))
    assert "canal de avisos" in texts(service, CIUDADANO)[0]
    bot.handle(message(CIUDADANO, "Un chico se ha caído y sangra mucho"))
    incident = service.snapshot().incidents[0]
    assert incident.source == "telegram" and incident.reporter_on_telegram
    assert incident.zone_id is None
    ack, question = pending(service, CIUDADANO)[-2:]
    assert f"#{incident.id}" in ack["message"].text
    assert question["topic"] == f"ask-zone:{incident.id}"
    assert f"z:{incident.id}:banos" in button_data(question["message"])

    answer = bot.handle(button(CIUDADANO, f"z:{incident.id}:banos"))
    assert answer and "Zona anotada" in answer.text
    assert inc(service, incident.id).zone_id == "banos"
    # La pregunta (aún sin enviar) se sustituye por la confirmación, sin botones.
    edited = [d for d in pending(service, CIUDADANO) if d["topic"] == f"ask-zone:{incident.id}"]
    assert len(edited) == 1 and not edited[0]["message"].buttons
    # Ya no se puede cambiar desde el chat: la zona la gobierna la sala.
    answer = bot.handle(button(CIUDADANO, f"z:{incident.id}:vip"))
    assert answer and "ya estaba" in answer.text
    assert inc(service, incident.id).zone_id == "banos"


def test_citizen_followup_new_and_rate_limit(service: Service, bot: Bot, clock: Clock) -> None:
    bot.handle(message(CIUDADANO, "Pelea en la puerta norte"))
    bot.handle(message(CIUDADANO, "Son tres personas"))
    assert len(service.snapshot().incidents) == 1
    assert "Añadido a tu aviso" in texts(service, CIUDADANO)[-1]

    clock.advance(11 * 60)  # pasado el plazo, es un aviso nuevo
    bot.handle(message(CIUDADANO, "Ahora hay humo en el parking"))
    bot.handle(message(CIUDADANO, "/nuevo"))
    bot.handle(message(CIUDADANO, "Y una persona perdida en la pista"))
    assert len(service.snapshot().incidents) == 3

    for i in range(5):
        bot.handle(message(CIUDADANO, "/nuevo"))
        bot.handle(message(CIUDADANO, f"Aviso de prueba {i} en la pista"))
    assert len(service.snapshot().incidents) == 5
    assert "muchos avisos" in texts(service, CIUDADANO)[-1]


def test_citizen_location_before_and_after_text(service: Service, bot: Bot) -> None:
    location = {"location": {"latitude": 40.4168, "longitude": -3.7038}}
    bot.handle(message(CIUDADANO, **location))
    assert "Ubicación guardada" in texts(service, CIUDADANO)[-1]
    bot.handle(message(CIUDADANO, "Mi amiga se ha mareado"))
    incident = service.snapshot().incidents[0]
    assert (incident.latitude, incident.longitude) == (40.4168, -3.7038)

    bot.handle(message(CIUDADANO, **{"location": {"latitude": 40.5, "longitude": -3.6}}))
    assert inc(service, incident.id).latitude == 40.5


def test_citizen_cannot_touch_other_incidents_or_triage(service: Service, bot: Bot) -> None:
    other = new_incident(service, "Aviso de la sala")
    bot.handle(button(CIUDADANO, f"z:{other}:vip"))
    assert inc(service, other).zone_id is None
    citizen = citizen_operator(CIUDADANO, "Ana")
    with pytest.raises(DomainError):
        service.execute(c.AddNote(command_id=cid(), incident_id=other, text="hola"), citizen)
    with pytest.raises(DomainError):
        service.execute(c.CreateIncident(command_id=cid(), text="x", severity=4), citizen)
    bot.handle(message(CIUDADANO, "Algo en la zona vip"))
    mine = service.snapshot().incidents[0]
    with pytest.raises(DomainError):
        service.execute(
            c.UpdateIncident(
                command_id=cid(), incident_id=mine.id, expected_version=mine.version, severity=4
            ),
            citizen,
        )


def test_citizen_hears_when_help_is_assigned_and_when_closed(service: Service, bot: Bot) -> None:
    marta, luis = new_actor(service, "Marta"), new_actor(service, "Luis")
    bot.handle(message(CIUDADANO, "Persona inconsciente en la zona vip"))
    iid = service.snapshot().incidents[0].id
    for aid in (marta, luis):
        asg_id = offer(service, iid, aid)
        version = asg(service, asg_id).version
        service.execute(
            c.UpdateAssignment(
                command_id=cid(), assignment_id=asg_id, expected_version=version, action=A.accept
            ),
            OPERATOR,
        )
    assert sum("personal asignado" in t for t in texts(service, CIUDADANO)) == 1
    service.execute(
        c.CloseIncident(
            command_id=cid(),
            incident_id=iid,
            expected_version=inc(service, iid).version,
            reason="resolved",
        ),
        OPERATOR,
    )
    assert "ha cerrado tu aviso" in texts(service, CIUDADANO)[-1]


def test_groups_and_unknown_content_are_handled(service: Service, bot: Bot) -> None:
    group = message(-100, "hola")
    group["message"]["chat"]["type"] = "group"
    bot.handle(group)
    assert pending(service) == []
    bot.handle(message(CIUDADANO, sticker={"file_id": "x"}))
    assert "solo entiendo texto" in texts(service, CIUDADANO)[-1]
    assert bot.handle({"update_id": "x"}) is None
    assert bot.handle_safe({"update_id": next(_updates), "message": "roto"}) is None


# ---------------------------------------------------------------- outbox y entrega


def test_worker_sends_then_edits_card_in_place(service: Service, bot: Bot) -> None:
    channel = FakeChannel()
    aid = new_actor(service, "Marta")
    link(service, bot, aid, MARTA)
    asg_id = offer(service, new_incident(service), aid)
    deliver(service, channel)
    welcome, card = channel.to(MARTA)
    assert "Nueva tarea" in card.message.text
    assert asg(service, asg_id).delivery == "sent"

    bot.handle(button(MARTA, f"a:{asg_id}:accept"))
    bot.handle(button(MARTA, f"a:{asg_id}:eta:10"))
    deliver(service, channel)
    assert len(channel.to(MARTA)) == 2  # se editó, no se envió otra tarjeta
    assert len(card.edits) == 1  # las dos ediciones se fusionaron en una
    assert "En camino" in card.current.text and "10 min" in card.current.text


def test_reminder_copy_is_also_edited(service: Service, bot: Bot, clock: Clock) -> None:
    channel = FakeChannel()
    aid = new_actor(service, "Marta")
    link(service, bot, aid, MARTA)
    asg_id = offer(service, new_incident(service), aid)
    deliver(service, channel)
    clock.advance(50)
    service.maintain()
    deliver(service, channel)
    clock.advance(50)
    service.maintain()
    deliver(service, channel)
    cards = [s for s in channel.to(MARTA) if f"a:{asg_id}:accept" in button_data(s.message)]
    assert len(cards) == 2
    assert all("caducada" in s.current.text and not s.current.buttons for s in cards)


def test_transient_failure_retries_and_permanent_failure_is_reported(
    service: Service, bot: Bot, clock: Clock
) -> None:
    channel = FakeChannel()
    aid = new_actor(service, "Marta")
    link(service, bot, aid, MARTA)
    deliver(service, channel)
    asg_id = offer(service, new_incident(service), aid)

    channel.fail_next.append(DeliveryError("timeout"))
    deliver(service, channel)
    assert asg(service, asg_id).delivery == "pending"
    deliver(service, channel)  # aún en espera: no se reintenta antes de tiempo
    assert len(channel.to(MARTA)) == 1
    clock.advance(3)
    deliver(service, channel)
    assert asg(service, asg_id).delivery == "sent"

    bot.handle(button(MARTA, f"a:{asg_id}:accept"))
    channel.fail_next.append(DeliveryError("Forbidden: bot was blocked", permanent=True))
    deliver(service, channel)
    assert asg(service, asg_id).delivery == "failed"
    assert any("No se pudo avisar a Marta" in e for e in events(service, "delivery.failed"))


def test_edit_of_vanished_message_sends_a_new_card(service: Service, bot: Bot) -> None:
    channel = FakeChannel()
    aid = new_actor(service, "Marta")
    link(service, bot, aid, MARTA)
    asg_id = offer(service, new_incident(service), aid)
    deliver(service, channel)
    channel.sent.clear()  # el usuario borró el chat
    bot.handle(button(MARTA, f"a:{asg_id}:accept"))
    deliver(service, channel)
    assert len(channel.to(MARTA)) == 1 and "aceptada" in channel.to(MARTA)[0].message.text
    bot.handle(button(MARTA, f"a:{asg_id}:arrive"))
    deliver(service, channel)
    assert len(channel.to(MARTA)) == 1  # la copia nueva sí se edita


def test_messages_to_one_chat_keep_their_order(service: Service, clock: Clock) -> None:
    channel = FakeChannel()
    with service.unit() as u:
        for i in range(3):
            u.send(CIUDADANO, Message(f"m{i}"))
    channel.fail_next.append(DeliveryError("caído"))
    deliver(service, channel)
    assert channel.sent == []  # el primero espera reintento y bloquea a los siguientes
    clock.advance(5)
    deliver(service, channel)
    assert [s.message.text for s in channel.to(CIUDADANO)] == ["m0", "m1", "m2"]


# ---------------------------------------------------------------- QR de sector y ubicación en vivo


def test_qr_makes_a_report_with_one_tap(service: Service) -> None:
    bot = Bot(service)
    bot.handle(message(700, "/start z-banos"))
    card = pending(service, 700)[-1]["message"]
    assert "Baños" in card.text
    tap = next(b.data for row in card.buttons for b in row if "inconsciente" in b.data)
    assert len(tap.encode()) <= 64
    answer = bot.handle(button(700, tap))
    inc = service.snapshot().incidents[0]
    assert inc.zone_id == "banos" and inc.life_threat and answer and f"#{inc.id}" in answer.text
    # Un segundo toque nervioso no duplica el aviso.
    bot.handle(button(700, tap))
    assert len(service.snapshot().incidents) == 1


def test_qr_zone_applies_to_free_text_unless_it_names_another(service: Service) -> None:
    bot = Bot(service)
    bot.handle(message(701, "/start z-banos"))
    bot.handle(message(701, "Hay una pelea"))
    bot.handle(message(701, "/start z-banos"))
    bot.handle(message(701, "Fuego en la zona VIP"))
    zones = [i.zone_id for i in sorted(service.snapshot().incidents, key=lambda i: i.id)]
    assert zones == ["banos", "vip"]


def test_qr_of_another_venue_is_harmless(service: Service) -> None:
    bot = Bot(service)
    bot.handle(message(702, "/start z-luna"))
    answer = bot.handle(button(702, "q:luna:fuego"))
    assert answer and service.snapshot().incidents == []


def test_big_venue_asks_for_the_sector_by_text(service: Service) -> None:
    from conftest import DIRECTOR

    from resqval.venue_build import sample_stadium

    service.set_venue(sample_stadium(), DIRECTOR)
    bot = Bot(service)
    bot.handle(message(703, "Una chica se ha desmayado"))
    ask = pending(service, 703)[-1]["message"]
    assert ask.buttons == [] and "sector" in ask.text.lower()
    bot.handle(message(703, "estoy en el sector 212"))
    assert service.snapshot().incidents[0].zone_id == "sector_212"


def _georeferenced(service: Service) -> None:
    from conftest import DIRECTOR

    data = service.festival.model_dump()
    data["georef"] = {"lat": 40.4, "lon": -3.7}
    service.set_venue(type(service.festival).model_validate(data), DIRECTOR)


def _live(chat_id: int, t: float, x: float, y: float, service: Service, *, edit: bool) -> dict:
    lat, lon = service.plan.georef.to_latlon(x, y)
    m = {
        "message_id": 5,
        "chat": {"id": chat_id, "type": "private"},
        "from": {"id": chat_id, "first_name": "Marta"},
        "date": t,
        "location": {"latitude": lat, "longitude": lon, "live_period": 3600},
    }
    if edit:
        return {"update_id": next(_updates), "edited_message": {**m, "edit_date": t}}
    return {"update_id": next(_updates), "message": m}


def test_live_location_places_staff_without_touching_the_database(
    service: Service, clock: Clock
) -> None:
    _georeferenced(service)
    bot = Bot(service)
    actor_id = service.execute(
        c.CreateActor(command_id=cid(), name="Marta", roles=[Role.sanitario]), OPERATOR
    ).actor_id
    service.execute(c.InviteActor(command_id=cid(), actor_id=actor_id), OPERATOR)
    code = service.snapshot().actors[0].invite_code
    bot.handle(message(800, f"/start {code}"))
    bot.handle(_live(800, clock(), 150, 100, service, edit=False))
    assert "plano" in pending(service, 800)[-1]["message"].text

    revision = service.revision
    clock.advance(20)
    bot.handle(_live(800, clock(), 160, 110, service, edit=True))
    assert service.revision == revision
    spot = service.live().staff[0]
    assert (spot.source, spot.zone_id) == ("live", "pista")
    assert (spot.x, spot.y) == pytest.approx((160, 110), abs=0.2)
    # La ubicación en directo de un ciudadano no se sigue.
    bot.handle(_live(801, clock(), 160, 110, service, edit=True))
    assert len(service.live().staff) == 1 and service.live().people == 0


def test_staff_checks_in_with_the_sector_qr(service: Service) -> None:
    bot = Bot(service)
    actor_id = service.execute(
        c.CreateActor(command_id=cid(), name="Marta", roles=[Role.sanitario]), OPERATOR
    ).actor_id
    service.execute(c.InviteActor(command_id=cid(), actor_id=actor_id), OPERATOR)
    bot.handle(message(802, f"/start {service.snapshot().actors[0].invite_code}"))
    bot.handle(message(802, "/start z-vip"))
    assert service.snapshot().actors[0].zone_id == "vip"
