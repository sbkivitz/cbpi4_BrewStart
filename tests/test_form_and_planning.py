"""BrewStart's form, and when it starts.

The form is in one language only and uses the OS or browser's native date and
time pickers. Mode offers Today, Tomorrow and Date, not Daily, and the date is
asked for only for a Date. Strike_Kettle and Strike_Volume are not asked for -
all the strike and sparge water is heated together in the HLT - nor are
Efficiency_Pct and Margin_Minutes; the Campden reminder comes when the step is
saved.

Two things that follow, tested here too:

- Today and Tomorrow mean nothing on their own. After a power cut the server
  asks "Resume brew?", and a step that worked Tomorrow out again at 05:30 on
  brew day would wait until the day after. So the moment worked out is kept
  with the step, and a resumed step waits for that.
- Today with a time already passed - chosen in the evening for the next
  morning - must not start heating at once.

Negative controls: 1.2.0.post3 (e420fb9), and the kept moment taken away.
"""

import asyncio
import json
import re
import types

import pytest

pytest.importorskip("cbpi")

from cbpi.api import Property  # noqa: E402

import cbpi4_BrewStart.brew_start as bs  # noqa: E402
from cbpi4_BrewStart.step_status_actor import status_actor_properties  # noqa: E402
from test_step_clock import (HERMS, NIGHT, REAL_DATETIME, Cbpi, frozen,  # noqa: E402
                             hlt_and_tun, load_control, step_with)

POST3 = "e420fb9"
PLANNED = bs.BrewStart.PLANNED_PROP
GERMAN = re.compile(r"[äöüßÄÖÜ]|\b(und|oder|der|die|das|nur|bei|wenn|Sprache|Wasser|"
                    r"Kessel|Minuten|Heizstab|Einmaisch\w*)\b", re.IGNORECASE)


def labels(props):
    return [p.label for p in props]


def by_label(props):
    return {p.label: p for p in props}


# ----------------------------------------------------------- the form

def test_the_form_asks_only_for_what_applies_when_the_hlt_heats_all_the_water():
    assert labels(bs.step_properties("en")) == [
        "Timing", "Mode", "StartDate", "StartTime", "Heat_Kettle", "Ready_Temp",
        "Volume", "Volume_Unit", "Grain_Temp", "Heater_Watts", "Campden_Reminder", "NotifyBefore"]


def test_mode_offers_today_tomorrow_and_date_not_daily():
    assert by_label(bs.step_properties("en"))["Mode"].options == ["Today", "Tomorrow", "Date"]


def test_an_english_form_has_no_other_language():
    for p in bs.step_properties("en") + status_actor_properties("en"):
        assert p.description or p.label == "StartDate", p.label
        for text in (p.description, p.display_label):
            assert not GERMAN.search(text), (p.label, text)


def test_a_german_form_is_german_throughout():
    english = by_label(bs.step_properties("en"))
    for p in bs.step_properties("de"):
        assert p.description != english[p.label].description or not p.description, p.label
        assert p.display_label != english[p.label].display_label, p.label
    assert labels(bs.step_properties("de")) == labels(bs.step_properties("en"))


def test_fields_are_shown_only_where_they_apply():
    """Start at and Ready by both heat the water, so every heating field is always asked for; the date only for a
    Date; and there is no "Go on by itself": only Next moves BrewStart on."""
    form = by_label(bs.step_properties("en"))
    assert form["StartDate"].show_if == {"Mode": ["Date", "DateTime"]}
    assert form["Timing"].options == ["Start at", "Ready by"]
    assert "AutoNext" not in form
    for label in [k for k in form if k != "StartDate"]:
        assert getattr(form[label], "show_if", None) is None, label


