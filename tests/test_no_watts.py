"""Ready by without the element's power (1.3.0.post16).

Ready by works out from Heater_Watts when to start heating, so without it BrewStart can't plan. Brew Day says so in its
own words, with ALL SETTINGS, so BrewStart gives it the code no_watts rather than only its translated words, and never
offers Next Step for it, which would move on to the mash tun with the water cold:

- saved without it: the warning says where to give it, with the code (kind) no_watts;
- started without it: an error with the code, in whole sentences, its only button HEAT NOW, the step waiting with
  _brewstart_problem "no_watts"; HEAT NOW heats the water now;
- a save that gives the power while it waits plans the heating at once and the problem goes; a save that doesn't is
  kept, and it waits on;
- no time needs no power: it heats as soon as the step starts;
- another setting it can't start from never offers Next Step either: HEAT NOW where it can heat, nothing where it
  can't;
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
ASK = ("Ready by needs the HLT element's power to plan the heating. Give it with ALL SETTINGS, or hold HEAT NOW to heat "
       "the water now.")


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
    assert kind == "no_watts" and note.message == ASK
    assert note.labels() == ["Heat now"], "Next Step would move on with the water cold"
    assert step.props.get("_brewstart_problem") == "no_watts"
    assert step.target_start is None and step.summary == ASK and server.kettle.calls == []
    server.notes.clear()
    asyncio.run(note.action[0].method())
    assert server.kettle.auto("hlt") == (True, 152) and step.heating is True
    assert "_brewstart_problem" not in step.props and not step.no_watts and step.ready_at is None


def test_the_power_saved_plans_the_heating_and_the_problem_goes(monkeypatch):
    server, step = started(monkeypatch)
    assert step.waits_for_its_time() is False, "it waits for the power, not for its time"
    server.notes.clear()
    change(step, Heater_Watts=5346)
    assert step.target_start is not None and step.plan is not None
    assert step.waits_for_its_time() is True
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


def test_no_time_needs_no_power(monkeypatch):
    server, step = started(monkeypatch, props=dict(NO_WATTS, Mode="", StartDate="", StartTime=""))
    assert server.notes == [] and step.heating is True and server.kettle.auto("hlt") == (True, 152)
    assert "_brewstart_problem" not in step.props and not step.no_watts


@pytest.mark.parametrize("props, code, words, labels", [
    (dict(READY_BY, Volume=""), "no_plan", "Ready by needs the Water volume (more than 0).", ["Heat now"]),
    (dict(READY_BY, StartTime="25:99"), "bad_time", "Invalid start time '25:99' (expected HH:MM).", ["Heat now"]),
    (dict(READY_BY, Heat_Kettle=""), "cannot_heat", "BrewStart needs the Kettle it heats, one that has a sensor.", []),
], ids=["no-volume", "bad-time", "no-kettle"])
def test_another_problem_never_offers_next_step(monkeypatch, props, code, words, labels):
    server, step = started(monkeypatch, props=props)
    errors = [(n, k) for n, k in zip(server.notes, server.kinds) if n.type == NotificationType.ERROR]
    assert len(errors) == 1 and errors[0][1] == code and errors[0][0].message == words
    assert errors[0][0].labels() == labels, "never Next Step, which would move on with the water cold"
    assert step.props.get("_brewstart_problem") == code and step.summary == words and server.kettle.calls == []
    assert not words.startswith("Error") and "Continue to the next step" not in words


def test_a_save_that_mends_it_starts_it(monkeypatch):
    server, step = started(monkeypatch, props=dict(READY_BY, Heat_Kettle=""))
    change(step, Heat_Kettle="hlt", StartTime="")
    assert step.heating is True and server.kettle.auto("hlt") == (True, 152)
    assert "_brewstart_problem" not in step.props


def test_heat_now_is_kept_for_every_page_and_taken_down_once_the_power_plans_it(monkeypatch):
    """HEAT NOW is a prompt kept for pages opened later, and goes from every page once it no longer stands: here, the
    power saved and the heating planned."""
    server, step = started(monkeypatch)
    note = [n for n in server.notes if n.labels() == ["Heat now"]][0]
    assert note.keep is True and server.step.kept.get((step.id, "heat_now")) is not None
    change(step, Heater_Watts=5346)
    assert (step.id, "heat_now") not in server.step.kept and (step.id, "heat_now") in server.step.withdrawn
