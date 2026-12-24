"""Saving through a temporary file beside the target."""

import os
import pathlib
import stat
import sys
import tempfile
import unittest

from cutline import files


class TestReplacing(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    @unittest.skipIf(sys.platform == "win32", "POSIX permissions")
    def test_saved_files_follow_the_umask_and_private_ones_do_not(self):
        shared = files.write(self.folder / "design.studio3", b"data")
        private = files.write(self.folder / "settings.json", "{}", private=True)
        self.assertEqual(stat.S_IMODE(shared.stat().st_mode), 0o666 & ~files._UMASK)
        self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o600)

    def test_a_failed_save_keeps_the_old_file_and_leaves_nothing_behind(self):
        target = self.folder / "design.json"
        target.write_text("old")
        with self.assertRaises(ValueError), files.replacing(target) as temporary:
            temporary.write_text("new")
            raise ValueError("check failed")
        self.assertEqual(target.read_text(), "old")
        self.assertEqual(os.listdir(self.folder), ["design.json"])

    @unittest.skipIf(sys.platform == "win32", "symbolic links need rights on Windows")
    def test_saving_through_a_link_updates_the_linked_file(self):
        (self.folder / "real.json").write_text("old")
        link = self.folder / "link.json"
        link.symlink_to("real.json")
        files.write(link, "new")
        self.assertTrue(link.is_symlink())
        self.assertEqual((self.folder / "real.json").read_text(), "new")

    @unittest.skipIf(sys.platform == "win32", "Windows limits the whole path")
    def test_a_name_near_the_length_limit_can_be_saved(self):
        target = self.folder / ("n" * 245 + ".json")
        files.write(target, "data")
        self.assertEqual(target.read_text(), "data")


class TestParseJson(unittest.TestCase):
    def test_deep_nesting_is_a_value_error(self):
        self.assertEqual(files.parse_json(b'{"a": [1]}'), {"a": [1]})
        with self.assertRaisesRegex(ValueError, "nested too deeply"):
            files.parse_json("[" * 200_000)


if __name__ == "__main__":
    unittest.main()
