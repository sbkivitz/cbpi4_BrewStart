"""The real BrewStart step: it looks at the wall clock, and rebuilds nothing.

Needs CraftBeerPi importable - the step subclasses CBPiStep - and is skipped
without it.

The negative control is 6ef8098, a step that re-checks the wall clock by
rebuilding its Timer whenever the two disagree. The rebuild runs inside the old
Timer's own update, and a Timer cannot be stopped from inside itself: stop()
cancels the task and then awaits it, the await swallows the cancellation, and
the old countdown runs on, re-detecting the same drift every second - one
100 s clock correction gives 24 "System clock changed" notifications, 8 "start
time reached" and a countdown still running after the step has finished.

The step here is a Start at, which heats Heat_Kettle from its time and holds
it until the brewer's Next: "its time comes" is its heating starting, and it
never hands over by itself.

And in a simulation "the wall clock" is the simulation's: the server's one
clock, which runs SIM_TIME_SCALE times as fast. 1.2.0.post2, fece853, reads
the PC's clock there - planning on the PC's date and waiting real minutes for
a start a few simulated minutes away - and is the control for that.
"""

import asyncio
import importlib.util
import subprocess
import sys
import tempfile
import time
import types
from datetime import datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("cbpi")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cbpi4_BrewStart.brew_start as bs  # noqa: E402
from cbpi.api import clock  # noqa: E402
from cbpi.api.step import StepResult  # noqa: E402
from cbpi4_BrewStart.schedule import plan_ready_by  # noqa: E402

CONTROL = "6ef8098"
POST2 = "fece853"
REAL_DATETIME = datetime


class Kettle:
    def __init__(self, name, sensor):
        self.id = None
        self.name = name
        self.sensor = sensor
        self.target_temp = 0
        self.instance = None    # its logic: AUTO off


class Kettles:
    """The server's kettle controller, as far as BrewStart reaches into it: a
    kettle by id, its target, and its AUTO on and off (BrewStart 1.3.0.post1 heats
    Heat_Kettle itself). `calls` is what it was asked, in order."""

    def __init__(self, kettles):
        self.kettles = kettles
        for kettle_id, kettle in kettles.items():
            if getattr(kettle, "id", None) is None:
                kettle.id = kettle_id
        self.calls = []

    def find_by_id(self, kettle_id):
        return self.kettles.get(kettle_id)

    async def set_target_temp(self, kettle_id, temp):
        self.calls.append(("target", kettle_id, temp))
        self.kettles[kettle_id].target_temp = temp

    async def start(self, kettle_id):
        self.calls.append(("on", kettle_id))
        self.kettles[kettle_id].instance = types.SimpleNamespace(state=True, running=True)

    async def stop(self, kettle_id):
        self.calls.append(("off", kettle_id))
        instance = self.kettles[kettle_id].instance
        if instance is not None:
            instance.state = instance.running = False

    def auto(self, kettle_id):
        """(AUTO on, target) of a kettle."""
        kettle = self.kettles[kettle_id]
        return bool(getattr(kettle.instance, "state", False)), kettle.target_temp


class Cbpi:
    """The parts of the server the step touches."""

    def __init__(self, unit="F", readings=None, kettles=None, settings=None):
        self.notes = []
        self.saves = 0
        # Without a brewery given, an HLT whose water reads 60 F, for the Start at step_with builds.
        self.readings = readings if readings is not None else {"hlt-probe": {"value": 60.0, "age": 1, "max_age": 30}}
        kettles = kettles if kettles is not None else {"hlt": Kettle("HLT", "hlt-probe")}
        settings = dict(settings or {}, TEMP_UNIT=unit)
        self.config = types.SimpleNamespace(
            get=lambda k, default=None: settings.get(k, default))

        async def save():
            self.saves += 1

        self.step = types.SimpleNamespace(push_udpate=lambda: None, save=save)
        self.kettle = Kettles(kettles)
        self.sensor = types.SimpleNamespace(
            get_sensor_value=lambda i: self.readings.get(i))

    def notify(self, title, message, *args, **kwargs):
        self.notes.append((message, kwargs.get("action")))

    def said(self, text):
        return [m for m, _ in self.notes if text in m]


