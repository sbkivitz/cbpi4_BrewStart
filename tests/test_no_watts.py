"""Ready by without the element's power (1.3.0.post16).

Ready by works out from Heater_Watts when to start heating, so without it BrewStart can't plan. Brew Day says so in its
own words, with ALL SETTINGS, so BrewStart gives it the code no_watts rather than only its translated words, and never
offers Next Step for it, which would move on to the mash tun with the water cold:

- saved without it: the warning says where to give it, with the code (kind) no_watts;
- started without it: an error with the code and no button, the step waiting with _brewstart_problem "no_watts";
- a save that gives the power while it waits plans the heating at once and the problem goes; a save that doesn't is
  kept, and it waits on;
- any other setting that can't start (no time) still offers Next Step, as before;
- err_ready_watts says where to give the power, in English and German.
"""

import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("cbpi")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cbpi.api.dataclasses import NotificationType  # noqa: E402
from cbpi4_BrewStart.strings import MESSAGES  # noqa: E402
from test_change_settings import change, with_parts  # noqa: E402
from test_heats_its_kettle import NIGHT, READY_BY, Server, Wall, make  # noqa: E402

NO_WATTS = dict(READY_BY, Heater_Watts="")
WORDS = "Ready by needs the element's power in watts, more than 0. Give it in this step's Element power."


class Coded(Server):
    """The server, keeping each notification's kind as well."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.kinds = []

    def notify(self, title, message, type=None, action=None, keep=False, kind=None, **kwargs):
        self.kinds.append(kind)
        return super().notify(title, message, type, action, keep, **kwargs)


def started(monkeypatch, props=NO_WATTS):
    Wall(NIGHT).install(monkeypatch)
    server, step = make(props=props, server=Coded())
    with_parts(server, step)
    asyncio.run(step.on_start())
    step.running = True
    return server, step


def test_err_ready_watts_says_where_to_give_it():
    assert MESSAGES["en"]["err_ready_watts"] == WORDS
    assert MESSAGES["de"]["err_ready_watts"] == ("Ready by braucht die Heizleistung in Watt, größer als 0. Gib sie in "
                                                 "der Heizleistung dieses Steps an.")


def test_saved_without_the_power_warns_with_its_code(monkeypatch):
    Wall(NIGHT).install(monkeypatch)
    server, step = make(props=NO_WATTS, server=Coded())
    asyncio.run(step.on_props_saved())
    warned = [(n, k) for n, k in zip(server.notes, server.kinds) if n.type == NotificationType.WARNING]
    assert len(warned) == 1
    note, kind = warned[0]
    assert kind == "no_watts" and WORDS in note.message and not note.action


def test_started_without_the_power_waits_for_it_with_no_next_step(monkeypatch):
    server, step = started(monkeypatch)
    errors = [(n, k) for n, k in zip(server.notes, server.kinds) if n.type == NotificationType.ERROR]
    assert len(errors) == 1
    note, kind = errors[0]
    assert kind == "no_watts" and WORDS in note.message
    assert not note.action, "Next Step would move on with the water cold"
    assert step.props.get("_brewstart_problem") == "no_watts"
    assert step.target_start is None and WORDS in step.summary


def test_the_power_saved_plans_the_heating_and_the_problem_goes(monkeypatch):
    server, step = started(monkeypatch)
    server.notes.clear()
    change(step, Heater_Watts=5346)
    assert step.target_start is not None and step.plan is not None
    assert "_brewstart_problem" not in step.props and not step.no_watts
    assert any(n.type == NotificationType.INFO and "07:00" in n.message for n in server.notes), server.notes


def test_another_setting_saved_without_the_power_waits_on(monkeypatch):
    server, step = started(monkeypatch)
    change(step, Volume=16)
    assert step.props.get("_brewstart_problem") == "no_watts" and step.target_start is None
    assert step.props["Volume"] == 16


def test_reset_forgets_the_problem(monkeypatch):
    server, step = started(monkeypatch)
    asyncio.run(step.reset())
    assert "_brewstart_problem" not in step.props


def test_another_problem_still_offers_next_step(monkeypatch):
    server, step = started(monkeypatch, props=dict(READY_BY, StartTime=""))
    errors = [n for n in server.notes if n.type == NotificationType.ERROR]
    assert len(errors) == 1 and errors[0].action, "a time missing still has its way on"
    assert "_brewstart_problem" not in step.props
