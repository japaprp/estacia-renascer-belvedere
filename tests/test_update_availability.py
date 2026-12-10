"""Exercise strict and local availability updates without network or live data."""
import contextlib
import io
import json
import os
import unittest
from unittest.mock import patch

from scripts import update_availability as job


class AvailabilityModeTests(unittest.TestCase):
    def call(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = job.main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_strict_missing_or_whitespace_credentials_never_accesses_snapshots(self):
        cases = ({}, {"GOOGLE_CALENDAR_ID": "fixture-id"},
                 {"GOOGLE_CALENDAR_API_KEY": "fixture-key"},
                 {"GOOGLE_CALENDAR_ID": "  ", "GOOGLE_CALENDAR_API_KEY": "fixture-key"},
                 {"GOOGLE_CALENDAR_ID": "fixture-id", "GOOGLE_CALENDAR_API_KEY": "  "})
        for env in cases:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True), \
                    patch.object(job, "Path") as path, patch.object(job, "urlopen") as request, \
                    patch.object(job, "write_outputs") as write:
                code, stdout, stderr = self.call(["--require-remote"])
                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("snapshots unchanged", stderr)
                self.assertNotIn("fixture-", stderr)
                path.assert_not_called()
                request.assert_not_called()
                write.assert_not_called()

    def test_local_skip_retains_existing_fallback(self):
        fixture = {"updatedAt": "2000-01-01T00:00:00Z", "blockedDates": ["2000-01-01"]}
        with patch.dict(os.environ, clear=True), patch.object(job, "Path") as path, \
                patch.object(job, "urlopen") as request, patch.object(job, "write_outputs") as write:
            root = path.return_value.resolve.return_value.parents.__getitem__.return_value
            existing = root.__truediv__.return_value
            existing.exists.return_value = True
            existing.read_text.return_value = json.dumps(fixture)
            code, stdout, stderr = self.call([])
            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Regenerated availability.js", stdout)
            request.assert_not_called()
            write.assert_called_once_with(root, fixture)

    def test_strict_error_fetching_never_overwrites_snapshots(self):
        with patch.dict(os.environ, {"GOOGLE_CALENDAR_ID": "fixture-id",
                                     "GOOGLE_CALENDAR_API_KEY": "fixture-key"}, clear=True), \
                patch.object(job, "fetch_events", side_effect=RuntimeError("synthetic API error")), \
                patch.object(job, "write_outputs") as write:
            with self.assertRaisesRegex(RuntimeError, "synthetic API error"):
                self.call(["--require-remote"])
            write.assert_not_called()

    def test_strict_fetch_success_only_writes_public_snapshot(self):
        with patch.dict(os.environ, {"GOOGLE_CALENDAR_ID": "fixture-id",
                                     "GOOGLE_CALENDAR_API_KEY": "fixture-key"}, clear=True), \
                patch.object(job, "fetch_events", return_value=[]) as fetch, \
                patch.object(job, "write_outputs") as write:
            code, _, stderr = self.call(["--require-remote"])
            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            fetch.assert_called_once()
            write.assert_called_once()
            payload = write.call_args.args[1]
            self.assertEqual(payload["blockedDates"], [])
            self.assertEqual(payload["source"], "availability-snapshot")
            self.assertNotIn("fixture-", json.dumps(payload))


if __name__ == "__main__":
    unittest.main()
