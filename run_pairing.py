"""
run_pairing.py

Pairs buoyant-mass runs of one biological sample measured in different fluids
(h2o / d2o / optiprep) for population-level SMR density, as a step after
sample annotation in compile_experiment.py's embedded page (the analysis
wizard turns it on with --pair-runs). pair_bm_runs.py is the older standalone
tool for the same grouping, with its own output; this one only records the
groups, and the compile writes them into experiment_data.xlsx.

Pairing is optional per sample: a sample may stay unpaired. A run type may
also be set on an unpaired sample.

    RUN_TYPES          the fluids a run can be measured in.
    detect_run_type    a fluid token in a sample name ('..._d2o_rep1' -> d2o).
    auto_pair          groups from the annotations: samples whose values match
                       on the chosen columns (time and the like left out, since
                       paired runs are measured at different times) and whose
                       run types differ.
    problems           what blocks writing: a group of one, a grouped sample
                       with no run type, a run type twice in one group.
    pairing_sheet      the workbook's 'pairing' sheet.
    RunPairingPanel    the Tk table (sample, run type, group, then the
                       annotation columns read-only for context).

Saved as <superdir>/run_pairing.json on every change and restored next time,
like compile_annotations.json.

The 'pairing' sheet of experiment_data.xlsx (written only when some sample
has a run type or a group): one row per such sample, in group order —
    group_id     G01, G02, ... ; empty for a sample with a run type but no group
    run_type     h2o / d2o / optiprep (always set: a grouped sample needs
                 one, see problems(), and an unpaired one is only listed
                 because it has one)
    sample_name  joins to the metadata sheet
    sheet_name   the sample's worksheet
    n_in_group   number of samples in the group (0 when unpaired)
    density_category, category_mean_density
                 the sample's density category and that category's mean
                 density (g/mL), as in the metadata sheet
"""
from __future__ import annotations

import json
import re
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

import pandas as pd

RUN_TYPES = ['h2o', 'd2o', 'optiprep']
STATE_FILENAME = 'run_pairing.json'
SHEET_NAME = 'pairing'
SHEET_COLUMNS = ['group_id', 'run_type', 'sample_name', 'sheet_name', 'n_in_group',
                 'density_category', 'category_mean_density']

# Name tokens (split on '_' and '-') that mean a run type.
_RUN_TYPE_TOKENS = {'h2o': 'h2o', 'water': 'h2o',
                    'd2o': 'd2o',
                    'optiprep': 'optiprep', 'opti': 'optiprep', 'iodixanol': 'optiprep'}

# Annotation columns auto_pair leaves out of the match by default: each run of
# a pair is measured at its own time, and a column holding the run type
# itself can't match across a pair.
_UNMATCHED_BY_DEFAULT = re.compile(r'(^|_)(time|t|h|min|hours?|fluid|media|run_?type)($|_)',
                                   re.IGNORECASE)

_GROUP_COLORS = ['#fff2cc', '#dae8fc', '#d5e8d4', '#f8cecc', '#e1d5e7', '#ffe6cc']


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def detect_run_type(name: str) -> str:
    """The run type a sample name names ('' if none, or if it names two)."""
    found = {_RUN_TYPE_TOKENS[t] for t in re.split(r'[_\-\s.]+', name.lower())
             if t in _RUN_TYPE_TOKENS}
    return found.pop() if len(found) == 1 else ''


def run_type_from_annotations(values: dict) -> str:
    """A run type held in an annotation column (a cell whose whole value is
    one), '' if none or ambiguous."""
    found = {_RUN_TYPE_TOKENS[str(v).strip().lower()] for v in values.values()
             if str(v).strip().lower() in _RUN_TYPE_TOKENS}
    return found.pop() if len(found) == 1 else ''


