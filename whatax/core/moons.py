"""Moon dead/pop detection."""

import datetime as dt
from decimal import Decimal

import yaml
from eveuniverse.models import EveType

from whatax import app_settings
from whatax.core.config import get_config
from whatax.core.timeutils import eve_now

# eveuniverse EveGroup ids for moon ores; the seed set for the good-ore default.
MOON_ORE_GROUP_IDS = [1884, 1920, 1921, 1922, 1923]

# Security-class banding, the single source so calc and UI agree.
HIGHSEC = "highsec"
LOWSEC = "lowsec"
NULLSEC = "nullsec"


def sec_class(security_status) -> str:
    """Band a solar-system security status: HS >= 0.5, LS 0.1-0.45, NS <= 0.0."""
    rounded = Decimal(str(security_status)).quantize(Decimal("0.1"))
    if rounded >= Decimal("0.5"):
        return HIGHSEC
    if rounded <= Decimal("0.0"):
        return NULLSEC
    return LOWSEC


def is_sec_class_excluded(system, config) -> bool:
    """True if ``system``'s security class is excluded by config; null is not excluded."""
    if system is None:
        return False
    cls = sec_class(system.security_status)
    return (
        (cls == HIGHSEC and config.exclude_highsec)
        or (cls == LOWSEC and config.exclude_lowsec)
        or (cls == NULLSEC and config.exclude_nullsec)
    )


def is_structure_excluded(structure, config) -> bool:
    """Excluded if the per-structure toggle is off OR its sec class is excluded."""
    if not structure.is_active:
        return True
    return is_sec_class_excluded(structure.eve_solar_system, config)


# EVE notification timestamps are LDAP/Windows FILETIME (100-ns ticks since 1601).
_EPOCH_DIFF = 11644473600  # seconds between 1601-01-01 and 1970-01-01


def ldap_to_datetime(value) -> dt.datetime:
    """Convert an LDAP/FILETIME integer to a whole-second UTC ``datetime``."""
    seconds = round(int(value) / 10_000_000 - _EPOCH_DIFF)
    return dt.datetime.fromtimestamp(seconds, tz=dt.timezone.utc)


def parse_extraction_started(text: str) -> dict:
    """Parse a ``MoonminingExtractionStarted`` notification body (YAML)."""
    data = yaml.safe_load(text) or {}
    ore = {int(k): Decimal(str(v)) for k, v in (data.get("oreVolumeByType") or {}).items()}
    return {
        "structure_id": data.get("structureID"),
        "moon_id": data.get("moonID"),
        "chunk_arrival_time": ldap_to_datetime(data["readyTime"]) if data.get("readyTime") else None,
        "natural_decay_time": ldap_to_datetime(data["autoTime"]) if data.get("autoTime") else None,
        "ore_volume_by_type": ore,
    }


def good_ore_ids_for(structure) -> set[int]:
    """Effective good-ore type IDs: defaults minus structure excludes plus includes."""
    from whatax.models import GoodOreDefault, StructureGoodOre

    defaults = set(GoodOreDefault.objects.values_list("ore_type_id", flat=True))
    overrides = StructureGoodOre.objects.filter(structure=structure).values_list(
        "ore_type_id", "include"
    )
    includes = {tid for tid, inc in overrides if inc}
    excludes = {tid for tid, inc in overrides if not inc}
    return (defaults - excludes) | includes


# An arrived chunk stays unfractured until a manual fracture or the auto-fracture
# (3h, up to ~3.7h with a stability rig), then the fracture notification can lag a poll.
# Bounded so a missed fracture notification can't keep a chunk "ready" forever.
FRACTURE_READY_WINDOW = dt.timedelta(hours=12)

# A fractured belt lasts 48h. Standup M-Set Moon Drilling Stability rigs extend it
# (SDE attr 2708 moonRigAsteroidDecayBonus: T1 +50% = 72h, T2 +100% = 96h).
BASE_BELT_LIFETIME = dt.timedelta(hours=48)
STABILITY_RIG_TYPE_IDS = {46325: "t1", 46326: "t2"}  # -> MiningStructure.StabilityRig
STABILITY_RIG_DECAY_BONUS_PCT = {"t1": 50, "t2": 100}
# Longest any belt can live; bounds queries that can't know each structure's rig.
MAX_BELT_LIFETIME = BASE_BELT_LIFETIME * (100 + max(STABILITY_RIG_DECAY_BONUS_PCT.values())) / 100


