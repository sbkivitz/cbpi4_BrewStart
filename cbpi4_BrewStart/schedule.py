"""Pure helpers for brew start scheduling (no CraftBeerPi imports)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Tuple

try:
    from .strings import DEFAULT_LANGUAGE, normalise_language, t
except ImportError:  # pragma: no cover - direct import in tests
    from cbpi4_BrewStart.strings import DEFAULT_LANGUAGE, normalise_language, t


DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%y %H:%M",
    "%d.%m.%y-%H:%M",  # DatetimeWaitStep-Format
    "%d.%m.%Y-%H:%M",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%dT%H:%M:%S",
)

TIME_FORMATS = ("%H:%M", "%H:%M:%S", "%H")

DAY_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y")

#: What the step's Mode offers (1.2.0.post4 on).
MODE_TODAY = "Today"
MODE_TOMORROW = "Tomorrow"
MODE_DATE = "Date"
MODES = (MODE_TODAY, MODE_TOMORROW, MODE_DATE)

#: Older names, still read from saved profiles but not offered. DateTime is
#: Date. Daily is the next time the clock shows StartTime - today, or tomorrow
#: once that has passed - which is Today's meaning before 1.2.0.post4.
LEGACY_DATE = "DateTime"
LEGACY_NEXT = "Daily"


def parse_time(value: str, language: str = DEFAULT_LANGUAGE) -> Tuple[int, int, int]:
    """Parse HH:MM[:SS] into (hour, minute, second)."""
    text = (value or "").strip()
    if not text:
        raise ValueError(t("err_time_missing", language))

    for fmt in TIME_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed.hour, parsed.minute, parsed.second
        except ValueError:
            continue
    raise ValueError(t("err_time_invalid", language, value=value))


def parse_day(value: str, language: str = DEFAULT_LANGUAGE) -> datetime:
    """Parse a date alone - YYYY-MM-DD, as a browser's date picker gives it."""
    text = (value or "").strip()
    if not text:
        raise ValueError(t("err_date_missing", language))
    for fmt in DAY_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(t("err_date_invalid", language, value=value))


def parse_datetime(value: str, language: str = DEFAULT_LANGUAGE) -> datetime:
    """Parse a full date+time string."""
    text = (value or "").strip()
    if not text:
        raise ValueError(t("err_datetime_missing", language))

    for fmt in DATETIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(t("err_datetime_invalid", language, value=value))


def time_given(mode: str, start_time: str, start_date: str = "") -> bool:
    """Whether BrewStart's settings give a time to wait for: StartTime, or, with Date (DateTime from older forms), a
    whole date and time in StartDate alone. Without one, BrewStart heats as soon as its step starts."""
    if str(start_time or "").strip():
        return True
    mode = (mode or MODE_TODAY).strip() or MODE_TODAY
    if mode in (MODE_DATE, LEGACY_DATE):
        try:
            parse_datetime(start_date)
        except ValueError:
            return False
        return True
    return False


def resolve_start(
    mode: str,
    start_time: str,
    start_date: str = "",
    now: Optional[datetime] = None,
    language: str = DEFAULT_LANGUAGE,
) -> datetime:
    """
    Resolve the absolute start datetime.

    Modes:
      - Today: today at start_time - even when that has already passed, which
        the step then refuses to act on by itself.
      - Tomorrow: tomorrow at start_time.
      - Date: start_date at start_time. (Older forms: DateTime, and a whole date
        and time in either field alone.)
      - Daily, from older forms: the next time the clock shows start_time.
    Blank is Today. "Today" and "tomorrow" are counted from `now`.
    """
    now = now or datetime.now()
    mode = (mode or MODE_TODAY).strip() or MODE_TODAY

    if mode in (MODE_DATE, LEGACY_DATE):
        date_text = (start_date or "").strip()
        time_text = (start_time or "").strip()

        if date_text and time_text:
            try:
                return parse_datetime(f"{date_text} {time_text}", language)
            except ValueError:
                hour, minute, second = parse_time(time_text, language)
                day = parse_day(date_text, language)
                return day.replace(hour=hour, minute=minute, second=second, microsecond=0)

        if not date_text and not time_text:
            raise ValueError(t("err_datetime_needs_both", language))

        # Older forms took the whole date and time in one field.
        try:
            return parse_datetime(date_text or time_text, language)
        except ValueError:
            pass
        if date_text:
            parse_day(date_text, language)  # a date that is not one says so
            raise ValueError(t("err_time_missing", language))
        parse_time(time_text, language)  # likewise a time
        raise ValueError(t("err_date_missing", language))

    hour, minute, second = parse_time(start_time, language)
    candidate = now.replace(hour=hour, minute=minute, second=second, microsecond=0)

    if mode == MODE_TODAY:
        return candidate

    if mode == MODE_TOMORROW:
        return candidate + timedelta(days=1)

    if mode == LEGACY_NEXT:
        if candidate <= now:
            candidate += timedelta(days=1)
        return candidate

    raise ValueError(t("err_unknown_mode", language, mode=mode))


