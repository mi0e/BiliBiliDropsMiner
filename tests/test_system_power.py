from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bilibili_drops_miner.gui_parts import system_power


def _completed(returncode: int, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class ScheduleShutdownTests(unittest.TestCase):
    def test_schedules_shutdown_with_delay_on_windows(self) -> None:
        with (
            patch.object(system_power.sys, "platform", "win32"),
            patch.object(
                system_power.subprocess,
                "run",
                return_value=_completed(0),
            ) as run,
        ):
            result = system_power.schedule_shutdown(30)

        self.assertTrue(result)
        args = run.call_args.args[0]
        self.assertEqual(args[:4], ["shutdown", "/s", "/t", "30"])
        self.assertIn("/c", args)
        self.assertEqual(run.call_args.kwargs["timeout"], 15)

    def test_negative_delay_is_clamped_to_zero(self) -> None:
        with (
            patch.object(system_power.sys, "platform", "win32"),
            patch.object(
                system_power.subprocess,
                "run",
                return_value=_completed(0),
            ) as run,
        ):
            system_power.schedule_shutdown(-5)

        self.assertEqual(run.call_args.args[0][:4], ["shutdown", "/s", "/t", "0"])

    def test_non_zero_returncode_reports_failure(self) -> None:
        with (
            patch.object(system_power.sys, "platform", "win32"),
            patch.object(
                system_power.subprocess,
                "run",
                return_value=_completed(1, stderr="access denied"),
            ),
        ):
            self.assertFalse(system_power.schedule_shutdown(60))

    def test_os_error_reports_failure(self) -> None:
        with (
            patch.object(system_power.sys, "platform", "win32"),
            patch.object(
                system_power.subprocess,
                "run",
                side_effect=OSError("shutdown missing"),
            ),
        ):
            self.assertFalse(system_power.schedule_shutdown(60))

    def test_non_windows_does_not_run_command(self) -> None:
        with (
            patch.object(system_power.sys, "platform", "linux"),
            patch.object(system_power.subprocess, "run") as run,
        ):
            self.assertFalse(system_power.schedule_shutdown(60))
            self.assertFalse(system_power.cancel_shutdown())

        run.assert_not_called()


class CancelShutdownTests(unittest.TestCase):
    def test_cancel_shutdown_uses_shutdown_abort(self) -> None:
        with (
            patch.object(system_power.sys, "platform", "win32"),
            patch.object(
                system_power.subprocess,
                "run",
                return_value=_completed(0),
            ) as run,
        ):
            result = system_power.cancel_shutdown()

        self.assertTrue(result)
        self.assertEqual(run.call_args.args[0], ["shutdown", "/a"])


if __name__ == "__main__":
    unittest.main()