def _pop_anchor(extraction) -> dt.datetime:
    return extraction.popped_at or extraction.natural_decay_time or extraction.chunk_arrival_time


def mining_window(extraction) -> tuple[dt.date, dt.date]:
    """Inclusive ledger-date range in which this extraction's belt could have been mined."""
    anchor = _pop_anchor(extraction)
    if app_settings.WHATAX_DEAD_COUNT_FROM_POP:
        lead = dt.timedelta(hours=app_settings.WHATAX_DEAD_POP_LEAD_HOURS)
        start = (anchor - lead).date()
    else:
        start = min(extraction.chunk_arrival_time.date(), anchor.date())
    # Ledger rows are date-granular, so the window runs through the despawn day.
    return start, despawn_time(extraction).date()


def despawn_time(extraction) -> dt.datetime:
    """When the popped belt expires (pop + the structure's belt lifetime, 48-96h)."""
    return _pop_anchor(extraction) + extraction.structure.belt_lifetime


def live_extractions(now: dt.datetime | None = None, statuses=None):
    """Extractions (default: popped) whose belt can still be mined (or only just despawned)."""
    from django.db.models import Q

    from whatax.models import MoonExtraction

    now = now or eve_now()
    # Bounded by the longest rigged lifetime; per-belt despawn checks use despawn_time().
    cutoff = now - MAX_BELT_LIFETIME - dt.timedelta(days=1)
    statuses = statuses or (MoonExtraction.Status.POPPED,)
    return MoonExtraction.objects.select_related("structure").filter(status__in=statuses).filter(
        Q(popped_at__gte=cutoff)
        | Q(popped_at__isnull=True, natural_decay_time__gte=cutoff)
        | Q(popped_at__isnull=True, natural_decay_time__isnull=True, chunk_arrival_time__gte=cutoff)
    )


# "Jackpot" moon ores (dogma meta level 5): Glistening, Shimmering, Twinkling, Glowing and
# Shining variants of the R4-R64 ores, type IDs 46281-46319 (odd), +100% reprocessing yield.
# Extraction/fracture notifications only list the base ores, so a jackpot is only visible
# once someone mines it (mining ledger).
JACKPOT_ORE_TYPE_IDS = frozenset(range(46281, 46320, 2))


def jackpot_mined(extraction) -> dict[int, int]:
    """Units of jackpot ore mined from this belt so far, by type (empty = not seen/no jackpot)."""
    from django.db.models import Sum

    from whatax.models import MiningLedgerEntry

    window_start, window_end = mining_window(extraction)
    rows = (
        MiningLedgerEntry.objects.filter(
            structure=extraction.structure,
            ore_type_id__in=JACKPOT_ORE_TYPE_IDS,
            quantity__gt=0,
            recorded_date__gte=window_start,
            recorded_date__lte=window_end,
        )
        .values("ore_type_id")
        .annotate(units=Sum("quantity"))
    )
    return {r["ore_type_id"]: r["units"] for r in rows}


def ore_variant_map(ore_type_ids) -> dict[int, int]:
    """Map each given moon ore and its fractured variants to the given ore's type ID.

    Notifications list only base ores, but a fractured belt also spawns variants
    (e.g. "Brimful Zeolites", jackpot "Glistening Zeolites") that the mining ledger
    records under their own type IDs. A variant's name is the base name with a prefix.
    """
    ids = set(ore_type_ids)
    mapping = {tid: tid for tid in ids}
    bases = {t.name: t.id for t in EveType.objects.filter(id__in=ids)}
    if not bases:
        return mapping
    for variant_id, name in EveType.objects.filter(
        eve_group_id__in=MOON_ORE_GROUP_IDS
    ).exclude(id__in=ids).values_list("id", "name"):
        base_id = next((bid for bname, bid in bases.items() if name.endswith(f" {bname}")), None)
        if base_id is not None:
            mapping[variant_id] = base_id
    return mapping


