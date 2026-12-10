"""Sample-list selection in the gating step: click toggling and shift-click
range selection. Drives a real Tk widget with synthetic events."""
import sys
import tkinter as tk
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gate_experiments_inplace as gei  # noqa: E402

SHIFT = 0x0001


def _table(seed):
    rng = np.random.default_rng(seed)
    n = 50
    return pd.DataFrame({c: rng.normal(size=n) for c in gei.MASS_GATE_COLUMNS})


class ListSelectionTests(unittest.TestCase):
    N = 6

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f'no display: {e}')
        self.addCleanup(self.root.destroy)
        names = [f's{i}' for i in range(self.N)]
        data = {n: _table(i) for i, n in enumerate(names)}
        self.panel = gei.MultiAttributeGatingPanel(
            self.root, names, data, on_finish=lambda *a: None)
        self.panel.pack(fill=tk.BOTH, expand=True)
        self.root.update()
        self.lb = self.panel._listbox

    def click(self, i, shift=False):
        x, y, w, h = self.lb.bbox(i)
        self.lb.event_generate('<Button-1>', x=x + 5, y=y + h // 2,
                               state=SHIFT if shift else 0)
        self.lb.event_generate('<ButtonRelease-1>', x=x + 5, y=y + h // 2)
        self.root.update()

    def selected(self):
        return list(self.lb.curselection())

    def test_plain_clicks_add_rows_and_set_the_anchor(self):
        self.click(2)
        self.click(4)
        self.assertEqual(self.selected(), [2, 4])
        self.assertEqual(self.panel._anchor_name, 's4')

    def test_shift_click_selects_range(self):
        self.click(1)
        self.click(4, shift=True)
        self.assertEqual(self.selected(), [1, 2, 3, 4])
        self.assertEqual(self.panel._active_selection, ['s1', 's2', 's3', 's4'])

    def test_shift_click_range_works_upward(self):
        self.click(4)
        self.click(1, shift=True)
        self.assertEqual(self.selected(), [1, 2, 3, 4])

    def test_shift_click_keeps_anchor(self):
        self.click(2)
        self.click(4, shift=True)
        self.click(0, shift=True)
        self.assertEqual(self.selected(), [0, 1, 2, 3, 4])

    def test_shift_click_without_anchor_just_toggles(self):
        self.click(3, shift=True)
        self.assertEqual(self.selected(), [3])


if __name__ == '__main__':
    unittest.main()
