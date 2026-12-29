import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from endpoint import read_reports as reports


class Reader(unittest.TestCase):
    @patch.object(reports, "read")
    def test_lists_new_only_and_recovers_from_failure(self, read):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as out:
            state = Path(tmp, "seen")
            first = {"Path": "ABCDEF123456.json", "ModTime": "2026-01-01"}
            read.return_value = [first, {"Path": "other.json"}]
            reports.list_new(state)
            reports.list_new(state)
            read.side_effect = OSError()
            self.assertRaises(OSError, reports.list_new, state)
            read.side_effect = None
            read.return_value = [first, {"Path": "BBBBBBBBBBBB.json", "ModTime": "2026-01-01"}]
            reports.list_new(state)
            self.assertEqual(out.getvalue().splitlines(), ["2026-01-01 ABCDEF123456", "2026-01-01 BBBBBBBBBBBB"])

    @patch.object(reports, "read")
    def test_only_one_number_and_safe_terminal_output(self, read):
        self.assertRaises(ValueError, reports.show, "../other")
        read.assert_not_called()
        read.return_value = {"number": "ABCDEF123456", "message": "דוגמה\x1b\n", "ignored": "hidden"}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            reports.show("ABCDEF123456")
        read.assert_called_once_with("cat", "--count", "32768", name="ABCDEF123456.json")
        self.assertIn("דוגמה", out.getvalue())
        self.assertNotIn("\x1b", out.getvalue())
        self.assertNotIn("hidden", out.getvalue())

    @patch.dict(reports.os.environ, {"HEOCR_REPORT_ROOT": "example:bucket"})
    @patch.object(subprocess, "run")
    def test_paths_in_the_dedicated_bucket(self, run):
        run.return_value.stdout = b"[]"
        reports.read("lsjson")
        self.assertEqual(run.call_args.args[0][2], "example:bucket/v1/")
        reports.read("cat", name="ABCDEF123456.json")
        self.assertEqual(run.call_args.args[0][2], "example:bucket/v1/ABCDEF123456.json")

    @patch.object(reports.sys, "argv", ["reports", "--show", "ABCDEF123456"])
    @patch.dict(reports.os.environ, {"HEOCR_REPORT_ROOT": "example:bucket"})
    @patch.object(subprocess, "run", side_effect=OSError("private diagnostic"))
    def test_remote_errors_are_not_printed(self, run):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(reports.main(), 1)
        self.assertNotIn("private diagnostic", err.getvalue())
        self.assertIs(run.call_args.kwargs["stderr"], subprocess.DEVNULL)