def mined_by_ore(extraction, ore_type_ids) -> dict[int, Decimal]:
    """m³ mined per ore type within the belt's lifetime, its variants folded into it."""
    from whatax.models import MiningLedgerEntry

    window_start, window_end = mining_window(extraction)
    to_base = ore_variant_map(ore_type_ids)
    volumes = {
        t.id: Decimal(str(t.volume or 0)) for t in EveType.objects.filter(id__in=to_base)
    }
    rows = MiningLedgerEntry.objects.filter(
        structure=extraction.structure,
        ore_type_id__in=to_base,
        recorded_date__gte=window_start,
        recorded_date__lte=window_end,
    )
    mined: dict[int, Decimal] = {}
    for r in rows:
        base_id = to_base[r.ore_type_id]
        mined[base_id] = mined.get(base_id, Decimal("0")) + (
            Decimal(r.quantity) * volumes.get(r.ore_type_id, Decimal("0"))
        )
    return mined


def leftovers(extraction) -> list[tuple]:
    """(ExtractionOre, m³ left) for each composition ore with ore left, largest first."""
    ores = list(extraction.ores.select_related("ore_type"))
    mined = mined_by_ore(extraction, [o.ore_type_id for o in ores])
    left = [(o, Decimal(str(o.volume_m3)) - mined.get(o.ore_type_id, Decimal("0"))) for o in ores]
    return sorted(((o, v) for o, v in left if v > 0), key=lambda x: x[1], reverse=True)


def unnotified_despawned_extractions(now: dt.datetime | None = None):
    """Popped belts that despawned within the last day and haven't had a despawn notice.

    Held until the structure's ledger has synced past the despawn, so the left-overs
    include the last mining before the belt expired.
    """
    now = now or eve_now()
    recent = now - dt.timedelta(days=1)
    result = []
    for e in live_extractions(now).filter(notified_despawn_at__isnull=True):
        despawn = despawn_time(e)
        synced = e.structure.last_ledger_sync
        if recent <= despawn <= now and synced is not None and synced >= despawn:
            result.append(e)
    return result


def unnotified_dead_extractions(now: dt.datetime | None = None):
    """Recently-dead extractions whose dead webhook never went out."""
    from whatax.models import MoonExtraction

    now = now or eve_now()
    return MoonExtraction.objects.filter(
        status=MoonExtraction.Status.DEAD,
        notified_dead_at__isnull=True,
        dead_at__gte=now - MAX_BELT_LIFETIME,
    )


def recompute_dead(extraction, threshold: Decimal | None = None) -> bool:
    """Recompute the dead-% and flip to ``dead`` past the threshold."""
    from whatax.models import MoonExtraction

    threshold = threshold if threshold is not None else get_config().dead_threshold

    good_ore_ids = good_ore_ids_for(extraction.structure)
    ores = list(extraction.ores.all())

    # Denominator: good-ore volume in the composition snapshot; refresh per-ore flags.
    total = Decimal("0")
    for ore in ores:
        is_good = ore.ore_type_id in good_ore_ids
        if ore.is_good_ore != is_good:
            ore.is_good_ore = is_good
            ore.save(update_fields=["is_good_ore"])
        if is_good:
            total += Decimal(str(ore.volume_m3 or 0))

    if total <= 0:
        # Composition unknown or no good ore; never fabricate a denominator.
        if extraction.total_good_ore_m3 is not None:
            extraction.total_good_ore_m3 = None
            extraction.save(update_fields=["total_good_ore_m3"])
        return False

    extraction.total_good_ore_m3 = total

    # Numerator: the chunk's good ores (variants folded in, to match the denominator)
    # mined within this belt's lifetime only; later mining belongs to later extractions.
    good_in_chunk = [o.ore_type_id for o in ores if o.ore_type_id in good_ore_ids]
    mined = sum(mined_by_ore(extraction, good_in_chunk).values(), Decimal("0"))
    extraction.mined_good_ore_m3 = mined

    crossed = False
    if extraction.status != MoonExtraction.Status.DEAD and mined / total >= threshold:
        extraction.status = MoonExtraction.Status.DEAD
        extraction.dead_at = eve_now()
        crossed = True
    extraction.save(
        update_fields=["mined_good_ore_m3", "total_good_ore_m3", "status", "dead_at"]
    )
    return crossed