def default_match_columns(custom_cols: list, annotations: dict) -> list:
    """The annotation columns auto_pair matches on unless told otherwise:
    every column but time-like / run-type-like ones and any column that
    holds run types."""
    out = []
    for c in custom_cols:
        if _UNMATCHED_BY_DEFAULT.search(c):
            continue
        vals = {str(annotations.get(s, {}).get(c, '')).strip().lower() for s in annotations}
        if vals & set(_RUN_TYPE_TOKENS):
            continue
        out.append(c)
    return out


def next_group_id(groups) -> str:
    used = [int(m.group(1)) for g in groups if g and (m := re.fullmatch(r'G(\d+)', g))]
    return f'G{(max(used) + 1) if used else 1:02d}'


def auto_pair(samples: list, annotations: dict, match_cols: list,
              run_types: dict, taken_groups=()) -> tuple[dict, list[str]]:
    """
    Group samples whose annotation values agree on every column of
    `match_cols` and whose run types (`run_types[sample]`) differ.

    Returns ({sample: group_id} for the new groups, notes). A set of matching
    samples is left ungrouped, with a note, when it has a sample without a run
    type or a run type twice (e.g. two h2o runs of one condition: which d2o
    goes with which can't be told from the annotations). With no match
    columns nothing is grouped. Group ids continue after `taken_groups`.
    """
    if not match_cols:
        return {}, ['Choose at least one column to match on.']
    buckets: dict = {}
    for s in samples:
        key = tuple(str(annotations.get(s, {}).get(c, '')).strip() for c in match_cols)
        buckets.setdefault(key, []).append(s)

    groups: dict = {}
    notes: list = []
    taken = list(taken_groups)
    for key, members in buckets.items():
        if len(members) < 2:
            continue
        label = ', '.join(f'{c}={v or "—"}' for c, v in zip(match_cols, key))
        types = [run_types.get(s, '') for s in members]
        if not all(types):
            missing = [s for s, t in zip(members, types) if not t]
            notes.append(f'{label}: no run type for {", ".join(missing)} — not paired')
            continue
        if len(set(types)) < len(types):
            notes.append(f'{label}: {len(members)} samples with repeated run types '
                         f'({", ".join(sorted(types))}) — add a column that tells them apart')
            continue
        gid = next_group_id(taken)
        taken.append(gid)
        for s in members:
            groups[s] = gid
    return groups, notes


def problems(group: dict, run_type: dict) -> list[str]:
    """Why the pairing can't be written yet ([] if it can)."""
    members: dict = {}
    for s, g in group.items():
        if g:
            members.setdefault(g, []).append(s)
    out = []
    for g in sorted(members):
        ss = members[g]
        if len(ss) < 2:
            out.append(f'{g} has only one sample ({ss[0]}) — pair it or unpair it')
            continue
        untyped = [s for s in ss if not run_type.get(s)]
        if untyped:
            out.append(f'{g}: no run type for {", ".join(untyped)}')
        types = [run_type.get(s) for s in ss if run_type.get(s)]
        dups = sorted({t for t in types if types.count(t) > 1})
        if dups:
            out.append(f'{g}: {", ".join(dups)} appears more than once')
    return out


def pairing_sheet(assignments: dict, sheet_names: dict, order: list,
                  categories: dict | None = None) -> pd.DataFrame:
    """
    The workbook's 'pairing' sheet. `assignments`: {sample: {'group', 'run_type'}};
    `sheet_names`: {sample: worksheet}; `order`: the metadata sheet's sample
    order (samples outside it are left out); `categories`: {sample: (density
    category, its mean density or None)} (density_categories.sample_categories).
    Grouped samples come first, by group then run type, then unpaired samples
    with a run type, in sample order.
    """
    categories = categories or {}
    rows = []
    sizes: dict = {}
    for s in order:
        g = (assignments.get(s) or {}).get('group', '')
        if g:
            sizes[g] = sizes.get(g, 0) + 1
    rank = {t: i for i, t in enumerate(RUN_TYPES)}
    pos = {s: i for i, s in enumerate(order)}
    for s in order:
        a = assignments.get(s) or {}
        g, t = a.get('group', ''), a.get('run_type', '')
        if not g and not t:
            continue
        cat_name, cat_mean = categories.get(s, ('', None))
        rows.append({'group_id': g, 'run_type': t, 'sample_name': s,
                     'sheet_name': sheet_names.get(s, ''), 'n_in_group': sizes.get(g, 0),
                     'density_category': cat_name,
                     'category_mean_density': float('nan') if cat_mean is None else cat_mean})
    rows.sort(key=lambda r: (r['group_id'] == '', r['group_id'],
                             rank.get(r['run_type'], len(rank)), pos[r['sample_name']]))
    return pd.DataFrame(rows, columns=SHEET_COLUMNS)