def test_the_server_describes_pickers_and_rules_to_the_interface():
    """Through the server's own parser, as /step2/ hands it to the browser."""
    from cbpi.controller.plugin_controller import PluginController

    parser = PluginController.__new__(PluginController)
    form = type("Form", (), {"cbpi_parameters": bs.step_properties("en")})
    described = {d["label"]: d for d in parser._parse_step_props(form, "BrewStart")["properties"]}
    assert described["StartDate"]["type"] == "date"
    assert described["StartTime"]["type"] == "time"
    assert described["StartDate"]["show_if"] == {"Mode": ["Date", "DateTime"]}
    assert "show_if" not in described["Heat_Kettle"]
    assert "show_if" not in described["Mode"]
    assert "Format:" not in described["StartDate"]["description"]
    assert (described["StartTime"]["display_label"], described["Mode"]["display_label"]) == \
        ("Time", "Day")
    assert described["Mode"]["default_value"] == "Today"
    assert described["Heater_Watts"]["unit"] == "W"


def test_without_the_servers_pickers_the_fields_say_their_format(monkeypatch):
    """An upstream server has no Property.Date: a text field, format spelled out."""
    monkeypatch.setattr(bs, "DateProperty", Property.Text)
    monkeypatch.setattr(bs, "TimeProperty", Property.Text)
    monkeypatch.setattr(bs, "NATIVE_PICKERS", False)
    form = by_label(bs.step_properties("en"))
    assert type(form["StartDate"]) is Property.Text
    assert "YYYY-MM-DD" in form["StartDate"].description
    assert "HH:MM" in form["StartTime"].description


def test_the_status_actors_form():
    form = by_label(status_actor_properties("en"))
    assert labels(form.values()) == ["StepKind", "MatchMode", "MatchValue"]
    assert form["MatchMode"].show_if == form["MatchValue"].show_if == {"StepKind": "Custom"}
    assert getattr(form["StepKind"], "show_if", None) is None
    assert [p.display_label for p in form.values()] == ["Step kind", "Match by", "Match text"]


# ----------------------------------------------------------- after Apple's design principles
#
# https://developer.apple.com/design/human-interface-guidelines/design-principles:
# "choose exactly the words you need to label a control", "help people recover
# from mistakes", "provide clear feedback".

def test_every_field_is_named_in_words():
    for p in bs.step_properties("en") + status_actor_properties("en"):
        assert p.display_label, p.label
        assert "_" not in p.display_label and not re.search(r"[a-z][A-Z]", p.display_label), \
            (p.label, p.display_label)
    assert [p.display_label for p in bs.step_properties("en")] == [
        "Timing", "Day", "Date", "Time", "Kettle", "Temperature", "Water volume",
        "Volume unit", "Grain temperature", "Element power", "Campden reminder", "Heads-up"]


def test_numbers_carry_their_units():
    fahrenheit = by_label(bs.step_properties("en", "F"))
    assert (fahrenheit["Ready_Temp"].unit, fahrenheit["Heater_Watts"].unit,
            fahrenheit["NotifyBefore"].unit, fahrenheit["Grain_Temp"].unit) == ("°F", "W", "min", "°F")
    assert by_label(bs.step_properties("en"))["Ready_Temp"].unit == "°C"
    assert by_label(bs.step_properties("en"))["Grain_Temp"].unit == "°C"


def test_the_grain_temperature_says_when_to_give_it_and_starts_blank():
    english = by_label(bs.step_properties("en", "F"))["Grain_Temp"]
    assert english.description == ("The grain's temperature, if it spends the night somewhere other than "
                                   "with the boil kettle. Leave blank to use the boil kettle's probe.")
    assert getattr(english, "default_value", None) in (None, "")
    german = by_label(bs.step_properties("de", "C"))["Grain_Temp"]
    assert (german.display_label, german.unit) == ("Malztemperatur", "°C")
    assert "Sudkessel" in german.description and GERMAN.search(german.description)


def test_the_campden_dose_is_the_reminders_rounded_up_to_a_quarter_tablet():
    """What CraftBeerPi's strike water helper shows beside the HLT's water: the reminder's own figure."""
    def dose(**props):
        return step_with(dict({"Campden_Reminder": "Yes", "Volume_Unit": "gal"}, **props), Cbpi()).campden_dose()

    assert dose(Volume=15.0) == 0.75
    assert dose(Volume=15.1) == 1.0
    assert dose(Volume=20) == 1.0
    assert dose(Volume=56.7, Volume_Unit="L") == 0.75
    assert dose(Volume=15.0, Campden_Reminder="No") is None
    assert dose(Volume="") is None and dose(Volume=0) is None


