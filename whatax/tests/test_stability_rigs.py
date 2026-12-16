"""Moon Drilling Stability rigs: belt lifetime per structure, and rig detection from assets."""

import datetime as dt
from unittest import mock

from allianceauth.eveonline.models import EveCorporationInfo
from django.test import TestCase

from whatax import tasks
from whatax.core import moons
from whatax.models import MiningStructure, MoonExtraction

_POP = dt.datetime(2026, 8, 10, 6, 0, tzinfo=dt.timezone.utc)
Rig = MiningStructure.StabilityRig


def _asset(type_id, location_id, location_flag):
    """Stand-in for an ESI corp-assets row."""
    row = mock.Mock()
    row.type_id = type_id
    row.location_id = location_id
    row.location_flag = location_flag
    return row


class BeltLifetimeTest(TestCase):
    def setUp(self):
        corp = EveCorporationInfo.objects.create(
            corporation_id=1, corporation_name="C", corporation_ticker="C", member_count=1
        )
        self.structure = MiningStructure.objects.create(structure_id=100, corporation=corp, name="Moon A")
        self.extraction = MoonExtraction.objects.create(
            structure=self.structure,
            extraction_start_time=_POP,
            chunk_arrival_time=_POP,
            popped_at=_POP,
            status=MoonExtraction.Status.POPPED,
        )

    def _set(self, detected="", override=""):
        self.structure.detected_stability_rig = detected
        self.structure.stability_rig_override = override
        self.structure.save()
        self.extraction.refresh_from_db()

    def test_unrigged_belt_lasts_48h(self):
        self.assertEqual(moons.despawn_time(self.extraction), _POP + dt.timedelta(hours=48))

    def test_t1_rig_lasts_72h_and_t2_96h(self):
        self._set(detected=Rig.T1)
        self.assertEqual(moons.despawn_time(self.extraction), _POP + dt.timedelta(hours=72))
        self._set(detected=Rig.T2)
        self.assertEqual(moons.despawn_time(self.extraction), _POP + dt.timedelta(hours=96))

    def test_override_beats_detection(self):
        self._set(detected=Rig.T2, override=Rig.NONE)
        self.assertEqual(self.structure.belt_lifetime, dt.timedelta(hours=48))

    def test_mining_window_runs_through_rigged_despawn_day(self):
        self._set(detected=Rig.T2)
        _, end = moons.mining_window(self.extraction)
        self.assertEqual(end, (_POP + dt.timedelta(hours=96)).date())

    def test_rigged_belt_stays_live_past_48h(self):
        self._set(detected=Rig.T2)
        now = _POP + dt.timedelta(hours=80)
        self.assertIn(self.extraction, list(moons.live_extractions(now)))
        self.assertEqual(moons.unnotified_despawned_extractions(now), [])


class SyncStructureRigsTest(TestCase):
    def setUp(self):
        corp = EveCorporationInfo.objects.create(
            corporation_id=1, corporation_name="C", corporation_ticker="C", member_count=1
        )
        self.rigged = MiningStructure.objects.create(structure_id=100, corporation=corp, name="A")
        self.plain = MiningStructure.objects.create(structure_id=200, corporation=corp, name="B")

    def _run(self, rows):
        op = mock.Mock()
        op.results.return_value = rows
        assets = tasks.providers.esi.client.Assets
        with mock.patch.object(tasks, "_enabled", return_value=True), mock.patch.object(
            tasks, "_corps_with_token", return_value=[1]
        ), mock.patch.object(tasks, "_corp_token", return_value=mock.Mock()), mock.patch.object(
            assets, "GetCorporationsCorporationIdAssets", return_value=op
        ):
            tasks.sync_structure_rigs()
        self.rigged.refresh_from_db()
        self.plain.refresh_from_db()
        return op

    def test_detects_fitted_rig_and_marks_others_none(self):
        op = self._run([_asset(46326, 100, "RigSlot1")])
        op.results.assert_called_once_with(force_refresh=True)
        self.assertEqual(self.rigged.detected_stability_rig, Rig.T2)
        self.assertEqual(self.plain.detected_stability_rig, Rig.NONE)
        self.assertIsNotNone(self.plain.rigs_synced_at)

    def test_ignores_rig_sitting_in_a_hangar(self):
        self._run([_asset(46325, 100, "CorpSAG1")])
        self.assertEqual(self.rigged.detected_stability_rig, Rig.NONE)
