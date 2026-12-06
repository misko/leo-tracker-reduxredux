"""Replay one complete sequence and independently check the location prior."""
import csv
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np


ROOT = Path(__file__).resolve().parents[1] / "20261206-multisat-receiver"
sys.path.insert(0, str(ROOT / "box50/student"))
from study import load, run_case
from boxgeo import distance_km, forward


class ReceiverBoxTests(unittest.TestCase):
    def test_boxes_contain_the_same_hidden_sites_at_all_epochs(self):
        with np.load(ROOT / "box50/boxes.npz") as boxes, np.load(ROOT / "sky/sequences.npz") as sky:
            east = boxes["truth_east_km"]
            north = boxes["truth_north_km"]
            self.assertEqual(east.shape, (8, 256))
            self.assertTrue(np.all(np.maximum(np.abs(east), np.abs(north)) < 25))
            latitude, longitude = forward(boxes["center_lat"], boxes["center_lon"], east, north)
            discrepancy = distance_km(latitude, longitude, sky["true_site_lat_deg"], sky["true_site_lon_deg"])
            self.assertLess(float(discrepancy.max()), 1e-6)
            self.assertAlmostEqual(float(np.median(np.hypot(east, north))), 20.0358863, places=6)

    def test_joint_clock_replay_matches_published_sequence(self):
        directory = ROOT / "box50/student"
        options = SimpleNamespace(**json.loads((directory / "estimates.json").read_text())["options"])
        options.save_example = False
        repeat, case = 3, 41
        with np.load(ROOT / "box50/boxes.npz") as boxes:
            results = run_case((repeat, case), {repeat: load(repeat)}, boxes, options)
        with (directory / "estimates.csv").open() as stream:
            saved = [r for r in csv.DictReader(stream)
                     if int(r["repeat"]) == repeat and int(r["case"]) == case]
        self.assertEqual([r["n"] for r in results], [1, 2, 4, 8, 16])
        for actual, expected in zip(results, saved, strict=True):
            for field in ("estimate_east_km", "estimate_north_km", "error_km", "area90_km2"):
                self.assertAlmostEqual(actual[field], float(expected[field]), places=5)
            self.assertEqual(actual["covered90"], int(expected["covered90"]))