def frozen(at):
    class Frozen(REAL_DATETIME):
        @classmethod
        def now(cls, tz=None):
            return at
    return Frozen


def shifted(offset):
    class Shifted(REAL_DATETIME):
        @classmethod
        def now(cls, tz=None):
            return REAL_DATETIME.now() + offset[0]
    return Shifted


def step_with(props, cbpi, done=None, module=bs):
    base = {"Mode": "DateTime", "Timing": "Start at", "Heat_Kettle": "hlt", "Ready_Temp": 152, "NotifyBefore": 0}
    base.update(props)
    on_done = (lambda s, r: done.append(r)) if done is not None else (lambda s, r: None)
    return module.BrewStart(cbpi, "s1", "BrewStart", base, on_done)


NIGHT = REAL_DATETIME(2026, 10, 23, 22, 0, 0)


# ----------------------------------------------------------- the clock

def test_a_clock_change_is_reported_once(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = Cbpi()
    step = step_with({"StartDate": "2026-10-24 06:00"}, cbpi)

    async def go():
        await step.on_start()
        handed_over = []
        for i in range(5):
            handed_over.append(await step._tick(NIGHT + timedelta(seconds=i), 1000.0 + i))
        # NTP steps the wall clock forward two hours; the monotonic clock does not jump.
        for i in range(5, 10):
            handed_over.append(await step._tick(
                NIGHT + timedelta(hours=2, seconds=i), 1000.0 + i))
        return handed_over

    handed_over = asyncio.run(go())
    assert len(cbpi.said("System clock changed")) == 1, cbpi.notes
    assert not any(handed_over)
    assert step.target_start == REAL_DATETIME(2026, 10, 24, 6, 0)


def test_reaching_the_time_starts_heating_once_and_never_hands_over(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = Cbpi()
    step = step_with({"StartDate": "2026-10-23 22:00:05"}, cbpi)

    async def go():
        await step.on_start()
        looks = []
        for i in range(10):
            looks.append((await step._tick(NIGHT + timedelta(seconds=i), 50.0 + i), step.heating))
        return looks

    looks = asyncio.run(go())
    assert [handed for handed, _ in looks] == [False] * 10, "it handed over by itself"
    assert [heating for _, heating in looks] == [False] * 5 + [True] * 5
    assert len(cbpi.said("Time to heat")) == 1, cbpi.notes
    assert cbpi.kettle.auto("hlt") == (True, 152.0)


@pytest.mark.parametrize("auto_next", ["Yes", "No"])
def test_autonext_saved_by_an_older_form_is_not_read(monkeypatch, auto_next):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = Cbpi()
    step = step_with({"StartDate": "2026-10-23 22:00:02", "AutoNext": auto_next}, cbpi)

    async def go():
        await step.on_start()
        return [await step._tick(NIGHT + timedelta(seconds=i), 50.0 + i) for i in range(10)]

    assert not any(asyncio.run(go()))
    assert step.heating is True and not [m for m, action in cbpi.notes if action], cbpi.notes


def test_a_time_already_past_when_the_brew_starts_heats_at_once(monkeypatch):
    """A time over before the brew was started (an old date, Today meant for tomorrow) is no time to wait for: START
    heats the water at once, as with no time, and LOG says why. Nothing is kept for a restart, and only Next moves
    on."""
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = Cbpi()
    step = step_with({"StartDate": "2026-10-23 21:00"}, cbpi)

    async def go():
        await step.on_start()
        return [await step._tick(NIGHT + timedelta(minutes=m), 1.0 + m * 60)
                for m in range(30)]

    assert not any(asyncio.run(go())) and step.heating is True
    assert [m for m, action in cbpi.notes if action] == [], cbpi.notes
    assert "21:00 Fri has passed, so the water heats now." in [m for m, _ in cbpi.notes], cbpi.notes
    assert bs.BrewStart.PLANNED_PROP not in step.props, "a moment never acted on is not kept"


def test_a_configuration_error_never_starts_by_itself(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = Cbpi()
    step = step_with({"StartDate": "2026-10-24 06:00", "Timing": "Ready by", "Heat_Kettle": ""}, cbpi)

    async def go():
        await step.on_start()
        return [await step._tick(NIGHT + timedelta(hours=h), 1.0 + h * 3600) for h in range(12)]

    assert not any(asyncio.run(go()))
    assert [m for m, action in cbpi.notes if action] == [], "nothing to heat: no HEAT NOW, and never Next Step"
    assert any("Kettle" in m for m, _ in cbpi.notes), cbpi.notes


# ----------------------------------------------------------- ready by

def hlt_and_tun(hlt=64.0, tun=63.0):
    readings = {"hlt-probe": {"value": hlt, "age": 1, "max_age": 30},
                "mt-probe": {"value": tun, "age": 1, "max_age": 30}}
    kettles = {"hlt": Kettle("HLT", "hlt-probe"), "mt": Kettle("Mash Tun", "mt-probe")}
    return Cbpi(unit="F", readings=readings, kettles=kettles)


#: All the strike and sparge water heated together in the HLT. Volume is all
#: of it.
HERMS = {"StartDate": "2026-10-24 07:00", "Timing": "Ready by",
         "Heat_Kettle": "hlt", "Ready_Temp": 163, "Volume": 23, "Volume_Unit": "gal",
         "Heater_Watts": 5346}

#: Settings an older form asked for and saved, which do not change the plan.
NO_LONGER_ASKED = {"Strike_Kettle": "mt", "Strike_Volume": 8, "Efficiency_Pct": 50,
                   "Margin_Minutes": 60, "Language": "Deutsch"}


def test_ready_by_plans_all_the_water_from_the_hlt(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = hlt_and_tun()
    step = step_with(HERMS, cbpi)
    asyncio.run(step.on_start())
    expected = plan_ready_by(REAL_DATETIME(2026, 10, 24, 7, 0), 163, 5346, "F", 23, 64.0,
                             volume_unit="gal")
    assert step.target_start == expected.start
    assert len(cbpi.said("heating starts about Sat Oct 24")) == 1, cbpi.notes
    assert not cbpi.said("strike water"), cbpi.notes


def test_settings_the_form_no_longer_asks_for_change_nothing(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    plain, older = step_with(HERMS, hlt_and_tun()), step_with(dict(HERMS, **NO_LONGER_ASKED),
                                                              hlt_and_tun())
    asyncio.run(plain.on_start())
    asyncio.run(older.on_start())
    assert older.target_start == plain.target_start
    assert older.language == "en"


def test_ready_by_replans_as_the_water_cools(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = hlt_and_tun()
    step = step_with(HERMS, cbpi)

    async def go():
        await step.on_start()
        first = step.target_start
        cbpi.readings["hlt-probe"]["value"] = 55.0
        cbpi.readings["mt-probe"]["value"] = 55.0
        planned = step._planned_at
        await step._tick(NIGHT + timedelta(seconds=30), planned + 30)
        too_soon = step.target_start
        await step._tick(NIGHT + timedelta(seconds=61), planned + 61)
        return first, too_soon, step.target_start

    first, too_soon, later = asyncio.run(go())
    assert too_soon == first, "re-planned before REPLAN_INTERVAL_S"
    assert later < first, "colder water must move the start earlier"
    assert not cbpi.said("System clock changed")


def test_a_stale_reading_is_not_planned_from(monkeypatch):
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    cbpi = hlt_and_tun()
    cbpi.readings["hlt-probe"] = {"value": 160.0, "age": 900, "max_age": 30}
    step = step_with(HERMS, cbpi)
    asyncio.run(step.on_start())
    assert step.plan.assumed
    assert step.plan.water_temp < 40
    assert len(cbpi.said("No usable reading from HLT")) == 1, cbpi.notes


def test_campden_reminder_comes_when_the_step_is_saved(monkeypatch):
    """The Campden reminder comes when the step is saved, which is when the
    water is drawn. The dose is for all the water, and the brew's start says
    nothing more about it."""
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    quiet = hlt_and_tun()
    asyncio.run(step_with(HERMS, quiet).on_props_saved())
    assert not quiet.said("Campden")

    asked = hlt_and_tun()
    step = step_with(dict(HERMS, Campden_Reminder="Yes"), asked)
    asyncio.run(step.on_props_saved())
    reminders = asked.said("Campden")
    assert len(reminders) == 1 and reminders[0].endswith("Campden: 1¼ tablets for 23 gal"), \
        asked.notes

    asyncio.run(step.on_start())
    assert len(asked.said("Campden")) == 1, "the brew's start repeated it"

    blank = hlt_and_tun()
    asyncio.run(step_with(dict(HERMS, Campden_Reminder="Yes", Volume=""), blank)
                .on_props_saved())
    assert len(blank.said("water volume is blank")) == 1, blank.notes


# ----------------------------------------------------------- the real loop

def run_with_clock_correction(module, monkeypatch, seconds):
    """Start the step for real, step the wall clock 118 s forward 0.3 s in."""
    offset = [timedelta(0)]
    monkeypatch.setattr(module, "datetime", shifted(offset))
    if hasattr(module.BrewStart, "TICK_S"):
        monkeypatch.setattr(module.BrewStart, "TICK_S", 0.05)
    cbpi = Cbpi()
    done = []
    target = REAL_DATETIME.now() + timedelta(seconds=120)
    step = step_with({"StartDate": target.strftime("%Y-%m-%d %H:%M:%S")}, cbpi,
                     done=done, module=module)

    async def go():
        await step.start()
        await asyncio.sleep(0.3)
        offset[0] = timedelta(seconds=118)
        await asyncio.sleep(seconds)
        # The step's own loop runs on, holding the water: anything else left running is a leak.
        leftovers = [t for t in asyncio.all_tasks()
                     if t is not asyncio.current_task() and t is not getattr(step, "task", None)]
        for task in leftovers + [getattr(step, "task", None)]:
            if task is not None:
                task.cancel()
        return len(leftovers)

    leftovers = asyncio.run(go())
    return cbpi, done, leftovers


def test_the_real_loop_survives_a_clock_correction(monkeypatch):
    """Heats once at its time, says the clock changed once, never hands over, and leaves nothing running."""
    cbpi, done, leftovers = run_with_clock_correction(bs, monkeypatch, 3.5)
    assert StepResult.NEXT not in done, done
    assert len(cbpi.said("Heating starts at")) == 1, cbpi.notes
    assert len(cbpi.said("System clock changed")) == 1, cbpi.notes
    assert len(cbpi.said("Time to heat")) == 1, cbpi.notes
    assert ("on", "hlt") in cbpi.kettle.calls, cbpi.kettle.calls
    assert leftovers == 0


def load_control(commit=CONTROL):
    try:
        source = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"{commit}:cbpi4_BrewStart/brew_start.py"],
            capture_output=True, text=True, encoding="utf-8", check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip(f"git history with {commit} not available")
    path = Path(tempfile.mkdtemp()) / "brew_start_control.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("brew_start_control", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_control_the_timer_rebuild_floods_and_leaks(monkeypatch):
    cbpi, done, leftovers = run_with_clock_correction(load_control(), monkeypatch, 4.5)
    assert len(cbpi.said("System clock changed")) > 1, cbpi.notes
    assert leftovers > 0


# ----------------------------------------------------------- the brewing clock
#
# A simulation at 60x gives the same results as one at 1x, 60 times faster. It
# runs the server's one clock (cbpi.api.clock) at SIM_TIME_SCALE, and the water
# heats and every other step's timer counts by it.

#: A day on the simulation's clock, weeks from the PC's - as on a simulator
#: that has run for a day at 60x.
SIM_DAY = (REAL_DATETIME.now() + timedelta(days=52)).replace(
    hour=17, minute=0, second=0, microsecond=0)
TONIGHT = dict(HERMS, Mode="Today", StartDate="", StartTime="19:00")
AN_HOUR_ON = {"StartDate": (SIM_DAY + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")}


class HandClock(clock.TimeSource):
    """A simulation's clock that the test moves by hand."""

    rate = 60.0

    def __init__(self, at):
        self.t = at.timestamp()
        self.m = 10_000.0

    def now(self):
        return self.t

    def monotonic(self):
        return self.m

    def advance(self, seconds):
        self.t += seconds
        self.m += seconds

    async def sleep(self, seconds):
        await asyncio.sleep(0)


@pytest.fixture
def simulation():
    """Run one test on a simulation's clock, and put the real one back."""
    replaced = []

    def install(source):
        replaced.append(clock.set_source(source))
        return source

    yield install
    if replaced:
        clock.set_source(replaced[0])


def look_for_an_hour(step, sim):
    """Two simulated minutes a look, for an hour and a look more."""
    async def go():
        await step.on_start()
        looks = []
        for _ in range(31):
            sim.advance(120)
            looks.append(await step._tick())
        return looks
    return asyncio.run(go())


def test_a_rig_asks_the_wall_clock_itself(monkeypatch):
    """On a rig the brewing clock is real time, and nothing about the step changes."""
    assert isinstance(clock.get_source(), clock.RealTimeSource)
    monkeypatch.setattr(bs, "datetime", frozen(NIGHT))
    assert bs.brewing_now() == NIGHT
    before = time.monotonic()
    assert before <= bs.brewing_monotonic() <= time.monotonic()
    monkeypatch.setattr(bs, "brewing_clock", None)  # upstream CraftBeerPi has none
    assert bs.brewing_now() == NIGHT


def test_ready_by_is_planned_on_the_simulations_clock(simulation):
    simulation(HandClock(SIM_DAY))
    step = step_with(TONIGHT, hlt_and_tun())
    asyncio.run(step.on_start())
    ready = SIM_DAY.replace(hour=19)
    expected = plan_ready_by(ready, 163, 5346, "F", 23, 64.0, volume_unit="gal")
    assert step.ready_at == ready
    assert step.target_start == expected.start
    assert step.wall_clock_remaining() == int((expected.start - SIM_DAY).total_seconds())


def test_control_post2_plans_on_the_pcs_date(simulation):
    simulation(HandClock(SIM_DAY))
    step = step_with(TONIGHT, hlt_and_tun(), module=load_control(POST2))
    asyncio.run(step.on_start())
    assert step.ready_at.date() != SIM_DAY.date()


def test_the_start_comes_when_the_simulations_clock_reaches_it(simulation):
    sim = simulation(HandClock(SIM_DAY))
    cbpi = Cbpi()
    step = step_with(AN_HOUR_ON, cbpi)
    looks = look_for_an_hour(step, sim)
    assert not any(looks), "it handed over by itself"
    assert step.heating is True and len(cbpi.said("Time to heat")) == 1, cbpi.notes
    assert step.asked_for == SIM_DAY + timedelta(hours=1)
    assert not cbpi.said("System clock changed"), cbpi.notes


def test_control_post2_never_reaches_a_simulated_start(simulation):
    sim = simulation(HandClock(SIM_DAY))
    looks = look_for_an_hour(step_with(AN_HOUR_ON, Cbpi(), module=load_control(POST2)), sim)
    assert not any(looks)


def test_control_half_a_clock_reports_a_change_at_every_look(simulation, monkeypatch):
    """The time of day from the simulation, intervals from the PC: a flood."""
    monkeypatch.setattr(bs, "brewing_monotonic", time.monotonic)
    sim = simulation(HandClock(SIM_DAY))
    cbpi = Cbpi()
    look_for_an_hour(step_with(AN_HOUR_ON, cbpi), sim)
    assert len(cbpi.said("System clock changed")) > 1, cbpi.notes


def hand_over_at_60x(module, simulation, seconds=2.5):
    """Start the step for real on a clock running 60x, its Start at 90 simulated seconds ahead.

    Returns (what, simulated seconds after the start) for each time it acted: "heat" as its heating began, or the
    result it handed over with (an older BrewStart's Start at handed over and heated nothing).
    """
    sim = simulation(clock.ScaledTimeSource(60))
    start = (REAL_DATETIME.fromtimestamp(sim.now())
             + timedelta(seconds=90)).replace(microsecond=0)
    props = {"Mode": "DateTime", "Timing": "Start at", "Heat_Kettle": "hlt", "Ready_Temp": 152,
             "NotifyBefore": 0, "Language": "English", "StartDate": start.strftime("%Y-%m-%d %H:%M:%S")}
    acted = []
    step = module.BrewStart(Cbpi(), "s1", "BrewStart", props,
                            lambda s, r: acted.append((r, sim.now() - start.timestamp())))

    async def go():
        await step.start()
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            if getattr(step, "heating", False) and not any(what == "heat" for what, _ in acted):
                acted.append(("heat", sim.now() - start.timestamp()))
            await asyncio.sleep(0.005)
        before_cleanup = list(acted)  # cancelling a waiting step reports too
        for task in [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]:
            task.cancel()
        return before_cleanup

    return asyncio.run(go())


def test_the_real_loop_lands_on_the_start_at_60x(simulation):
    handed = hand_over_at_60x(bs, simulation)
    assert [r for r, _ in handed] == ["heat"], handed
    assert -1.5 <= handed[0][1] <= 5, f"{handed[0][1]:+.1f} simulated s from the start"


def test_control_post2_is_still_waiting_at_60x(simulation):
    assert hand_over_at_60x(load_control(POST2), simulation) == []


def test_control_a_whole_look_late_without_the_short_last_pause(simulation, monkeypatch):
    monkeypatch.setattr(bs.BrewStart, "_pause", lambda self: self.TICK_S)
    handed = hand_over_at_60x(bs, simulation)
    assert handed and handed[0][1] > 20, handed


# ----------------------------------------------- daylight saving, on the real step
#
# US daylight saving ends at 02:00 on Sunday 1 Nov 2026: the clock on the wall
# goes from 01:59:59 back to 01:00:00, and the hour after 01:00 happens twice.
# A brewer setting up on Saturday night for Sunday morning waits across it.
# These drive the real on_start() and _tick() through that night, not a copy
# of wall_clock_remaining.

SAT_NIGHT = REAL_DATETIME(2026, 10, 31, 22, 0, 0)
SUN_SIX = REAL_DATETIME(2026, 11, 1, 6, 0, 0)


class WallClock:
    """What datetime.now() and time.monotonic() say on a Pi in Pacific time.

    `elapsed` is real seconds since `start`. The wall clock follows it until
    `fall_back_after` (02:00 PDT, four hours after 22:00), when it reads an
    hour less - 01:00 PST - and carries on from there; `jump`, when given, is
    added from `jump_after` on instead, for a clock stepped by hand or by NTP.
    Monotonic time never repeats and never jumps.
    """

    def __init__(self, start=SAT_NIGHT, fall_back_after=4 * 3600, jump=0, jump_after=None):
        self.start, self.fall_back_after = start, fall_back_after
        self.jump, self.jump_after = jump, jump_after
        self.elapsed = 0.0

    def now(self):
        shown = self.elapsed
        if self.fall_back_after is not None and self.elapsed >= self.fall_back_after:
            shown -= 3600
        if self.jump_after is not None and self.elapsed >= self.jump_after:
            shown += self.jump
        return self.start + timedelta(seconds=shown)

    def monotonic(self):
        return 5000.0 + self.elapsed


def on_the_wall(monkeypatch, wall, module=bs):
    monkeypatch.setattr(module, "brewing_now", wall.now)
    monkeypatch.setattr(module, "brewing_monotonic", wall.monotonic)


def through_the_night(step, wall, every=30, until=10 * 3600):
    """The real on_start(), then the real _tick() every `every` real seconds.

    Returns (real seconds, the wall clock) at the first hand-over - or, for a
    Ready by that heats its kettle itself (1.3.0.post1), the moment it starts heating
    it - or (None, None).
    """
    async def go():
        await step.on_start()
        while wall.elapsed <= until:
            if await step._tick() or getattr(step, "heating", False):
                return wall.elapsed, wall.now()
            wall.elapsed += every
        return None, None
    return asyncio.run(go())


def test_start_at_six_tomorrow_across_the_fall_back_starts_at_six_on_the_wall(monkeypatch):
    wall = WallClock()
    on_the_wall(monkeypatch, wall)
    cbpi = Cbpi()
    step = step_with({"Mode": "Tomorrow", "StartTime": "06:00", "Timing": "Start at"}, cbpi)
    real, shown = through_the_night(step, wall)
    assert shown is not None, cbpi.notes
    assert SUN_SIX <= shown < SUN_SIX + timedelta(seconds=30), shown
    # Nine real hours from 22:00 PDT to 06:00 PST - not the eight on the face.
    assert 9 * 3600 <= real < 9 * 3600 + 30, real / 3600
    assert step.target_start == SUN_SIX
    told = cbpi.said("System clock changed")
    assert len(told) == 1 and "06:00" in told[0], cbpi.notes


def test_ready_by_six_tomorrow_across_the_fall_back_heats_by_the_wall(monkeypatch):
    wall = WallClock()
    on_the_wall(monkeypatch, wall)
    cbpi = hlt_and_tun(hlt=60.0)
    props = {k: v for k, v in HERMS.items() if k != "StartDate"}
    props.update(Mode="Tomorrow", StartTime="06:00", Ready_Temp=152, Volume=15)
    step = step_with(props, cbpi)
    real, shown = through_the_night(step, wall)
    plan = plan_ready_by(SUN_SIX, 152, 5346, "F", 15, 60.0, volume_unit="gal")
    assert plan.start > SAT_NIGHT + timedelta(hours=4)    # after the repeated hour
    assert shown is not None, cbpi.notes
    assert plan.start <= shown < plan.start + timedelta(seconds=30), (shown, plan.start)
    # The real time it took to get there includes the repeated hour.
    assert abs(real - ((plan.start - SAT_NIGHT).total_seconds() + 3600)) < 30
    assert step.ready_at == SUN_SIX


@pytest.mark.parametrize("jump, reported", [
    (0, False), (1, False), (30, False), (59, False), (60, False), (-59, False),
    (61, True), (-61, True), (3600, True), (-3600, True)])
def test_only_a_clock_moved_more_than_a_minute_is_reported(monkeypatch, jump, reported):
    wall = WallClock(start=NIGHT, fall_back_after=None, jump=jump, jump_after=10)
    on_the_wall(monkeypatch, wall)
    cbpi = Cbpi()
    step = step_with({"StartDate": "2026-10-24 06:00"}, cbpi)
    real, shown = through_the_night(step, wall, every=1, until=20)
    assert shown is None
    assert len(cbpi.said("System clock changed")) == (1 if reported else 0), cbpi.notes
    assert step.target_start == REAL_DATETIME(2026, 10, 24, 6, 0)


def test_a_clock_stepped_past_the_start_starts_heating_once(monkeypatch):
    wall = WallClock(start=NIGHT, fall_back_after=None, jump=9 * 3600, jump_after=10)
    on_the_wall(monkeypatch, wall)
    cbpi = Cbpi()
    step = step_with({"StartDate": "2026-10-24 06:00"}, cbpi)
    real, shown = through_the_night(step, wall, every=1, until=20)
    assert real == 10, real
    assert len(cbpi.said("Time to heat")) == 1, cbpi.notes


#: A step that follows a clock change with its target - the arithmetic of a
#: countdown - which a fall-back would make start an hour early by the wall.
FOLLOWS_THE_CLOCK = ("        remaining = max(0, self.wall_clock_remaining(now))\n",
                     "        self.target_start += timedelta(seconds=jump)\n"
                     "        remaining = max(0, self.wall_clock_remaining(now))\n")


def load_mutant(old, new):
    """brew_start.py with exactly one change, from a copy - the source is never written."""
    source = (ROOT / "cbpi4_BrewStart" / "brew_start.py").read_text(encoding="utf-8")
    assert source.count(old) == 1, "the mutation must match exactly once"
    path = Path(tempfile.mkdtemp()) / "brew_start_mutant.py"
    path.write_text(source.replace(old, new, 1), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("brew_start_mutant", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_control_a_step_that_follows_the_clock_back_starts_an_hour_early(monkeypatch):
    mutant = load_mutant(*FOLLOWS_THE_CLOCK)
    wall = WallClock()
    on_the_wall(monkeypatch, wall, module=mutant)
    step = step_with({"Mode": "Tomorrow", "StartTime": "06:00", "Timing": "Start at"},
                     Cbpi(), module=mutant)
    real, shown = through_the_night(step, wall)
    assert shown is not None and shown < SUN_SIX - timedelta(minutes=30), shown