def test_a_new_step_starts_on_ready_by_and_the_defaults_the_step_uses_for_a_blank():
    form = by_label(bs.step_properties("en"))
    assert {k: form[k].default_value for k in ("Timing", "Mode", "Campden_Reminder")} == \
        {"Timing": "Ready by", "Mode": "Today", "Campden_Reminder": "No"}


def test_a_step_saved_without_timing_is_ready_by():
    """A Timing left blank is Ready by: it heats the water and holds it, as Start at does from its time."""
    for timing, ready_by in (("", True), (None, True), ("Ready by", True), ("Start at", False)):
        step = step_with({"StartDate": "2026-10-24 06:00", "Timing": timing}, Cbpi())
        step._read_props()
        assert step.ready_by is ready_by, timing


def test_ready_by_heats_at_its_start_whatever_autonext_says(monkeypatch):
    """With AutoNext No it waited for a click at the heating start, so the water
    was never heated; the rig page carried a bold warning instead. From 1.3.0.post1 it
    heats the HLT itself then, whatever AutoNext says - its target Ready_Temp,
    its AUTO on - and stays: only the brewer's Next moves it on."""
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = hlt_and_tun()
    step = step_with(dict(HERMS, AutoNext="No"), cbpi)

    async def go():
        await step.on_start()
        return await step._tick(step.target_start, 1.0)

    assert asyncio.run(go()) is False
    assert cbpi.kettle.auto("hlt") == (True, 163)
    assert not [m for m, action in cbpi.notes if action], cbpi.notes


def test_control_post3_ready_by_with_autonext_no_never_heated(monkeypatch):
    old = load_control(POST3)
    monkeypatch.setattr(old, "datetime", frozen(NIGHT))
    cbpi = hlt_and_tun()
    step = step_with(dict(HERMS, AutoNext="No"), cbpi, module=old)

    async def go():
        await step.on_start()
        return await step._tick(step.target_start, 1.0)

    assert asyncio.run(go()) is False
    assert cbpi.kettle.auto("hlt") == (False, 0), "post3 never heated the water"


def saved(monkeypatch, props, at=NIGHT, cbpi=None):
    monkeypatch.setattr(bs, "datetime", frozen(at))
    cbpi = cbpi or hlt_and_tun()
    asyncio.run(step_with(props, cbpi).on_props_saved())
    return cbpi


def test_saving_no_time_or_one_already_gone_says_nothing(monkeypatch):
    """No time, or one that isn't in the future, isn't a mistake: the step heats as soon as it starts."""
    for props in ({"Mode": "Today", "StartTime": "07:00"}, {"Mode": "Date", "StartDate": "2026-10-20", "StartTime": "07:00"},
                  {"Mode": "Tomorrow", "StartTime": ""}, dict(HERMS, Mode="", StartDate="", StartTime="", Heater_Watts="")):
        cbpi = saved(monkeypatch, props)
        assert not cbpi.said("Saved"), (props, cbpi.notes)


def test_saving_ready_by_without_what_it_needs_says_what(monkeypatch):
    for props, says in (
            (dict(HERMS, Heat_Kettle=""), "Ready by needs a Kettle"),
            (dict(HERMS, Heater_Watts=""), "Ready by needs the element's power in watts, more than 0. Give it in this step's Element power."),
            (dict(HERMS, Volume=0), "Ready by needs the Water volume (more than 0)."),
            ({"Mode": "Tomorrow", "StartTime": "25:00"}, "Invalid start time '25:00' (expected HH:MM).")):
        cbpi = saved(monkeypatch, props)
        assert cbpi.said("Saved, but this step cannot start as set: " + says), cbpi.notes


def test_saving_good_settings_says_nothing_more(monkeypatch):
    cbpi = saved(monkeypatch, dict(HERMS, Mode="Tomorrow", StartTime="07:00"))
    assert cbpi.notes == [], cbpi.notes