def format_countdown(seconds: int) -> str:
    """Human-readable countdown, e.g. 1h 05m 03s."""
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes > 0:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


# Named here rather than by strftime's %a and %b, which follow the process's
# locale - a German locale on the Pi would put German names in English text.
_EN_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_EN_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_DE_DAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def format_at(moment: datetime, now: datetime, language: str = DEFAULT_LANGUAGE,
              twelve_hour: bool = False, day: bool = False) -> str:
    """A moment as Brew Day says it: the time in CraftBeerPi's clock format, "7:00 AM" or "07:00", with the weekday
    after it, "7:00 AM Sat" ("07:00 Sa" in German), when `day` is asked for or the moment isn't on `now`'s day."""
    clock = format_clock(moment, twelve_hour)
    if not day and moment.date() == now.date():
        return clock
    days = _DE_DAYS if normalise_language(language) == "de" else _EN_DAYS
    return "{} {}".format(clock, days[moment.weekday()])


def format_clock(moment: datetime, twelve_hour: bool = False) -> str:
    """A time of day as CraftBeerPi's CLOCK_FORMAT shows it: "7:00 AM" and
    "11:15 PM" - midnight "12:00 AM", noon "12:00 PM" - or "07:00" and "23:15".
    "AM" and "PM" whatever the language, as CraftBeerPi writes them."""
    if not twelve_hour:
        return "{:%H:%M}".format(moment)
    return "{}:{:02d} {}".format(moment.hour % 12 or 12, moment.minute,
                                 "AM" if moment.hour < 12 else "PM")


def format_start(start: datetime, language: str = DEFAULT_LANGUAGE,
                 twelve_hour: bool = False) -> str:
    """A start time as the brewer reads it: "Fri Oct 30, 07:00" in English,
    "30.10.2026 07:00" in German - with `twelve_hour`, "Fri Oct 30, 7:00 AM"
    and "30.10.2026 7:00 AM". The weekday is there so that a start a day later
    than meant - Tomorrow chosen after midnight - stands out."""
    clock = format_clock(start, twelve_hour)
    if normalise_language(language) == "de":
        return "{} {}".format(start.strftime("%d.%m.%Y"), clock)
    return "{} {} {}, {}".format(
        _EN_DAYS[start.weekday()], _EN_MONTHS[start.month - 1], start.day, clock)


# ---------------------------------------------------------------------------
# Ready by: work back from when the water must be hot to when heating starts.
# ---------------------------------------------------------------------------

WATER_J_PER_KG_K = 4181.0
WATER_KG_PER_L = 0.995
L_PER_GAL = 3.785411784

#: Share of the element's power that goes into raising the water's
#: temperature, with the controller easing off near the target folded in.
#:
#: Calibrated rather than guessed. A model of a measured 20 gal HLT - 5346 W
#: element, 237,686 J/K, 9 W/K of losses with its pump running, a probe 65 s
#: behind the water - driven by PIDBoil's controller took 50.5 min to bring
#: 15 gal from 60 F to within half a degree of 170 F, 54.6 min from 50 F, and
#: 33.7 min for 10 gal. Water alone at full power would take 45.0, 49.1 and
#: 30.0 min. 0.90 reproduces all three to within a minute.
HEAT_EFFICIENCY = 0.90

#: The water temperature planned from when the vessel's sensor gives no usable
#: reading. Colder than any tap, so heating starts early rather than late:
#: water held hot for a while costs energy, water not ready costs the morning.
ASSUMED_COLD_C = 2.0

DEFAULT_MARGIN_MIN = 10.0

#: cal/g C of what a kettle is made of, as CraftBeerPi's Hardware page offers it, and as BeerSmith's
#: TUN_SPECIFIC_HEAT and CraftBeerPi's strike water model (cbpi.strike.vessels) take it.
SPECIFIC_HEAT = {"stainless_steel": 0.12, "aluminium": 0.22}
MATERIALS = ("stainless_steel", "aluminium", "other")
#: Water's: more, for what a kettle is made of, is a figure mistyped.
MAX_SPECIFIC_HEAT = 1.0
CAL_G_C = 4186.8          # J/(kg K) in 1 cal/(g C)
LB = 0.45359237           # kg in a pound


