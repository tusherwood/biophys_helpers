"""run_pairing's pure helpers: run-type detection, auto-pairing from
annotations, the problems that block writing, and the workbook sheet."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import run_pairing as rp  # noqa: E402


class DetectTests(unittest.TestCase):
    def test_name_tokens(self):
        self.assertEqual(rp.detect_run_type('2p38h_prolif_d2o_rep1'), 'd2o')
        self.assertEqual(rp.detect_run_type('2p38h_prolif-H2O_rep1'), 'h2o')
        self.assertEqual(rp.detect_run_type('3h_opti_rep2'), 'optiprep')
        self.assertEqual(rp.detect_run_type('3h_prolif_rep2'), '')
        # Not a token of its own, or two fluids named: no guess.
        self.assertEqual(rp.detect_run_type('3h_d2ostock_rep2'), '')
        self.assertEqual(rp.detect_run_type('h2o_d2o_mix'), '')

    def test_from_annotations(self):
        self.assertEqual(rp.run_type_from_annotations({'fluid': 'D2O', 'rep': '1'}), 'd2o')
        self.assertEqual(rp.run_type_from_annotations({'rep': '1'}), '')

    def test_default_match_columns_leave_out_time_and_fluid(self):
        ann = {'a': {'time_h': 2.3, 'state': 'prolif', 'fluid': 'h2o', 'rep': 1, 'medium': 'x'},
               'b': {'time_h': 2.6, 'state': 'prolif', 'fluid': 'd2o', 'rep': 1, 'medium': 'x'}}
        cols = ['time_h', 'state', 'fluid', 'rep', 'medium']
        self.assertEqual(rp.default_match_columns(cols, ann), ['state', 'rep', 'medium'])


class AutoPairTests(unittest.TestCase):
    ANN = {
        'h_r1': {'state': 'prolif', 'rep': '1'},
        'd_r1': {'state': 'prolif', 'rep': '1'},
        'h_r2': {'state': 'prolif', 'rep': '2'},
        'd_r2': {'state': 'prolif', 'rep': '2'},
        'lone': {'state': 'starving', 'rep': '1'},
    }
    TYPES = {'h_r1': 'h2o', 'd_r1': 'd2o', 'h_r2': 'h2o', 'd_r2': 'd2o', 'lone': 'h2o'}

    def test_pairs_matching_samples_and_leaves_the_rest(self):
        groups, notes = rp.auto_pair(list(self.ANN), self.ANN, ['state', 'rep'], self.TYPES)
        self.assertEqual(groups, {'h_r1': 'G01', 'd_r1': 'G01', 'h_r2': 'G02', 'd_r2': 'G02'})
        self.assertEqual(notes, [])

    def test_repeated_run_type_is_not_paired(self):
        groups, notes = rp.auto_pair(list(self.ANN), self.ANN, ['state'], self.TYPES)
        self.assertEqual(groups, {})
        self.assertEqual(len(notes), 1)

    def test_missing_run_type_is_not_paired(self):
        types = dict(self.TYPES, d_r1='')
        groups, notes = rp.auto_pair(list(self.ANN), self.ANN, ['state', 'rep'], types)
        self.assertEqual(set(groups), {'h_r2', 'd_r2'})
        self.assertIn('d_r1', notes[0])

    def test_group_ids_continue(self):
        groups, _ = rp.auto_pair(['h_r1', 'd_r1'], self.ANN, ['rep'], self.TYPES,
                                 taken_groups=['G01', 'G07', ''])
        self.assertEqual(set(groups.values()), {'G08'})

    def test_no_columns(self):
        groups, notes = rp.auto_pair(list(self.ANN), self.ANN, [], self.TYPES)
        self.assertEqual(groups, {})
        self.assertTrue(notes)


class ProblemTests(unittest.TestCase):
    def test_unpaired_samples_are_fine(self):
        self.assertEqual(rp.problems({'a': '', 'b': ''}, {'a': 'h2o', 'b': ''}), [])

    def test_each_problem(self):
        group = {'a': 'G01', 'b': 'G02', 'c': 'G02', 'd': 'G03', 'e': 'G03'}
        types = {'a': 'h2o', 'b': 'h2o', 'c': '', 'd': 'd2o', 'e': 'd2o'}
        found = rp.problems(group, types)
        self.assertEqual(len(found), 3)
        self.assertIn('G01 has only one sample', found[0])
        self.assertIn('no run type for c', found[1])
        self.assertIn('d2o appears more than once', found[2])


class SheetTests(unittest.TestCase):
    def test_sheet_rows_and_order(self):
        order = ['d1', 'h1', 'x', 'o1', 'solo', 'gone']
        assignments = {'d1': {'group': 'G01', 'run_type': 'd2o'},
                       'h1': {'group': 'G01', 'run_type': 'h2o'},
                       'o1': {'group': 'G01', 'run_type': 'optiprep'},
                       'x': {'group': '', 'run_type': ''},
                       'solo': {'group': '', 'run_type': 'h2o'},
                       'not_compiled': {'group': 'G02', 'run_type': 'h2o'}}
        sheets = {s: s.upper() for s in order}
        df = rp.pairing_sheet(assignments, sheets, order)
        self.assertEqual(list(df.columns), rp.SHEET_COLUMNS)
        self.assertEqual(list(df.sample_name), ['h1', 'd1', 'o1', 'solo'])
        self.assertEqual(list(df.n_in_group), [3, 3, 3, 0])
        self.assertEqual(list(df.sheet_name), ['H1', 'D1', 'O1', 'SOLO'])

    def test_empty(self):
        self.assertTrue(rp.pairing_sheet({}, {}, ['a']).empty)

    def test_density_categories(self):
        assignments = {'h': {'group': 'G01', 'run_type': 'h2o'},
                       'd': {'group': 'G01', 'run_type': 'd2o'}}
        cats = {'h': ('water', 1.0051), 'd': ('Skip', None)}
        df = rp.pairing_sheet(assignments, {}, ['h', 'd'], categories=cats)
        self.assertEqual(list(df.density_category), ['water', 'Skip'])
        self.assertEqual(df.category_mean_density.iloc[0], 1.0051)
        self.assertTrue(df.category_mean_density.isna().iloc[1])


class SampleCategoriesTests(unittest.TestCase):
    def test_reads_saved_categories(self):
        import json
        import tempfile
        import density_categories as dc
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(dc.sample_categories(tmp), {})
            (Path(tmp) / dc.CATEGORIES_FILENAME).write_text(json.dumps({'categories': [
                {'name': 'Skip', 'skip': True, 'mean_density_g_per_mL': None,
                 'samples': ['s3']},
                {'name': 'h2o', 'skip': False, 'mean_density_g_per_mL': 1.0049,
                 'samples': ['s1', 's2']},
                {'name': 'empty-mean', 'skip': False, 'mean_density_g_per_mL': None,
                 'samples': ['s4']},
            ]}), encoding='utf-8')
            self.assertEqual(dc.sample_categories(tmp), {
                's1': ('h2o', 1.0049), 's2': ('h2o', 1.0049),
                's3': (dc.SKIP_NAME, None), 's4': ('empty-mean', None)})


if __name__ == '__main__':
    unittest.main()
