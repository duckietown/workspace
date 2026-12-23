# ruff: noqa: CPY001, INP001, PT009, PT027
"""Tests for trace staging and retention in the host runner."""

import os
import sys
import time
import unittest
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import host_runner


class HostRunnerTraceTests(unittest.TestCase):
    """Verify that the queue retains live work and expires traces."""

    def setUp(self) -> None:
        """Create an isolated request queue."""
        queue = TemporaryDirectory()
        self.addCleanup(queue.cleanup)
        self.queue = Path(queue.name)

    def make_artifacts(self, request_id: str, *, expired: bool = True) -> Path:
        """Create an artifact directory with a small fake recording."""
        staging = self.queue / f"{request_id}.trace-artifacts"
        staging.mkdir()
        (staging / "recording").write_bytes(b"trace")
        if expired:
            created = time.time() - 2 * 24 * 60 * 60
            os.utime(staging, (created, created))
        return staging

    def test_prunes_only_old_inactive_request_artifacts(self) -> None:
        """Do not remove recent, queued, processing, or foreign work."""
        orphan = self.make_artifacts("0" * 32)
        heartbeat = self.queue / f"{'0' * 32}.heartbeat"
        heartbeat.touch()
        old = orphan.stat().st_mtime
        os.utime(heartbeat, (old, old))
        pending = self.make_artifacts("1" * 32)
        (self.queue / f"{'1' * 32}.request.json").touch()
        processing = self.make_artifacts("2" * 32)
        (self.queue / f"{'2' * 32}.processing.json").touch()
        recent = self.make_artifacts("3" * 32, expired=False)
        near_expiry = time.time() - 24 * 60 * 60 + 60
        os.utime(recent, (near_expiry, near_expiry))
        foreign = self.make_artifacts("not-a-request")
        collecting = self.make_artifacts("4" * 32)
        (self.queue / f"{'4' * 32}.heartbeat").touch()

        host_runner.prune_stale_trace_artifacts(self.queue)

        self.assertFalse(orphan.exists())
        for directory in (pending, processing, recent, foreign, collecting):
            with self.subTest(directory=directory.name):
                self.assertEqual(
                    (directory / "recording").read_bytes(), b"trace",
                )

    def test_pruning_does_not_follow_artifact_symlinks(self) -> None:
        """Do not delete the target of an artifact symlink."""
        target = self.make_artifacts("keep-this-directory")
        link = self.queue / f"{'5' * 32}.trace-artifacts"
        link.symlink_to(target, target_is_directory=True)

        host_runner.prune_stale_trace_artifacts(self.queue)

        self.assertTrue(link.is_symlink())
        self.assertTrue((target / "recording").is_file())

    def test_failed_recording_refreshes_retention(self) -> None:
        """Give a long, failed recording time to be recovered."""
        request_id = "6" * 32
        staging = self.make_artifacts(request_id)
        processing = self.queue / f"{request_id}.processing.json"
        processing.write_text("{}", encoding="utf-8")

        launch = (
            ["dts", "matrix", "run", "--trace"], str(self.queue), {}, False,
        )
        with (
            patch.object(
                host_runner, "parse_request_payload", return_value=launch,
            ),
            patch.object(
                host_runner, "stream_process_output", side_effect=OSError,
            ),
        ):
            host_runner.process_request_file(
                request_id, self.queue, Namespace(),
            )
        host_runner.prune_stale_trace_artifacts(self.queue)

        self.assertFalse(processing.exists())
        self.assertTrue((staging / "recording").is_file())

    def test_trace_window_is_validated_when_provided(self) -> None:
        """Validate explicit windows but let the CLI supply defaults."""
        config = Namespace(requests_dir=str(self.queue))
        with patch.object(sys, "platform", "darwin"):
            with self.assertRaisesRegex(ValueError, "cannot exceed"):
                host_runner.prepare_trace_output(
                    ["--trace", "--trace-window", "31"], config, "7" * 32,
                )
            path = host_runner.prepare_trace_output(
                ["--trace", "--trace-duration", "-1"], config, "8" * 32,
            )
        self.assertEqual(
            Path(path),
            self.queue / f"{'8' * 32}.trace-artifacts/renderer.trace",
        )