def test_setup_builds_the_forms_in_the_servers_language(monkeypatch):
    import cbpi4_BrewStart as plugin
    from cbpi4_BrewStart.step_status_actor import StepStatusActor

    monkeypatch.setattr(bs.BrewStart, "cbpi_parameters", bs.BrewStart.cbpi_parameters)
    monkeypatch.setattr(StepStatusActor, "cbpi_parameters", StepStatusActor.cbpi_parameters)
    registered = {}
    cbpi = types.SimpleNamespace(
        config=types.SimpleNamespace(
            get=lambda k, d=None: "Deutsch" if k == bs.LANGUAGE_SETTING else d),
        plugin=types.SimpleNamespace(register=lambda name, cls: registered.setdefault(name, cls)))
    plugin.setup(cbpi)
    assert {"BrewStart", "BrewStartSettings", "StepStatusActor"} <= set(registered)
    german = by_label(registered["BrewStart"].cbpi_parameters)
    assert german["StartTime"].description == bs.t("prop_start_time", "de")
    assert by_label(registered["StepStatusActor"].cbpi_parameters)["StepKind"].description \
        == bs.t("actor_step_kind", "de")


def test_the_language_setting_is_added_once_in_english():
    from cbpi.api.config import ConfigType
    from cbpi4_BrewStart.settings import BrewStartSettings

    added = []

    class Config:
        def __init__(self, value):
            self.value = value

        def get(self, name, default=None):
            return self.value if name == bs.LANGUAGE_SETTING else default

        async def add(self, name, value, type, description, source, options):
            added.append(dict(name=name, value=value, type=type, description=description,
                              options=options))

    async def start(config):
        await BrewStartSettings(types.SimpleNamespace(config=config))._task

    asyncio.run(start(Config(None)))
    assert len(added) == 1
    assert added[0]["name"] == "BREWSTART_LANGUAGE" and added[0]["value"] == "English"
    assert added[0]["type"] == ConfigType.SELECT
    assert [o["value"] for o in added[0]["options"]] == ["English", "Deutsch"]
    assert not GERMAN.search(added[0]["description"])
    asyncio.run(start(Config("Deutsch")))
    assert len(added) == 1, "a brewer's choice was overwritten"


# ----------------------------------------------------------- when

def ticks(step, start, minutes):
    async def go():
        await step.on_start()
        return [await step._tick(start + bs.timedelta(minutes=m), 1.0 + m * 60)
                for m in range(minutes)]
    return asyncio.run(go())


