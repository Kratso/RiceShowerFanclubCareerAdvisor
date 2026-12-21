"""Extraction checks against the optional installed English game database."""
from contextlib import closing
import sqlite3
import unittest

from tools.spark_catalog import DEFAULT_MASTER, extract


@unittest.skipUnless(DEFAULT_MASTER.is_file(), "Local master.mdb unavailable")
class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with closing(sqlite3.connect(DEFAULT_MASTER.as_uri() + "?mode=ro", uri=True)) as db:
            cls.rows = {row["id"]: row for row in extract(db)}
            cls.skills = {i for i, in db.execute("SELECT id FROM skill_data")}
            cls.factors = {(k, g) for k, g in db.execute(
                "SELECT DISTINCT factor_type, factor_group_id FROM succession_factor "
                "WHERE factor_type IN (3,4)")}

    def test_complete(self):
        self.assertEqual(self.skills, {i for i in self.rows if i > 0})
        direct = [row for row in self.rows.values() if row["direct"]]
        self.assertEqual(len(direct), len(self.factors))
        self.assertEqual(self.factors, {(3, r["green"]) if r["green"] else (4, 20000 + r["spark"])
                                       for r in direct})

    def test_links(self):
        self.assertEqual(self.rows[201321]["spark"], 132)
        self.assertEqual(self.rows[201322]["style"], "Pace Chaser")
        self.assertEqual(self.rows[100101111]["spark"], 135)
        self.assertEqual(self.rows[210101]["spark"], 1009)
        self.assertEqual(self.rows[-1015]["spark"], 1015)
        self.assertEqual(self.rows[110341]["green"], 103402)
        self.assertEqual(self.rows[910341]["green"], 103402)
        self.assertIsNone(self.rows[200013]["spark"])
