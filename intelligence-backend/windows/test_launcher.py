"""Run from this folder using 'python -B -m unittest' without Windows or services."""

import unittest
from unittest.mock import patch

import launcher


def process(role, pid, parent=0, owned=True):
    return {"role": role, "pid": pid, "parent": parent, "owned": owned}


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {
            "processes": [
                process("http", 10),
                process("http", 11, parent=10, owned=False),
                process("worker", 20),
                process("dashboard", 30),
            ],
            "listeners": [
                {"port": 8001, "pid": 11, "address": "127.0.0.1"},
                {"port": 3000, "pid": 30, "address": "127.0.0.1"},
            ],
        }
        self.saved = {"worker": 20, "http": 10, "dashboard": 30}

    def test_existing_venv_processes_are_not_restarted(self):
        running = launcher.classify(self.snapshot, self.saved)
        self.assertEqual(running, self.saved)
        with (
            patch.object(launcher, "inspect", return_value=running),
            patch.object(launcher.subprocess, "Popen") as spawn,
        ):
            launcher.start_missing(None, None, running)
            spawn.assert_not_called()

    def test_stale_pid_files_do_not_block_reboot(self):
        self.assertEqual(
            launcher.classify({"processes": [], "listeners": []}, self.saved), {}
        )

    def test_second_worker_is_refused(self):
        self.snapshot["processes"].append(process("worker", 21))
        with self.assertRaisesRegex(RuntimeError, "Multiple worker"):
            launcher.classify(self.snapshot, self.saved)

    def test_unrecognized_worker_is_refused(self):
        self.saved["worker"] = 12345
        with self.assertRaisesRegex(RuntimeError, "Unrecognized worker"):
            launcher.classify(self.snapshot, self.saved)

    def test_wrong_interpreter_is_refused(self):
        self.snapshot["processes"][2]["owned"] = False
        with self.assertRaisesRegex(RuntimeError, "Unrecognized worker"):
            launcher.classify(self.snapshot, self.saved)

    def test_conflict_or_exposed_listener_is_refused(self):
        for change in ({"pid": 9999}, {"address": "0.0.0.0"}, {"address": "::"}):
            with self.subTest(change=change):
                first, second = self.snapshot["listeners"]
                snapshot = {
                    **self.snapshot,
                    "listeners": [dict(first, **change), second],
                }
                with self.assertRaisesRegex(RuntimeError, "Port 8001"):
                    launcher.classify(snapshot, self.saved)

    def test_unmanaged_port_is_refused_even_after_reboot(self):
        self.snapshot["processes"] = []
        with self.assertRaisesRegex(RuntimeError, "Port 3000"):
            launcher.classify(self.snapshot, {})