def test_tomorrow_is_the_next_morning(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = Cbpi()
    step = step_with({"Mode": "Tomorrow", "StartTime": "07:00"}, cbpi)
    asyncio.run(step.on_start())
    assert step.target_start == REAL_DATETIME(2026, 10, 24, 7, 0)
    assert cbpi.said("Heating starts at Sat Oct 24, 07:00: the HLT heats to 152.0 \u00b0F and holds it until "
                     "you press Next."), cbpi.notes


def test_a_date_and_time_from_the_pickers(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    step = step_with({"Mode": "Date", "StartDate": "2026-10-25", "StartTime": "06:30"}, Cbpi())
    asyncio.run(step.on_start())
    assert step.target_start == REAL_DATETIME(2026, 10, 25, 6, 30)


def test_a_time_already_gone_at_start_heats_now_and_says_so_in_log(monkeypatch):
    """Today with a time already passed - chosen in the evening for the morning, say - is no time to wait for: START
    heats the water at once, and LOG says why."""
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = hlt_and_tun()
    step = step_with(dict(HERMS, Mode="Today", StartDate="", StartTime="07:00"), cbpi)
    assert not any(ticks(step, NIGHT, 60))
    assert [m for m, action in cbpi.notes if action] == [], cbpi.notes
    assert cbpi.said("07:00 Fri has passed, so the water heats now."), cbpi.notes
    assert cbpi.kettle.auto("hlt") == (True, 163) and step.summary == "Heating to 163.0 \u00b0F"


def test_a_blank_start_time_heats_as_soon_as_the_step_starts(monkeypatch):
    """A blank StartTime, whatever the Timing, is no time to wait for: never a guessed time such as 06:00, and never an
    error. START heats at once, needing no element power, says nothing of its own, and only Next moves on."""
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    for timing in ("Ready by", "Start at", ""):
        cbpi = hlt_and_tun()
        step = step_with(dict(HERMS, Timing=timing, Mode="Tomorrow", StartTime="", Heater_Watts=""), cbpi)
        assert not any(ticks(step, NIGHT, 12 * 60))
        assert cbpi.kettle.auto("hlt") == (True, 163), timing
        assert cbpi.notes == [], (timing, cbpi.notes)
        assert step.target_start is None and step.ready_at is None and "_brewstart_problem" not in step.props


def test_messages_follow_the_servers_language(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = Cbpi(settings={"BREWSTART_LANGUAGE": "Deutsch"})
    asyncio.run(step_with({"Mode": "Tomorrow", "StartTime": "07:00"}, cbpi).on_start())
    assert cbpi.said("Heizbeginn 24.10.2026 07:00"), cbpi.notes


# ----------------------------------------------------------- remembering

def restart(step, cbpi, step_id=None):
    """The server back after a power cut: a new instance of the step, built
    from what it saved to step_data.json - JSON there and back."""
    props = json.loads(json.dumps(dict(step.props)))
    return bs.BrewStart(cbpi, step_id or step.id, step.name, props, lambda s, r: None)


def started_tonight(monkeypatch, props, cbpi=None):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = cbpi or Cbpi()
    step = step_with(props, cbpi)
    asyncio.run(step.on_start())
    return step, cbpi


TOMORROW_7 = {"Mode": "Tomorrow", "StartTime": "07:00"}


def test_the_moment_is_kept_and_saved(monkeypatch):
    step, cbpi = started_tonight(monkeypatch, TOMORROW_7)
    assert step.props[PLANNED] == "s1|Tomorrow|07:00||2026-10-24T07:00:00"
    assert cbpi.saves == 1


def test_resumed_at_dawn_it_waits_for_the_same_morning(monkeypatch):
    step, cbpi = started_tonight(monkeypatch, TOMORROW_7)
    monkeypatch.setattr(bs, "datetime", frozen(REAL_DATETIME(2026, 10, 24, 5, 30)))
    again = restart(step, cbpi)
    asyncio.run(again.on_start())
    assert again.target_start == REAL_DATETIME(2026, 10, 24, 7, 0)


def test_control_without_the_kept_moment_it_waits_a_day_too_long(monkeypatch):
    step, cbpi = started_tonight(monkeypatch, TOMORROW_7)
    del step.props[PLANNED]
    monkeypatch.setattr(bs, "datetime", frozen(REAL_DATETIME(2026, 10, 24, 5, 30)))
    again = restart(step, cbpi)
    asyncio.run(again.on_start())
    assert again.target_start == REAL_DATETIME(2026, 10, 25, 7, 0)


def test_resumed_after_its_time_it_heats_at_once_and_holds(monkeypatch):
    """The brewer pressed Resume after the time: set up properly, so the water heats at once - and only Next moves
    BrewStart on."""
    step, cbpi = started_tonight(monkeypatch, TOMORROW_7)
    late = REAL_DATETIME(2026, 10, 24, 7, 30)
    monkeypatch.setattr(bs, "datetime", frozen(late))
    again = restart(step, cbpi)
    assert ticks(again, late, 3) == [False, False, False]
    assert again.heating is True and cbpi.kettle.auto("hlt") == (True, 152.0)
    assert not cbpi.said("nothing heats by itself"), cbpi.notes


def test_ready_by_resumed_too_late_to_be_on_time_heats_at_once(monkeypatch):
    step, cbpi = started_tonight(monkeypatch, dict(HERMS, **TOMORROW_7), hlt_and_tun())
    late = REAL_DATETIME(2026, 10, 24, 6, 30)
    monkeypatch.setattr(bs, "datetime", frozen(late))
    again = restart(step, cbpi)
    assert ticks(again, late, 1) == [False]       # heating, and only Next moves on
    assert again.ready_at == REAL_DATETIME(2026, 10, 24, 7, 0)
    assert cbpi.kettle.auto("hlt") == (True, 163)
    assert cbpi.said("Heating now. The water will be ready about "), cbpi.notes


def test_reset_forgets_the_moment(monkeypatch):
    step, cbpi = started_tonight(monkeypatch, TOMORROW_7)
    asyncio.run(step.reset())
    assert PLANNED not in step.props
    next_evening = REAL_DATETIME(2026, 10, 24, 22, 0)
    monkeypatch.setattr(bs, "datetime", frozen(next_evening))
    again = restart(step, cbpi)
    asyncio.run(again.on_start())
    assert again.target_start == REAL_DATETIME(2026, 10, 25, 7, 0)


def test_changed_settings_are_worked_out_afresh(monkeypatch):
    step, cbpi = started_tonight(monkeypatch, TOMORROW_7)
    step.props["StartTime"] = "06:30"
    later = REAL_DATETIME(2026, 10, 23, 23, 0)
    monkeypatch.setattr(bs, "datetime", frozen(later))
    again = restart(step, cbpi)
    asyncio.run(again.on_start())
    assert again.target_start == REAL_DATETIME(2026, 10, 24, 6, 30)


def test_a_moment_copied_into_another_step_is_not_its_own(monkeypatch):
    """Saved to the recipe book with the profile and loaded back as a new step
    the next evening: taken as its own, this morning's 07:00 would count as a
    brew resumed late - and go on at once."""
    step, cbpi = started_tonight(monkeypatch, TOMORROW_7)
    next_evening = REAL_DATETIME(2026, 10, 24, 22, 0)
    monkeypatch.setattr(bs, "datetime", frozen(next_evening))
    copy = restart(step, cbpi, step_id="s2")
    assert ticks(copy, next_evening, 1) == [False]
    assert copy.target_start == REAL_DATETIME(2026, 10, 25, 7, 0)


def test_a_moment_from_days_ago_is_not_used(monkeypatch):
    step, cbpi = started_tonight(monkeypatch, TOMORROW_7)
    days_later = REAL_DATETIME(2026, 10, 26, 22, 0)
    monkeypatch.setattr(bs, "datetime", frozen(days_later))
    again = restart(step, cbpi)
    asyncio.run(again.on_start())
    assert again.target_start == REAL_DATETIME(2026, 10, 27, 7, 0)


# ----------------------------------------------------------- controls: 1.2.0.post3

def test_control_post3_form_was_bilingual_and_asked_for_more():
    old = load_control(POST3)
    form = old.BrewStart.cbpi_parameters
    assert any(GERMAN.search(p.description or "") for p in form)
    assert {"Strike_Kettle", "Strike_Volume", "Efficiency_Pct", "Margin_Minutes",
            "Language"} <= set(labels(form))
    assert by_label(form)["Mode"].options == ["Today", "DateTime", "Daily"]


def test_control_post3_handed_over_at_once_for_a_time_already_past(monkeypatch):
    old = load_control(POST3)
    monkeypatch.setattr(old, "datetime", frozen(NIGHT))
    step = step_with({"StartDate": "2026-10-23 21:00"}, Cbpi(), module=old)
    assert ticks(step, NIGHT, 1) == [True]


def test_control_post3_reminded_of_campden_when_the_brew_started_not_on_save(monkeypatch):
    old = load_control(POST3)
    monkeypatch.setattr(old, "datetime", frozen(NIGHT))
    cbpi = hlt_and_tun()
    step = step_with(dict(HERMS, Campden_Reminder="Yes"), cbpi, module=old)
    asyncio.run(step.on_props_saved())
    assert not cbpi.said("Campden"), cbpi.notes
    asyncio.run(step.on_start())
    assert cbpi.said("Campden"), cbpi.notes
