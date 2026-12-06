"""config.yaml upgrades on start (gm/configupdate.py)."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from gm import configupdate as cu

OLD = "# old\nbuild: medium\nweights:\n  hint: 15\n  race_base: 30\nplan: [1, 2, 3]\ngone: 1\n"
NEW = "# new\nbuild: medium\nweights:\n  hint: 15\n  race_base: 30\n  bond: 7\nplan: [1, 2]\nbond: {per: 7}\n"


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.shipped = self.tmp / "config.yaml"
        self.mine = self.home / "config.yaml"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ship(self, text):
        self.shipped.write_text(text, encoding="utf-8")

    def test_first_start_copies(self):
        self.ship(NEW)
        self.assertIn("copied", cu.upgrade(self.shipped, self.home))
        self.assertEqual(self.mine.read_text(encoding="utf-8"), NEW)
        self.assertEqual(cu.upgrade(self.shipped, self.home), "")          # nothing new next time

    def test_untouched_file_is_replaced_with_comments(self):
        self.ship(OLD)
        cu.upgrade(self.shipped, self.home)
        self.ship(NEW)
        self.assertIn("updated", cu.upgrade(self.shipped, self.home))
        self.assertEqual(self.mine.read_text(encoding="utf-8"), NEW)

    def test_edits_are_kept_and_the_rest_updated(self):
        self.ship(OLD)
        cu.upgrade(self.shipped, self.home)
        self.mine.write_text(OLD.replace("hint: 15", "hint: 25") + "mine: true\n", encoding="utf-8")
        self.ship(NEW)
        self.assertIn("your edits kept", cu.upgrade(self.shipped, self.home))
        got = yaml.safe_load(self.mine.read_text(encoding="utf-8"))
        self.assertEqual(got["weights"], {"hint": 25, "race_base": 30, "bond": 7})
        self.assertEqual(got["plan"], [1, 2])                # untouched list follows the update
        self.assertEqual(got["bond"], {"per": 7})            # new section
        self.assertNotIn("gone", got)                        # removed upstream, never edited
        self.assertTrue(got["mine"])                         # the user's own key
        self.assertIn("hint: 25", (self.home / cu.BACKUP).read_text(encoding="utf-8"))
        self.assertEqual((self.home / cu.BASE).read_text(encoding="utf-8"), NEW)

    def test_install_from_before_the_stamp_is_replaced_with_a_backup(self):
        self.mine.write_text(OLD, encoding="utf-8")
        self.ship(NEW)
        self.assertIn("replaced", cu.upgrade(self.shipped, self.home))
        self.assertEqual(self.mine.read_text(encoding="utf-8"), NEW)
        self.assertEqual((self.home / cu.OLD_BACKUP).read_text(encoding="utf-8"), OLD)

    def test_line_endings_and_bom_dont_count_as_edits(self):
        self.ship(OLD)
        cu.upgrade(self.shipped, self.home)
        self.mine.write_bytes(b"\xef\xbb\xbf" + OLD.replace("\n", "\r\n").encode())
        self.ship(NEW)
        self.assertIn("updated", cu.upgrade(self.shipped, self.home))


if __name__ == "__main__":
    unittest.main()
