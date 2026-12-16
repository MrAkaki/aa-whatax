"""Brimful/jackpot variants count as their base ore; despawn notice waits for the ledger."""

import datetime as dt
from decimal import Decimal

from allianceauth.eveonline.models import EveCorporationInfo
from django.test import TestCase
from eveuniverse.models import EveCategory, EveGroup, EveType

from whatax.core import moons
from whatax.core.despawns import despawned_ores
from whatax.models import MiningLedgerEntry, MiningStructure, MoonExtraction

_POP = dt.datetime(2026, 8, 10, 6, 0, tzinfo=dt.timezone.utc)


def _ore(type_id, name):
    cat, _ = EveCategory.objects.get_or_create(id=25, defaults={"name": "Asteroid", "published": True})
    grp, _ = EveGroup.objects.get_or_create(
        id=1884, defaults={"name": "Moon Materials", "eve_category": cat, "published": True}
    )
    return EveType.objects.create(id=type_id, name=name, eve_group=grp, volume=Decimal("10"), published=True)


class OreVariantTest(TestCase):
    def setUp(self):
        corp = EveCorporationInfo.objects.create(
            corporation_id=1, corporation_name="C", corporation_ticker="C", member_count=1
        )
        self.structure = MiningStructure.objects.create(structure_id=100, corporation=corp, name="Moon A")
        self.zeolites = _ore(45490, "Zeolites")
        self.brimful = _ore(46280, "Brimful Zeolites")
        self.sylvite = _ore(45491, "Sylvite")
        self.extraction = MoonExtraction.objects.create(
            structure=self.structure,
            extraction_start_time=_POP,
            chunk_arrival_time=_POP,
            popped_at=_POP,
            status=MoonExtraction.Status.POPPED,
        )
        self.extraction.ores.create(ore_type=self.zeolites, volume_m3=Decimal("1000"))
        self.extraction.ores.create(ore_type=self.sylvite, volume_m3=Decimal("1000"))

    def _mine(self, ore, units, date=None):
        MiningLedgerEntry.objects.create(
            structure=self.structure, character_id=1, ore_type=ore, quantity=units,
            recorded_date=date or _POP.date(), recorded_corporation_id=1,
        )

    def test_variant_maps_to_base(self):
        mapping = moons.ore_variant_map([self.zeolites.id])
        self.assertEqual(mapping[self.brimful.id], self.zeolites.id)
        self.assertNotIn(self.sylvite.id, mapping)

    def test_brimful_mining_counts_against_base_leftover(self):
        self._mine(self.zeolites, 30)  # 300 m³
        self._mine(self.brimful, 50)  # 500 m³
        left = {o.ore_type_id: v for o, v in moons.leftovers(self.extraction)}
        self.assertEqual(left[self.zeolites.id], Decimal("200"))
        self.assertEqual(left[self.sylvite.id], Decimal("1000"))

    def test_only_brimful_mined_is_not_reported_despawned(self):
        self._mine(self.brimful, 10)
        now = _POP + dt.timedelta(days=5)
        self.assertEqual({r["ore"] for r in despawned_ores(2026, 8, now)}, {"Sylvite"})

    def test_despawn_notice_waits_for_ledger_sync_past_despawn(self):
        now = _POP + dt.timedelta(hours=50)
        self.structure.last_ledger_sync = _POP + dt.timedelta(hours=47)
        self.structure.save()
        self.assertEqual(moons.unnotified_despawned_extractions(now), [])
        self.structure.last_ledger_sync = _POP + dt.timedelta(hours=49)
        self.structure.save()
        self.assertEqual(moons.unnotified_despawned_extractions(now), [self.extraction])