def _usable(value):
    """A figure to use: a number above 0, else None - blank, 0, negative, not a number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value.strip().replace(",", ".")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def vessel_j_k(empty_weight, material, specific_heat, temp_unit) -> float:
    """J/K of a kettle's own metal, from its figures on CraftBeerPi's Hardware page (4.7.7.post65 or later): what it
    weighs empty - lb on a Fahrenheit brewery, kg on a Celsius one - and what it's made of. Read as CraftBeerPi's
    strike water model reads them: stainless steel 0.12 cal/g C, aluminium 0.22, other at its own specific heat, a
    weight with no material taken as stainless steel. 0.0 when they give nothing: a weight blank, 0 or less or
    unreadable; a material it doesn't know; other without a specific heat above 0 and no more than water's."""
    weight = _usable(empty_weight)
    if weight is None:
        return 0.0
    blank = material is None or (isinstance(material, str) and not material.strip())
    name = None
    if not blank:
        word = "_".join(str(material).strip().lower().replace("-", " ").split()) if isinstance(material, str) else ""
        name = word if word in MATERIALS else None
        if name is None:
            return 0.0
    if name == "other":
        heat = _usable(specific_heat)
        if heat is None or heat > MAX_SPECIFIC_HEAT:
            return 0.0
    else:
        heat = SPECIFIC_HEAT[name or "stainless_steel"]
    kg = weight * LB if is_fahrenheit(temp_unit) else weight
    return kg * heat * CAL_G_C


def is_fahrenheit(temp_unit) -> bool:
    return str(temp_unit or "C").strip().upper().startswith("F")


def to_unit(celsius: float, temp_unit) -> float:
    return celsius * 9.0 / 5.0 + 32.0 if is_fahrenheit(temp_unit) else celsius


class NoWatts(ValueError):
    """Ready by without the element's power in watts: it can't work out when to start heating. Its code, no_watts, goes
    with what BrewStart says of it, so a screen can say it in its own words without reading BrewStart's, which are
    translated."""
    code = "no_watts"


def _positive(value, error_key: str, language: str, error=ValueError) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise error(t(error_key, language)) from None
    if not math.isfinite(number) or number <= 0:
        raise error(t(error_key, language))
    return number


def litres(volume, volume_unit, temp_unit, language: str = DEFAULT_LANGUAGE) -> float:
    """The volume in litres. A blank unit follows the temperature unit:
    gallons on a Fahrenheit rig, litres on a Celsius one."""
    amount = _positive(volume, "err_ready_volume", language)
    unit = str(volume_unit or "").strip().lower()
    if not unit:
        unit = "gal" if is_fahrenheit(temp_unit) else "l"
    return amount * L_PER_GAL if unit.startswith("gal") else amount


def heat_up_minutes(volume, volume_unit, start_temp, target_temp, temp_unit, watts,
                    efficiency=None,
                    language: str = DEFAULT_LANGUAGE, steel_j_k=0.0) -> float:
    """Minutes to heat `volume` of water from start_temp to target_temp.

    Temperatures are in temp_unit. Zero when the water is already there.
    efficiency is a fraction (0.9) or a percentage (90); blank is
    HEAT_EFFICIENCY. steel_j_k: J/K of the kettle's own metal, heated with
    the water (vessel_j_k); 0 leaves it out.
    """
    water_l = litres(volume, volume_unit, temp_unit, language)
    power = _positive(watts, "err_ready_watts", language, NoWatts)
    share = efficiency_fraction(efficiency)
    per_degree = 5.0 / 9.0 if is_fahrenheit(temp_unit) else 1.0
    rise_c = (float(target_temp) - float(start_temp)) * per_degree
    if not rise_c > 0:
        return 0.0
    joules = water_l * WATER_KG_PER_L * WATER_J_PER_KG_K * rise_c
    if steel_j_k and steel_j_k > 0:
        joules += steel_j_k * rise_c
    return joules / (power * share) / 60.0


def efficiency_fraction(value) -> float:
    """The share of the element's power that heats the water, as a fraction.

    Accepts 0.9 or 90. Blank, unreadable or out of range is HEAT_EFFICIENCY:
    above 100% is impossible, and below 10% is a typo rather than a vessel.
    """
    fraction = efficiency_setting(value)
    return HEAT_EFFICIENCY if fraction is None else fraction


def efficiency_setting(value):
    """An efficiency that was set, as a fraction (0.9 or 90 both give 0.9), or
    None when it's blank, unreadable or out of range, so the built-in
    HEAT_EFFICIENCY applies."""
    if value is None or str(value).strip() == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    fraction = number / 100.0 if number > 1.0 else number
    return fraction if 0.1 <= fraction <= 1.0 else None


def format_percent(fraction) -> str:
    """0.85 as "85", 0.875 as "87.5"."""
    return "{:g}".format(round(float(fraction) * 100, 1))


@dataclass(frozen=True)
class ReadyPlan:
    """When heating must start for the water to be ready on time."""

    start: datetime
    heat_minutes: float      # all the water, including strike_minutes
    strike_minutes: float    # the share for strike water heated through a coil
    margin_minutes: float
    water_temp: float        # the heated kettle's water, where the plan starts
    target_temp: float
    assumed: bool            # True when a reading was unusable and ASSUMED_COLD_C stood in

    @property
    def lead_minutes(self) -> float:
        return self.heat_minutes + self.margin_minutes


def margin_minutes(value) -> float:
    """Spare minutes: blank or unreadable is the default, negative is none."""
    if value is None or str(value).strip() == "":
        return DEFAULT_MARGIN_MIN
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DEFAULT_MARGIN_MIN
    if not math.isfinite(number):
        return DEFAULT_MARGIN_MIN
    return max(0.0, number)


def volume_given(value) -> bool:
    """Is an optional volume actually given? Blank and 0 both mean none."""
    if value is None or str(value).strip() == "":
        return False
    try:
        return float(value) != 0
    except (TypeError, ValueError):
        return True  # let litres() report it


def volume_label(volume, volume_unit, temp_unit) -> str:
    unit = str(volume_unit or "").strip() or ("gal" if is_fahrenheit(temp_unit) else "L")
    return "{:g} {}".format(float(volume), unit)


#: One Campden tablet treats 20 US gallons (about 75.7 L) for chlorine and
#: chloramine.
CAMPDEN_L_PER_TABLET = 20 * L_PER_GAL

_QUARTERS = {0: "", 1: "¼", 2: "½", 3: "¾"}


def campden_tablets(water_l: float) -> float:
    """Tablets for water_l of water, rounded UP to a quarter tablet.

    Up, because a little extra metabisulfite is harmless at these doses and
    too little leaves chloramine behind - and a tablet only splits so finely.
    """
    quarters = math.ceil(max(0.0, float(water_l)) / CAMPDEN_L_PER_TABLET * 4 - 1e-9)
    return max(1, quarters) / 4.0


def format_tablets(tablets: float) -> str:
    whole, rest = divmod(int(round(float(tablets) * 4)), 4)
    if whole == 0:
        return _QUARTERS[rest]
    return "{}{}".format(whole, _QUARTERS[rest])


def plan_ready_by(ready_at: datetime, target_temp, watts, temp_unit, volume,
                  water_temp, strike_volume=None, strike_temp=None,
                  volume_unit=None, margin=None, efficiency=None,
                  language: str = DEFAULT_LANGUAGE, steel_j_k=0.0) -> ReadyPlan:
    """Plan the heating start for water that must be at target_temp by ready_at.

    volume is the water in the kettle with the element, water_temp its
    current reading. strike_volume is strike water heated alongside it, as on
    a HERMS whose mash tun is circulated through the coil, strike_temp its own
    reading; blank or 0 when there is none. A reading of None - nothing
    usable - is planned as ASSUMED_COLD_C, and the plan says so. steel_j_k:
    J/K of the kettle's own metal, heated with its water (vessel_j_k).
    """
    try:
        target = float(target_temp)
    except (TypeError, ValueError):
        raise ValueError(t("err_ready_temp", language)) from None
    if not math.isfinite(target):
        raise ValueError(t("err_ready_temp", language))

    cold = to_unit(ASSUMED_COLD_C, temp_unit)
    assumed = water_temp is None
    water = cold if assumed else float(water_temp)
    heat = heat_up_minutes(volume, volume_unit, water, target, temp_unit, watts,
                           efficiency=efficiency, language=language, steel_j_k=steel_j_k)

    strike = 0.0
    if volume_given(strike_volume):
        if strike_temp is None:
            # Usually filled from the same tap the same evening, so the heated
            # kettle's reading is the better stand-in - when there is one.
            assumed = assumed or water_temp is None
            strike_temp = water
        strike = heat_up_minutes(strike_volume, volume_unit, strike_temp, target,
                                 temp_unit, watts, efficiency=efficiency,
                                 language=language)

    spare = margin_minutes(margin)
    return ReadyPlan(
        start=ready_at - timedelta(minutes=heat + strike + spare),
        heat_minutes=heat + strike,
        strike_minutes=strike,
        margin_minutes=spare,
        water_temp=water,
        target_temp=target,
        assumed=assumed,
    )


def format_temp(value: float, temp_unit) -> str:
    return "{:.1f} °{}".format(value, "F" if is_fahrenheit(temp_unit) else "C")
