"""Regression tests for the worksheet shipped with the portable app."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import refit


class ReleaseTests(unittest.TestCase):
    def test_portable_app_looks_next_to_exe_even_when_started_elsewhere(self):
        with TemporaryDirectory() as folder:
            with patch.object(refit.sys, "frozen", True, create=True), patch.object(
                refit.sys, "executable", str(Path(folder) / "HWPX-Refit.exe")
            ):
                self.assertEqual(refit.examples_dir(), Path(folder).resolve() / "examples")

    def test_demo_converts_with_four_distinct_styles(self):
        lesson = refit.examples_dir() / "lesson.hwpx"
        reading = refit.examples_dir() / "reading.txt"
        warnings = []
        data, count = refit.build_result(lesson, reading, warnings=warnings)
        self.assertEqual(count, 9)
        self.assertEqual(len(warnings), 1)
        self.assertIn("본문 4문단, 문항 1문단, 선지 2문단, 해설 2문단", warnings[0])
        parts = refit.read_package(data)
        rows = refit.paragraphs(refit.xml(parts["Contents/section0.xml"]))
        self.assertEqual([refit.plain(p) for p in rows[1:]], refit.get_lines(reading))
        self.assertNotIn("Preview/PrvImage.png", parts)
        self.assertNotIn(b"{{", parts["Preview/PrvText.txt"])
        kinds = {}
        for p in rows[1:]:
            k = refit.role(refit.plain(p))
            style = refit.text_nodes(p)[0].parentNode.getAttribute("charPrIDRef")
            self.assertEqual(kinds.setdefault(k, style), style)
        self.assertEqual(len(set(kinds.values())), 4)
        with TemporaryDirectory() as d:
            out = Path(d) / "reading_refit.hwpx"
            refit.convert(lesson, reading, out)
            self.assertEqual(refit.get_lines(out)[1:], refit.get_lines(reading))
            with self.assertRaises(FileExistsError):
                refit.convert(lesson, reading, out)