def load_state(path: Path) -> dict | None:
    try:
        state = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

class RunPairingPanel(ttk.Frame):
    """
    The pairing table, shown by compile_experiment's embedded page after the
    annotation table's Done. Columns: sample, run type (click: h2o / d2o /
    optiprep / blank), group, then the annotation columns (read-only).

    `on_back()` returns to the annotations; `on_done(assignments)` writes the
    workbook, with {sample: {'group', 'run_type'}} for every sample. Compile
    stays disabled while problems() finds something. set_annotations()
    refreshes the context columns and row order after the annotations change.
    """

    def __init__(self, parent, samples: list, *, state_path: Path | None = None,
                 on_back=None, on_done=None):
        super().__init__(parent)
        self._samples = list(samples)
        self._state_path = Path(state_path) if state_path else None
        self._on_back, self._on_done = on_back, on_done
        self._annotations: dict = {s: {} for s in self._samples}
        self._custom_cols: list = []
        self._run_type: dict = {s: '' for s in self._samples}
        self._group: dict = {s: '' for s in self._samples}
        self._match_cols: list | None = None
        self._editor = None
        self._save_job = None

        restored = self._restore()
        if not restored:
            for s in self._samples:
                self._run_type[s] = detect_run_type(s)
        self._build_ui()
        n_typed = sum(1 for v in self._run_type.values() if v)
        self._note.configure(
            text=restored or (f'Run types detected from the names for {n_typed} of '
                              f'{len(self._samples)} sample(s).' if n_typed else ''))

    # -- persistence ----------------------------------------------------------

    def _restore(self) -> str:
        if self._state_path is None or not self._state_path.is_file():
            return ''
        state = load_state(self._state_path)
        if state is None:
            print(f"  [warn] could not read {self._state_path}")
            return ''
        types, groups = state.get('run_type') or {}, state.get('group') or {}
        for s in self._samples:
            t = types.get(s, '')
            self._run_type[s] = t if t in RUN_TYPES else ''
            self._group[s] = str(groups.get(s, '') or '')
        cols = state.get('match_cols')
        self._match_cols = [c for c in cols if isinstance(c, str)] if isinstance(cols, list) else None
        n = len({g for g in self._group.values() if g})
        saved = datetime.fromtimestamp(self._state_path.stat().st_mtime)
        return f'Restored {n} group(s) from {self._state_path.name} (saved {saved:%Y-%m-%d %H:%M}).'

    def _schedule_save(self):
        if self._state_path is not None and self._save_job is None:
            self._save_job = self.after_idle(self._save_state)

    def _save_state(self):
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except tk.TclError:
                pass
        self._save_job = None
        if self._state_path is None:
            return
        state = {'version': 1, 'saved': datetime.now().isoformat(timespec='seconds'),
                 'run_type': {s: t for s, t in self._run_type.items() if t},
                 'group': {s: g for s, g in self._group.items() if g},
                 'match_cols': self._match_cols}
        try:
            self._state_path.write_text(json.dumps(state, indent=1), encoding='utf-8')
        except OSError as exc:
            print(f"  [warn] could not save the run pairing to {self._state_path}: {exc}")

    # -- UI ---------------------------------------------------------------------

    def _build_ui(self):
        tk.Label(self, text='Pair runs (optional) — group each sample with its runs in the '
                            'other fluids; samples left unpaired are fine',
                 font=('TkDefaultFont', 10, 'bold'), anchor='w').pack(fill=tk.X, padx=10,
                                                                     pady=(8, 2))
        self._note = tk.Label(self, text='', fg='#14532d', anchor='w', justify='left')
        self._note.pack(fill=tk.X, padx=10)

        frame = tk.Frame(self)
        frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(4, 4))
        vsb = ttk.Scrollbar(frame, orient=tk.VERTICAL)
        hsb = ttk.Scrollbar(frame, orient=tk.HORIZONTAL)
        self._tree = ttk.Treeview(frame, selectmode='extended', show='headings', height=22,
                                  yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.config(command=self._tree.yview)
        hsb.config(command=self._tree.xview)
        self._tree.grid(row=0, column=0, sticky='nsew')
        vsb.grid(row=0, column=1, sticky='ns')
        hsb.grid(row=1, column=0, sticky='ew')
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        for i, color in enumerate(_GROUP_COLORS):
            self._tree.tag_configure(f'grp{i}', background=color)
        self._tree.bind('<ButtonRelease-1>', self._on_click)

        self._problem_label = tk.Label(self, text='', fg='#a00', anchor='w', justify='left',
                                       wraplength=900)
        self._problem_label.pack(fill=tk.X, padx=10)
        self.bind('<Configure>', lambda e: self._problem_label.configure(
            wraplength=max(e.width - 40, 200)), add='+')

        bar = tk.Frame(self)
        bar.pack(fill=tk.X, padx=10, pady=(4, 8))
        tk.Button(bar, text='← Back to annotations', command=self._back).pack(
            side=tk.LEFT, padx=(0, 12))
        tk.Button(bar, text='Auto-pair from annotations…', command=self._auto_pair_dialog).pack(
            side=tk.LEFT, padx=(0, 4))
        tk.Button(bar, text='Detect run types from names', command=self._detect_types).pack(
            side=tk.LEFT, padx=(0, 12))
        tk.Button(bar, text='Pair Selected', command=self._pair_selected).pack(
            side=tk.LEFT, padx=(0, 4))
        tk.Button(bar, text='Unpair Selected', command=self._unpair_selected).pack(
            side=tk.LEFT, padx=(0, 4))
        tk.Button(bar, text='Set Run Type…', command=self._set_type_dialog).pack(
            side=tk.LEFT, padx=(0, 4))
        tk.Button(bar, text='Clear All', command=self._clear_all).pack(side=tk.LEFT, padx=(0, 4))
        self._done_btn = tk.Button(bar, text='Compile', command=self.finish)
        self._done_btn.pack(side=tk.RIGHT)

    def set_annotations(self, annotations: dict, custom_cols: list, ordered_samples: list):
        """The annotation table's current state: shown as context columns and
        used by Auto-pair; rows follow its order."""
        self._annotations = {s: dict(annotations.get(s, {})) for s in self._samples}
        self._custom_cols = list(custom_cols)
        order = [s for s in ordered_samples if s in self._run_type]
        self._samples = order + [s for s in self._samples if s not in order]
        if self._match_cols is not None:
            self._match_cols = [c for c in self._match_cols if c in self._custom_cols]
        # A run type held in an annotation column fills a blank one.
        for s in self._samples:
            if not self._run_type[s]:
                self._run_type[s] = run_type_from_annotations(self._annotations[s])
        cols = ['sample', 'run_type', 'group'] + [f'meta:{c}' for c in self._custom_cols]
        self._tree['columns'] = cols
        widths = {'sample': 260, 'run_type': 90, 'group': 70}
        for c in cols:
            self._tree.heading(c, text={'sample': 'Sample', 'run_type': 'Run type ▾',
                                        'group': 'Group'}.get(c, c[5:]))
            self._tree.column(c, width=widths.get(c, 110), minwidth=50, anchor='w',
                              stretch=tk.YES if c == 'sample' else tk.NO)
        self._refresh()

    def _refresh(self):
        selection = self._tree.selection()
        self._tree.delete(*self._tree.get_children())
        colors: dict = {}
        for s in self._samples:
            g = self._group[s]
            tags = ()
            if g:
                colors.setdefault(g, len(colors) % len(_GROUP_COLORS))
                tags = (f'grp{colors[g]}',)
            vals = [s, self._run_type[s], g] + [self._annotations[s].get(c, '')
                                                 for c in self._custom_cols]
            self._tree.insert('', tk.END, iid=s, values=vals, tags=tags)
        keep = [s for s in selection if self._tree.exists(s)]
        if keep:
            self._tree.selection_set(keep)
        found = problems(self._group, self._run_type)
        n_groups = len({g for g in self._group.values() if g})
        n_paired = sum(1 for g in self._group.values() if g)
        if found:
            self._problem_label.configure(fg='#a00', text='\n'.join(found))
        else:
            self._problem_label.configure(
                fg='#555', text=f'{n_groups} group(s), {n_paired} of {len(self._samples)} '
                                f'sample(s) paired.')
        self._done_btn.config(state=tk.DISABLED if found else tk.NORMAL)

    def _changed(self):
        self._refresh()
        self._schedule_save()

    # -- editing ------------------------------------------------------------------

    def _close_editor(self):
        if self._editor is not None:
            try:
                self._editor.destroy()
            except tk.TclError:
                pass
            self._editor = None

    def _on_click(self, event):
        self._close_editor()
        if self._tree.identify_region(event.x, event.y) != 'cell':
            return
        item, col_id = self._tree.identify_row(event.y), self._tree.identify_column(event.x)
        cols = self._tree['columns']
        idx = int(col_id[1:]) - 1
        if not item or not (0 <= idx < len(cols)) or cols[idx] != 'run_type':
            return
        bbox = self._tree.bbox(item, col_id)
        if not bbox:
            return
        x, y, w, h = bbox
        box = ttk.Combobox(self._tree, values=[''] + RUN_TYPES, state='readonly')
        box.set(self._run_type[item])

        def commit(_e=None):
            self._run_type[item] = box.get()
            self._close_editor()
            self._changed()

        box.bind('<<ComboboxSelected>>', commit)
        box.bind('<Escape>', lambda e: self._close_editor())
        box.place(x=x, y=y, width=w, height=h)
        box.focus_set()
        self._editor = box
        box.after_idle(lambda: box.winfo_exists() and box.tk.call('ttk::combobox::Post', box))

    def _selected(self) -> list:
        return [s for s in self._tree.selection() if s in self._group]

    def _pair_selected(self):
        sel = self._selected()
        if len(sel) < 2:
            messagebox.showinfo('Pair', 'Select two or more samples to pair (Ctrl/Shift-click).',
                                parent=self)
            return
        gid = next_group_id(self._group.values())
        for s in sel:
            self._group[s] = gid
        self._changed()

    def _unpair_selected(self):
        for s in self._selected():
            self._group[s] = ''
        self._changed()

    def _clear_all(self):
        if any(self._group.values()) and not messagebox.askyesno(
                'Clear all', 'Remove every group? (Run types are kept.)', parent=self):
            return
        for s in self._group:
            self._group[s] = ''
        self._changed()

    def _detect_types(self):
        n = 0
        for s in self._samples:
            t = detect_run_type(s) or run_type_from_annotations(self._annotations[s])
            if t and t != self._run_type[s]:
                self._run_type[s] = t
                n += 1
        self._note.configure(text=f'Detected a run type for {n} sample(s) '
                                  f'(names and annotation values).' if n else
                             'No new run types found in the names or annotations.')
        self._changed()

    def _set_type_dialog(self):
        sel = self._selected()
        if not sel:
            messagebox.showinfo('Set run type', 'Select the samples first.', parent=self)
            return
        top = tk.Toplevel(self)
        top.title('Set run type')
        top.transient(self.winfo_toplevel())
        top.resizable(False, False)
        tk.Label(top, text=f'Run type for {len(sel)} sample(s):').pack(padx=12, pady=(10, 4))
        var = tk.StringVar(master=top, value=RUN_TYPES[0])
        ttk.Combobox(top, values=[''] + RUN_TYPES, textvariable=var, state='readonly',
                     width=16).pack(padx=12)

        def ok():
            for s in sel:
                self._run_type[s] = var.get()
            top.destroy()
            self._changed()

        row = tk.Frame(top)
        row.pack(pady=10)
        tk.Button(row, text='OK', width=8, command=ok).pack(side=tk.LEFT, padx=6)
        tk.Button(row, text='Cancel', width=8, command=top.destroy).pack(side=tk.LEFT, padx=6)
        top.grab_set()

    def _auto_pair_dialog(self):
        if not self._custom_cols:
            messagebox.showinfo(
                'Auto-pair', 'There are no annotation columns to match on — go back and '
                             'annotate (Auto-detect from names), or pair by hand.', parent=self)
            return
        chosen = (self._match_cols if self._match_cols is not None
                  else default_match_columns(self._custom_cols, self._annotations))
        top = tk.Toplevel(self)
        top.title('Auto-pair from annotations')
        top.transient(self.winfo_toplevel())
        top.resizable(False, False)
        tk.Label(top, text='Pair samples whose values match on every ticked column and '
                           'whose run types differ.\nLeave out columns that differ between '
                           'the runs of one pair (e.g. time).', justify='left').pack(
            anchor='w', padx=12, pady=(10, 6))
        vars_ = {}
        for c in self._custom_cols:
            vars_[c] = tk.BooleanVar(master=top, value=c in chosen)
            tk.Checkbutton(top, text=c, variable=vars_[c]).pack(anchor='w', padx=20)
        only_unpaired = tk.BooleanVar(master=top, value=True)
        tk.Checkbutton(top, text='Keep existing groups (pair only unpaired samples)',
                       variable=only_unpaired).pack(anchor='w', padx=12, pady=(8, 0))

        def ok():
            cols = [c for c in self._custom_cols if vars_[c].get()]
            keep = only_unpaired.get()
            top.destroy()
            self._match_cols = cols
            if not keep:
                for s in self._group:
                    self._group[s] = ''
            pool = [s for s in self._samples if not self._group[s]]
            groups, notes = auto_pair(pool, self._annotations, cols, self._run_type,
                                      taken_groups=self._group.values())
            self._group.update(groups)
            n = len(set(groups.values()))
            self._note.configure(text=f'Auto-pair made {n} group(s) of {len(groups)} sample(s).'
                                      + (' ' + ' · '.join(notes) if notes else ''))
            self._changed()

        row = tk.Frame(top)
        row.pack(pady=10)
        tk.Button(row, text='Pair', width=8, command=ok).pack(side=tk.LEFT, padx=6)
        tk.Button(row, text='Cancel', width=8, command=top.destroy).pack(side=tk.LEFT, padx=6)
        top.grab_set()

    # -- finish -----------------------------------------------------------------

    def _back(self):
        self._close_editor()
        self._save_state()
        if self._on_back is not None:
            self._on_back()

    def assignments(self) -> dict:
        return {s: {'group': self._group[s], 'run_type': self._run_type[s]}
                for s in self._samples}

    def finish(self):
        """Compile (Ctrl+Enter in the wizard) — a no-op while problems remain."""
        self._close_editor()
        if str(self._done_btn['state']) == tk.DISABLED:
            return
        self._save_state()       # before the compiled dir, so it isn't called stale
        self._done_btn.config(state=tk.DISABLED)
        self.update_idletasks()
        if self._on_done is not None:
            self._on_done(self.assignments())

    def enable_done(self):
        """After a failed compile: let Compile be clicked again."""
        self._refresh()
