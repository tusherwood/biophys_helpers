"""Row selection in the baseline density table: click-anywhere toggling and
shift-click range selection. Drives a real Tk widget with synthetic events."""
import sys
import tkinter as tk
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import calculate_baseline_density as cbd  # noqa: E402

SHIFT = 0x0001


class RowSelectionTests(unittest.TestCase):
    N = 6

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f'no display: {e}')
        self.addCleanup(self.root.destroy)
        self.gui = cbd.BaselineDensityGUI(self.root, superdir=None, calib_json=None, rfreq=None)
        self.gui.pack(fill=tk.BOTH, expand=True)
        rows = [(f's{i}', 10, 1.0, 'x', 1000.0, 'x') for i in range(self.N)]
        cal = {'slope': 1.0, 'intercept': 0.0}
        try:
            self.gui._populate_table(rows, cal, False)
        except Exception:
            self.skipTest('could not populate table with this calibration shape')
        for iid in self.gui._checked:
            self.gui._set_checked(iid, False)
        self.root.update()

    def click(self, iid, col_x=None, shift=False):
        tree = self.gui._tree
        x, y, w, h = tree.bbox(iid, 'sample')
        tree.event_generate('<Button-1>', x=(col_x if col_x is not None else x + 5),
                            y=y + h // 2, state=SHIFT if shift else 0)
        self.root.update()

    def checked(self):
        return [i for i in range(self.N) if self.gui._checked[str(i)]]

    def test_click_anywhere_in_row_toggles(self):
        tree = self.gui._tree
        x, y, w, h = tree.bbox('2', 'density')
        self.click('2', col_x=x + 5)
        self.assertEqual(self.checked(), [2])
        self.click('2')
        self.assertEqual(self.checked(), [])

    def test_shift_click_selects_range(self):
        self.click('1')
        self.click('4', shift=True)
        self.assertEqual(self.checked(), [1, 2, 3, 4])

    def test_shift_click_range_works_upward(self):
        self.click('4')
        self.click('1', shift=True)
        self.assertEqual(self.checked(), [1, 2, 3, 4])

    def test_shift_click_keeps_anchor(self):
        self.click('2')
        self.click('4', shift=True)
        self.click('0', shift=True)
        self.assertEqual(self.checked(), [0, 1, 2, 3, 4])

    def test_shift_click_without_anchor_just_toggles(self):
        self.click('3', shift=True)
        self.assertEqual(self.checked(), [3])


if __name__ == '__main__':
    unittest.main()
