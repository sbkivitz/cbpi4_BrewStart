"""HEAT NOW as an action (BrewStart 1.3.0.post18): POST /step2/action/{id} {"action": "HeatNow"}.

Brew Day's HEAT NOW, held while BrewStart waits, and the button on BrewStart's own notice run the same HeatNow. Through
CraftBeerPi's action endpoint, on the real step, these check that:
- it is declared, so the endpoint runs it rather than refusing an undeclared action;
- waiting for its time, the water heats now: the HLT's AUTO on at once, no ready time to be late for, the moment kept
  and the server's leave to carry it on after a restart gone, and one line for LOG, "Heating the HLT to 152.0 °F now.",
  an info, not a pop-up's success or warning;
- waiting for HEAT NOW, hours after its time, the same, and its prompt taken down;
- heating already, nothing changes.
"""

import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("cbpi")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cbpi4_BrewStart.brew_start as bs  # noqa: E402
from cbpi.api.dataclasses import NotificationType, Step  # noqa: E402
from cbpi.api.step import CBPiStep  # noqa: E402
from cbpi.controller.step_controller import StepController  # noqa: E402
from cbpi.http_endpoints.http_step import StepHttpEndpoints  # noqa: E402
from test_change_settings import said, waiting  # noqa: E402
from test_heats_its_kettle import READY, heating  # noqa: E402

HEATS = "Heating the HLT to 152.0 \u00b0F now."


class Request:
    """A POST to /step2/action/{id}."""

    def __init__(self, step_id, name):
        self.match_info = {"id": step_id}
        self._body = {"action": name, "parameter": {}}

    async def json(self):
        return self._body


def heat_now(server, step):
    """POST /step2/action/{BrewStart's id} {"action": "HeatNow"} through CraftBeerPi's endpoint: its status."""
    controller = StepController.__new__(StepController)
    controller.profile = [Step(step.id, "BrewStart", type="BrewStart", instance=step)]
    controller.cbpi = server
    ep = StepHttpEndpoints.__new__(StepHttpEndpoints)
    ep.cbpi, ep.controller = server, controller
    response = asyncio.run(ep.http_call_action(Request(step.id, "HeatNow")))
    return response.status, json.loads(response.body) if response.body else None


def test_waiting_for_its_time_heat_now_heats_at_once_and_says_so_in_log_only(monkeypatch):
    server, step, _ = waiting(monkeypatch)
    step.props.update({CBPiStep.RESUME_UNTIL_PROP: 1e12, CBPiStep.RESUME_BY_PROP: "BrewStart"})
    assert step.target_start is not None and server.kettle.calls == []
    assert heat_now(server, step)[0] == 200
    assert step.heating is True and server.kettle.auto("hlt") == (True, 152)
    assert [(n.message, n.type) for n in server.notes] == [(HEATS, NotificationType.INFO)]
    assert step.ready_at is None and step.asked_for is None and step.summary == "Heating to 152.0 \u00b0F"
    assert bs.BrewStart.PLANNED_PROP not in step.props and CBPiStep.RESUME_UNTIL_PROP not in step.props


def test_waiting_for_heat_now_it_heats_and_its_prompt_goes(monkeypatch):
    server, step, _ = waiting(monkeypatch)
    asyncio.run(step._too_late(READY + timedelta(hours=3)))
    assert step.waits_for_heat_now and server.step.kept.get((step.id, "heat_now")) is not None
    server.notes.clear()
    assert heat_now(server, step)[0] == 200
    assert step.heating is True and server.kettle.auto("hlt") == (True, 152) and said(server) == [HEATS]
    assert (step.id, "heat_now") not in server.step.kept and not step.waits_for_heat_now


def test_heating_already_nothing_changes(monkeypatch):
    server, step, _ = heating(monkeypatch)
    calls, notes = list(server.kettle.calls), list(server.notes)
    assert heat_now(server, step)[0] == 200
    assert server.kettle.calls == calls and server.notes == notes
