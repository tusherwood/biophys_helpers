"""Reanalysis in the new-analysis-dir step: erasing the copy destinations before
copying, its safety checks, and the Replace flow of the Tk panel."""
import queue
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import new_analysis_dir as nad  # noqa: E402


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class TmpDirs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.raw = self.tmp / 'raw' / 'exp1'
        _write(self.raw / '20260101_compiled' / 'new.txt', 'new')
        _write(self.raw / '20260101_gating_summary' / 'g.txt', 'new gating')
        self.code, self.data = self.tmp / 'code', self.tmp / 'data_analysis'
        for attr, val in (('BIOPHYS_CODE_DIR', self.code), ('DATA_ANALYSIS_DIR', self.data)):
            p = mock.patch.object(nad, attr, val)
            p.start()
            self.addCleanup(p.stop)


class EraseTests(TmpDirs):
    def test_check_erasable_accepts_only_folders_of_an_analysis_dir(self):
        d = self.data / 'exp1'
        (d / 'data').mkdir(parents=True)
        nad.check_erasable(d / 'data', d)                       # fine
        with self.assertRaises(ValueError):
            nad.check_erasable(d, d)                            # the analysis dir itself
        with self.assertRaises(ValueError):
            nad.check_erasable(self.tmp, d)                     # somewhere else
        with self.assertRaises(ValueError):
            nad.check_erasable(d / 'data', self.tmp)            # data_dir not in DATA_ANALYSIS_DIR

    def test_copy_trees_erases_then_copies(self):
        dest = self.data / 'exp1' / 'data'
        _write(dest / 'old.txt', 'old')
        _write(dest / 'sub' / 'old2.txt', 'old2')
        msgs = queue.Queue()
        nad.copy_trees([(self.raw / '20260101_compiled', dest)], msgs, threading.Event(),
                       erase=[dest])
        kinds = []
        while not msgs.empty():
            kinds.append(msgs.get()[0])
        self.assertEqual(kinds[0], 'erasing')
        self.assertEqual(kinds[-1], 'done')
        self.assertEqual(sorted(p.name for p in dest.rglob('*') if p.is_file()), ['new.txt'])

    def test_copy_trees_without_erase_still_refuses_to_overwrite(self):
        dest = self.data / 'exp1' / 'data'
        _write(dest / 'new.txt', 'old')
        msgs = queue.Queue()
        nad.copy_trees([(self.raw / '20260101_compiled', dest)], msgs, threading.Event())
        last = None
        while not msgs.empty():
            last = msgs.get()
        self.assertEqual(last[0], 'error')
        self.assertEqual((dest / 'new.txt').read_text(), 'old')


class PanelReplaceTests(TmpDirs):
    def setUp(self):
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f'no display: {e}')
        self.addCleanup(self.root.destroy)
        self.var = tk.StringVar(value=str(self.raw))
        self.panel = nad.build_embedded_page(self.root, raw_dir_var=self.var,
                                             on_close=lambda: None)
        self.panel.pack()
        self.root.update()
        # an earlier analysis: old data, old gating, user code and a figure
        a = self.data / 'exp1'
        _write(a / 'data' / 'old.txt', 'old')
        _write(a / 'gating' / 'old_g.txt', 'old')
        _write(a / 'fig' / 'plot.png', 'fig')
        _write(self.code / 'exp1' / 'analysis.py', 'print(1)')

    def wait_copy(self):
        """Run the Tk loop until the copy worker is done and its 100 ms poll has
        seen the result (which re-enables the GC tk_gc paused)."""
        import gc
        deadline = time.time() + 10
        while time.time() < deadline:
            self.root.update()
            if not self.panel.is_busy() and gc.isenabled():
                return
            time.sleep(0.02)
        self.fail('copy did not finish')

    def test_create_refuses_existing_dirs_without_replace(self):
        with mock.patch.object(nad.messagebox, 'showerror') as err:
            self.panel.create(self.raw)
        self.assertTrue(err.called)
        self.assertIsNone(self.panel.data_dir)

    def test_replace_erases_copy_destinations_only(self):
        self.panel.replace_var.set(True)
        self.panel.create(self.raw)
        self.assertTrue(self.panel.reused)
        with mock.patch.object(nad.messagebox, 'askyesno', return_value=True) as ask:
            self.panel.start_copy()
            self.wait_copy()
        self.assertTrue(ask.called)
        a = self.data / 'exp1'
        self.assertEqual(sorted(p.name for p in (a / 'data').rglob('*') if p.is_file()), ['new.txt'])
        self.assertEqual(sorted(p.name for p in (a / 'gating').rglob('*') if p.is_file()), ['g.txt'])
        self.assertTrue((a / 'fig' / 'plot.png').is_file())          # kept
        self.assertTrue((self.code / 'exp1' / 'analysis.py').is_file())  # kept
        self.assertEqual(len(self.panel.erased), 2)

    def test_declining_the_confirmation_erases_nothing(self):
        self.panel.replace_var.set(True)
        self.panel.create(self.raw)
        with mock.patch.object(nad.messagebox, 'askyesno', return_value=False):
            self.panel.start_copy()
            self.wait_copy()
        a = self.data / 'exp1'
        self.assertTrue((a / 'data' / 'old.txt').is_file())
        self.assertTrue((a / 'gating' / 'old_g.txt').is_file())
        self.assertFalse(self.panel.is_busy())


if __name__ == '__main__':
    unittest.main()
