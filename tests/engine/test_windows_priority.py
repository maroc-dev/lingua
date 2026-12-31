"""Read the effective scheduler state back from Windows in a disposable process."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import threading
import unittest
from unittest import mock

from voxgo.runtime import priority


class ModelThreadTests(unittest.TestCase):
    """Which threads get what others leave free. The three calls to Windows are replaced."""

    def setUp(self):
        self.set, self.ids = {}, {1, 2}
        fakes = {"_thread_ids": lambda: set(self.ids), "_open_thread": lambda number: number, "_model_threads": [],
                 "_this_thread": lambda: "here", "_set_thread": self.set.__setitem__}
        patches = [mock.patch.object(priority, name, fake) for name, fake in fakes.items()]
        [patch.start() for patch in patches]
        [self.addCleanup(patch.stop) for patch in patches]
        self.addCleanup(priority.let_game_first, True)

    def test_only_the_threads_a_library_starts_are_lowered_and_a_change_applies_at_once(self):
        with priority.model_threads():
            self.ids |= {3, 4, threading.get_native_id()}
        self.assertEqual(self.set, {3: True, 4: True})
        priority.let_game_first(False)
        self.assertEqual(self.set, {3: False, 4: False})
        with priority.when_free():
            self.assertNotIn("here", self.set)

    def test_a_calculation_gives_the_thread_its_priority_back_also_after_an_error(self):
        with self.assertRaises(ValueError), priority.when_free():
            self.assertIs(self.set["here"], True)
            raise ValueError
        self.assertIs(self.set["here"], False)


@unittest.skipUnless(os.name == "nt", "requires the Windows scheduler")
class WindowsPriorityTests(unittest.TestCase):
    def test_game_friendly_process_and_thread_priorities_take_effect(self):
        program = textwrap.dedent("""
            import ctypes
            from ctypes import wintypes
            from voxgo.runtime.priority import (
                BELOW_NORMAL_PRIORITY_CLASS, THREAD_PRIORITY_BELOW_NORMAL, THREAD_PRIORITY_LOWEST,
                apply_game_friendly_process_priority, apply_game_friendly_thread_priority,
            )
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.GetCurrentProcess.restype = kernel.GetCurrentThread.restype = wintypes.HANDLE
            kernel.GetPriorityClass.argtypes = kernel.GetThreadPriority.argtypes = (wintypes.HANDLE,)
            kernel.GetPriorityClass.restype = wintypes.DWORD
            kernel.GetThreadPriority.restype = ctypes.c_int
            assert apply_game_friendly_process_priority()
            assert kernel.GetPriorityClass(kernel.GetCurrentProcess()) == BELOW_NORMAL_PRIORITY_CLASS
            for lowest, expected in ((False, THREAD_PRIORITY_BELOW_NORMAL), (True, THREAD_PRIORITY_LOWEST)):
                assert apply_game_friendly_thread_priority("test-worker", lowest=lowest)
                assert kernel.GetThreadPriority(kernel.GetCurrentThread()) == expected
        """)
        result = subprocess.run([sys.executable, "-B", "-c", program], capture_output=True,
                                cwd=Path(__file__).resolve().parents[2], timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

    def test_the_threads_of_the_translator_really_wait_for_a_game_and_come_back(self):
        program = textwrap.dedent("""
            import ctypes, threading
            from ctypes import wintypes
            from voxgo.runtime import priority
            kernel = priority._kernel32
            kernel.GetThreadPriority.argtypes = (wintypes.HANDLE,)
            kernel.CreateThread.restype = wintypes.HANDLE
            kernel.CreateThread.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
                                            wintypes.DWORD, ctypes.c_void_p)
            with priority.model_threads():  # one that no Python knows, like those of the libraries
                handle = kernel.CreateThread(None, 0, ctypes.cast(kernel.Sleep, ctypes.c_void_p), 20000, 0, None)
            assert kernel.GetThreadPriority(handle) == priority.THREAD_PRIORITY_IDLE
            priority.let_game_first(False)
            assert kernel.GetThreadPriority(handle) == 0
            priority.let_game_first(True)
            assert kernel.GetThreadPriority(handle) == priority.THREAD_PRIORITY_IDLE
            with priority.when_free():
                assert kernel.GetThreadPriority(wintypes.HANDLE(-2)) == priority.THREAD_PRIORITY_IDLE
            assert kernel.GetThreadPriority(wintypes.HANDLE(-2)) == 0
        """)
        result = subprocess.run([sys.executable, "-B", "-c", program], capture_output=True,
                                cwd=Path(__file__).resolve().parents[2], timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
