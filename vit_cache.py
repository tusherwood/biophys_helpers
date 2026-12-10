"""
vit_cache.py

Writes the "vision transformer cache": one smr_vision-ready bundle merging the
per-sample *_CELLGROUPED.hdf5 / *_CELLGROUPED_metadata.parquet pairs of an
experiment, so the whole experiment can be copied to the cluster and run with

    smr_vision init <run dir> --hdf5 <bundle>/<experiment>_CELLGROUPED.hdf5
    smr_vision run <run dir>/config.yaml

Bundle (inside a *_compiled dir, see compile_experiment.py):

    <experiment>_vit_cache/                    (named for the experiment, so several can
                                                sit side by side on the cluster)
        <experiment>_CELLGROUPED.hdf5             every kept frame of every sample
        <experiment>_CELLGROUPED_metadata.parquet  the matching per-frame table
        samples.tsv                                smr_vision's sample sheet, pre-filled
        fl_strips.h5                               only when some sample is a stain sample

Which cells are kept (the same cells the workbook keeps; see kept_cell_ids):
    dextran samples  analysis/density/cells status_code == 'ok' (a successful
                     pairing) AND the volume gate AND the mass gates on the
                     cell's matched mass-CSV row.
    stain samples    (fl_stain is not 'dextran': the FL channel held a cell
                     stain, so there is no volume) analysis/mass/cells with a
                     matched SMR peak (matched_peak_index >= 0, mass > 0) AND the
                     mass gates; no volume gate.
    Every frame of a kept cell is written. A dextran sample with no pairing
    (e.g. an FXM-only run) has nothing smr_vision can use and is left out.

How the samples are merged (smr_vision's format is one run per file):
    frame_index  renumbered 0..N-1 over the bundle (= row of images/* and meta/frames)
    cell_id      renumbered so it is unique over the bundle: sample k's ids are
                 shifted by the sum of the largest cell_id of samples 0..k-1.
                 The parquet keeps the sample's own id as cell_id_source, and
                 sample_name, so a cell joins back to the workbook's
                 pair_cell_id on (sample_name, cell_id_source).
    condition    the sample name (condition_flag 'Pass'), which is how
                 smr_vision maps frames to samples.tsv rows.
    peak_index   shifted by the peak count of the earlier samples, and
                 matched_peak_index with it, so peaks stay unique.
    root attrs   copied from the first sample, plus merged_from_samples /
                 merged_from_files (JSON lists). SCALING_FACTOR / X_OFFSET are
                 kept only if every sample has the same values (fl_strips.h5
                 carries the per-sample FL map either way).
    analysis/external/cells  per kept cell: every numeric column of its matched
                 mass-CSV row as smr_<column> (incl. smr_baseline_norm), and
                 the density columns; usable through smr_vision's `external:`.

fl_strips.h5 (stain samples only): smr_vision re-cuts the FL image of stain
samples from the raw camera files, which are several GB per sample. Instead,
the part of each FL frame it needs is cut here, from the raw
<stem>_VolumeImages_NNN.bin files next to the sample's data:

    strips   (F, 88, STRIP_RIGHT - STRIP_LEFT + 1) uint8: all rows, columns
             strip_x0 .. strip_x0 + width - 1 of the FL frame, zero where they
             fall off the frame; strip_x0 = floor(fl_cx) + STRIP_LEFT
    index    one row per strip: frame_index, cell_id (bundle numbering),
             frame_in_cell, sample, strip_x0, fl_x0, fl_cx, fl_width
    attrs    left / right (the margins; smr_vision's fluorescence.window must
             lie inside them), the per-sample FL map and the raw files read

with the FL position from the sample's own hdf5 root attributes:

    fl_cx = SCALING_FACTOR * (bf_crop_x0 + bf_box_x0_local + bf_box_w / 2) + X_OFFSET
    fl_x0 = round(SCALING_FACTOR * (bf_crop_x0 + 43.5) + X_OFFSET - 43.5)

which is exactly smr_vision's fluor.py geometry, so the 88-px crop at fl_x0
and any total window inside the margins come out as from the raw files.
Before a strip is written, the BF crops of the first frames of every raw file
are compared with images/bf, and any mismatch stops the bundle.

The bundle needs the gates and annotations the compile step has, so it is
written by compile_experiment.py (plan() before the workbook, write() after),
not from a command line of its own.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from gating.gates import (MASS_GATE_KEYS, VOLUME_GATE_KEY, baseline_norm,
                          mass_gate_mask, range_mask)

BUNDLE_SUFFIX = '_vit_cache'
SHEET_NAME = 'samples.tsv'
STRIPS_NAME = 'fl_strips.h5'
FL_STAIN_COL = 'fl_stain'
DEXTRAN = 'dextran'

# Strip margins around the cell's FL x (px). smr_vision's default total window
# is [-100, 44]; these leave room to widen it on the cluster.
STRIP_LEFT, STRIP_RIGHT = -160, 96
HEADER = 256            # bytes of text header per raw record ("256-byte pyimage")
W = 88                  # crop width and frame height
N_VERIFY = 200          # frames per raw file whose BF crop is checked against images/bf
COPY_BLOCK = 2000       # source rows read at a time when copying images

# smr_vision's sample-sheet columns that annotations must not reuse.
SHEET_RESERVED = {'sample', 'condition', FL_STAIN_COL, 'fl_exposure_us', 'cell_id',
                  'mass_pg', 'volume_fl', 'dens', 'n_frames', 'conf', 'kept', 'removed_by',
                  'cluster', 'hdf5', 'parquet', 'fl_total', 'fl_mean', 'fl_median',
                  'fl_frames', 'fl_group'}

# meta/frames fields smr_vision requires in every sample.
REQUIRED_FRAME_FIELDS = ('frame_index', 'cell_id', 'frame_in_cell', 'condition',
                         'condition_flag', 'time_sec', 'cls', 'bf_crop_w',
                         'bf_box_x0_local', 'bf_box_y0_local', 'bf_box_w', 'bf_box_h',
                         'fl_exposure_us')
RAW_FIELDS = ('src_rec_file_id', 'src_rec_idx', 'bf_crop_x0', 'bf_width', 'bf_height',
              'fl_width', 'fl_height')
CELL_TABLES = ('analysis/mass/cells', 'analysis/volume/cells', 'analysis/density/cells')
PEAKS = 'analysis/mass/peaks'
DENSITY_EXTERNAL = ('cell_density_g_per_mL', 'buoyant_density_g_per_mL',
                    'media_density_g_per_mL')


def bundle_dirname(experiment: str) -> str:
    """The bundle's folder name: <experiment>_vit_cache."""
    return f'{experiment}{BUNDLE_SUFFIX}'


def find_bundle(compiled: Path) -> Path | None:
    """The bundle inside a *_compiled dir (named for its experiment), or None."""
    p = Path(compiled) / bundle_dirname(Path(compiled).parent.name)
    return p if p.is_dir() else None


# ---------------------------------------------------------------------------
# Which cells are kept
# ---------------------------------------------------------------------------

def matched_mass_keep(idx: np.ndarray, mass_keep: np.ndarray):
    """(passed, valid) for cells matched to mass-CSV rows by matched_peak_index:
    valid = the index points at a mass row (unmatched cells carry -1), passed =
    valid and that mass row passes the mass-table gates (mass_keep)."""
    idx = np.asarray(idx)
    valid = (idx >= 0) & (idx < len(mass_keep))
    return valid & mass_keep[np.where(valid, idx, 0)], valid


def kept_cell_ids(gates: dict, mass_df, block: str | None,
                  cellgrouped_path: Path) -> tuple[np.ndarray, np.ndarray]:
    """
    (kept, status_ok): the cell_ids of the cells a sample keeps, and of those
    passing the block's status filter alone (before any gate).

      block 'paired': analysis/density/cells; status_code == 'ok' AND the
        volume gate AND, given mass gates, the cell's matched mass-CSV row
        passing them.
      block 'volume': analysis/volume/cells; status_code == 'ok' AND the volume gate.
      block 'mass' (stain samples, no volume): analysis/mass/cells; a matched
        peak (matched_peak_index >= 0, matched_peak_mass_pg > 0) AND the mass gates.
      block None: analysis/volume/cells, volume gate only.

    NaN values fail any gate they are tested by. `mass_df` must be the full,
    ungated mass table. Raises ValueError if the rule can't be evaluated.
    """
    table = {'paired': 'analysis/density/cells',
             'mass': 'analysis/mass/cells'}.get(block, 'analysis/volume/cells')
    with h5py.File(cellgrouped_path, 'r') as f:
        if table not in f:
            raise ValueError(f'{Path(cellgrouped_path).name} has no {table} table')
        cells = f[table][:]

    mass_gates = {k: g for k, g in gates.items() if k in MASS_GATE_KEYS}
    if block == 'mass':
        status_ok = (cells['matched_peak_index'] >= 0) & (cells['matched_peak_mass_pg'] > 0)
        keep = status_ok.copy()
    else:
        status_ok = (cells['status_code'] == b'ok' if block is not None
                     else np.ones(len(cells), bool))
        keep = status_ok & range_mask(cells['volume_fl'], gates.get(VOLUME_GATE_KEY))
    if block in ('paired', 'mass') and mass_gates:
        if mass_df is None:
            raise ValueError('mass-table gates but no mass CSV to evaluate them on')
        passed, _valid = matched_mass_keep(cells['matched_peak_index'],
                                           mass_gate_mask(mass_df, mass_gates))
        keep &= passed
    return cells['cell_id'][keep], cells['cell_id'][status_ok]


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

@dataclass
class VitSample:
    name: str
    sample_dir: Path
    hdf5: Path
    parquet: Path
    stain: str                       # 'dextran' or the stain's name
    rows: np.ndarray                 # source frame rows kept, ascending
    n_frames_total: int              # frames in the source hdf5
    cell_ids: np.ndarray             # source cell_ids kept
    cell_offset: int = 0             # added to source cell_id
    peak_offset: int = 0             # added to source peak_index / matched_peak_index
    frame_offset: int = 0            # bundle frame_index of this sample's first row
    n_peaks: int = 0
    max_cell_id: int = 0
    scale: float | None = None       # SCALING_FACTOR / X_OFFSET of the sample
    offset: float | None = None
    raw_files: dict = field(default_factory=dict)   # {file id: Path}, stain samples

    @property
    def is_stain(self) -> bool:
        return self.stain.casefold() != DEXTRAN


@dataclass
class VitPlan:
    experiment: str
    samples: list
    skipped: list                    # (name, reason)
    frame_dtype: np.dtype
    n_frames: int
    sheet: pd.DataFrame
    notes: list = field(default_factory=list)

    @property
    def stain_samples(self):
        return [s for s in self.samples if s.is_stain]

    @property
    def counts(self) -> dict:
        """{sample: (frames in its hdf5, frames kept)}."""
        return {s.name: (s.n_frames_total, len(s.rows)) for s in self.samples}


def _parquet_for(hdf5: Path) -> Path:
    return hdf5.with_name(hdf5.name[:-len('.hdf5')] + '_metadata.parquet')


def _stem(hdf5: Path) -> str:
    return hdf5.name.split('_CELLGROUPED')[0]


def _raw_files(s: VitSample, file_ids) -> dict:
    """{file id: raw .bin path}, looked up next to the hdf5 and in the sample dir."""
    out, missing = {}, []
    for fid in file_ids:
        name = f'{_stem(s.hdf5)}_VolumeImages_{int(fid):03d}.bin'
        hit = next((d / name for d in (s.sample_dir, s.hdf5.parent) if (d / name).is_file()),
                   None)
        if hit is None:
            missing.append(name)
        else:
            out[int(fid)] = hit
    if missing:
        raise ValueError(f'raw images not found in {s.sample_dir}: {missing}')
    return out


def stain_of(annotations: dict, custom_cols: list, name: str) -> str:
    """The sample's fl_stain annotation ('dextran' when unset or no such column)."""
    if FL_STAIN_COL not in (custom_cols or []):
        return DEXTRAN
    v = str((annotations or {}).get(name, {}).get(FL_STAIN_COL, '') or '').strip()
    return DEXTRAN if not v or v.casefold() == DEXTRAN else v


def _sheet(samples, annotations, custom_cols, checkbox_cols, categories) -> pd.DataFrame:
    """smr_vision's samples.tsv: sample, condition, fl_stain, then the annotation
    columns (the first one is smr_vision's primary grouping) and density_category."""
    cols = [c for c in (custom_cols or []) if c not in SHEET_RESERVED]
    rows = []
    for s in samples:
        row = {'sample': s.name, 'condition': s.name, FL_STAIN_COL: s.stain}
        ann = (annotations or {}).get(s.name, {})
        for c in cols:
            v = str(ann.get(c, '') or '')
            row[c] = ('yes' if v == 'yes' else 'no') if c in (checkbox_cols or set()) else v
        if categories:
            row['density_category'] = categories.get(s.name, ('', None))[0]
        rows.append(row)
    return pd.DataFrame(rows)


def plan(experiment: str, records: list, annotations=None, custom_cols=None,
         checkbox_cols=None, categories=None, log=print) -> VitPlan | None:
    """
    Decide what the bundle holds, reading only tables (no images). Each record is
    compile_experiment's sample record (name, sample_dir, cellgrouped_path,
    mass_df_ungated, gates, pairing_df). A sample that can't be used is skipped
    with a reason; a stain sample whose raw files are missing is an error, since
    leaving it out silently would lose the stain data. Returns None if no sample
    is usable.
    """
    samples, skipped, notes = [], [], []
    frame_dtype = None
    for rec in records:
        name, hdf5 = rec['name'], rec.get('cellgrouped_path')
        stain = stain_of(annotations, custom_cols, name)
        is_stain = stain.casefold() != DEXTRAN
        if hdf5 is None:
            skipped.append((name, 'no CELLGROUPED hdf5'))
            continue
        hdf5 = Path(hdf5)
        parquet = _parquet_for(hdf5)
        if not parquet.is_file():
            skipped.append((name, f'no {parquet.name}'))
            continue
        block = 'mass' if is_stain else ('paired' if rec.get('pairing_df') is not None
                                         else None)
        if block is None:
            skipped.append((name, 'no successful pairing (no mass to go with the volume)'))
            continue
        try:
            keep, _ok = kept_cell_ids(rec.get('gates') or {}, rec.get('mass_df_ungated'),
                                      block, hdf5)
        except ValueError as exc:
            skipped.append((name, str(exc)))
            continue
        with h5py.File(hdf5, 'r') as f:
            if int(f.attrs.get('HAS_FL_CHANNEL', 0)) != 1 or 'images/fl' not in f:
                skipped.append((name, 'no FL channel (brightfield-only run)'))
                continue
            bf, fl = f['images/bf'], f['images/fl']
            if bf.shape[1:] != (W, W) or fl.shape[1:] != (2 * W, W):
                skipped.append((name, f'images are {bf.shape[1:]} / {fl.shape[1:]}, '
                                      f'not ({W}, {W}) / ({2 * W}, {W})'))
                continue
            mf = f['meta/frames']
            lost = [c for c in REQUIRED_FRAME_FIELDS + (RAW_FIELDS if is_stain else ())
                    if c not in mf.dtype.names]
            if lost:
                skipped.append((name, f'meta/frames lacks {lost}'))
                continue
            cid = mf['cell_id'][:]
            rows = np.flatnonzero(np.isin(cid, keep))
            n_total = len(cid)
            n_peaks = len(f[PEAKS]) if PEAKS in f else 0
            scale = f.attrs.get('SCALING_FACTOR')
            off = f.attrs.get('X_OFFSET')
            dt = mf.dtype
        if not len(rows):
            skipped.append((name, 'no cell passes its gates'))
            continue
        if is_stain and (scale is None or off is None):
            raise ValueError(f'{name}: stain sample but its hdf5 has no SCALING_FACTOR / '
                             f'X_OFFSET (the BF-to-FL map)')
        s = VitSample(name=name, sample_dir=Path(rec['sample_dir']), hdf5=hdf5,
                      parquet=parquet, stain=stain, rows=rows, n_frames_total=n_total,
                      cell_ids=np.unique(keep), n_peaks=n_peaks,
                      max_cell_id=int(cid.max()) if len(cid) else 0,
                      scale=None if scale is None else float(scale),
                      offset=None if off is None else float(off))
        if is_stain:
            with h5py.File(hdf5, 'r') as f:
                fids = np.unique(f['meta/frames']['src_rec_file_id'][:][rows])
            s.raw_files = _raw_files(s, fids)        # ValueError names what is missing
        if frame_dtype is None:
            frame_dtype = dt
        elif dt != frame_dtype:
            extra = sorted(set(dt.names) ^ set(frame_dtype.names))
            notes.append(f'{name}: meta/frames layout differs from the first sample'
                         + (f' (fields {extra})' if extra else ' (field types)')
                         + '; conformed to the first sample\'s')
        samples.append(s)

    if not samples:
        for name, why in skipped:
            log(f'  [skip] {name}: {why}')
        return None

    # The condition field must hold the longest sample name.
    longest = max(len(s.name.encode('utf-8')) for s in samples)
    descr = [(n, (f'S{max(longest, frame_dtype[n].itemsize)}' if n == 'condition'
                  else frame_dtype[n])) for n in frame_dtype.names]
    frame_dtype = np.dtype(descr)

    cell_off = peak_off = frame_off = 0
    for s in samples:
        s.cell_offset, s.peak_offset, s.frame_offset = cell_off, peak_off, frame_off
        cell_off += s.max_cell_id
        peak_off += s.n_peaks
        frame_off += len(s.rows)
    if cell_off >= 2 ** 31:
        raise ValueError(f'{cell_off:,} cells: too many for int32 cell ids')

    sheet = _sheet(samples, annotations, custom_cols, checkbox_cols, categories)
    dropped = [c for c in (custom_cols or []) if c in SHEET_RESERVED and c != FL_STAIN_COL]
    if dropped:
        notes.append(f'annotation column(s) {dropped} not written to samples.tsv '
                     f'(smr_vision reserves those names)')
    return VitPlan(experiment=experiment, samples=samples, skipped=skipped,
                   frame_dtype=frame_dtype, n_frames=frame_off, sheet=sheet, notes=notes)


# ---------------------------------------------------------------------------
# Write
# ---------------------------------------------------------------------------

def _conform(arr: np.ndarray, dtype: np.dtype, what: str) -> np.ndarray:
    """`arr` as `dtype`: shared fields copied (cast), missing fields zero / NaN."""
    if arr.dtype == dtype:
        return arr.copy()
    out = np.zeros(len(arr), dtype)
    for n in dtype.names:
        if n in arr.dtype.names:
            out[n] = arr[n]
        elif dtype[n].kind == 'f':
            out[n] = np.nan
    return out


def _remap_ids(arr: np.ndarray, s: VitSample) -> np.ndarray:
    """Shift a cell / peak table's ids into bundle numbering (in place)."""
    names = arr.dtype.names
    if 'cell_id' in names:
        cid = arr['cell_id']
        arr['cell_id'] = np.where(cid > 0, cid + s.cell_offset, cid)
    for n in ('cell_index', 'mass_cell_index', 'volume_cell_index'):
        if n in names:
            v = arr[n]
            arr[n] = np.where(v >= 0, v + s.cell_offset, v)
    for n in ('peak_index', 'matched_peak_index'):
        if n in names:
            v = arr[n]
            arr[n] = np.where(v >= 0, v + s.peak_offset, v)
    return arr


class _TableAppender:
    """Collects one analysis table over the samples; the first sample's dtype wins."""

    def __init__(self):
        self.dtype = None
        self.parts = []

    def add(self, arr, what, notes):
        if self.dtype is None:
            self.dtype = arr.dtype
        elif arr.dtype != self.dtype:
            notes.append(f'{what}: layout differs between samples; conformed')
        self.parts.append(_conform(arr, self.dtype, what))

    def write(self, f, path):
        if self.dtype is None:
            return
        f.create_dataset(path, data=np.concatenate(self.parts))


def _external(s: VitSample, mass_df: pd.DataFrame | None, mass_cells, density_cells):
    """Per kept cell (bundle cell_id): its matched mass-CSV row's numeric columns as
    smr_<column>, plus the density columns."""
    out = pd.DataFrame({'cell_id': mass_cells['cell_id'].astype(np.int64)})
    if mass_df is not None:
        num = mass_df.select_dtypes('number').copy()
        if 'avg_baseline' in mass_df and 'peak_time_m' in mass_df:
            num['baseline_norm'] = baseline_norm(mass_df)
        idx = mass_cells['matched_peak_index'] - s.peak_offset      # back to CSV rows
        ok = (idx >= 0) & (idx < len(num))
        for c in num.columns:
            col = np.full(len(out), np.nan)
            col[ok] = num[c].to_numpy(dtype=float)[idx[ok]]
            out[f'smr_{c}'] = col
    if density_cells is not None and len(density_cells):
        d = pd.DataFrame({n: density_cells[n] for n in DENSITY_EXTERNAL
                          if n in density_cells.dtype.names})
        d['cell_id'] = density_cells['cell_id'].astype(np.int64)
        out = out.merge(d, on='cell_id', how='left')
    for c in DENSITY_EXTERNAL:
        if c not in out:
            out[c] = np.nan
    return out


def _copy_images(src, dst, rows, start, progress=None):
    """dst[start:start+len(rows)] = src[rows], reading COPY_BLOCK source rows at a time."""
    pos = start
    i = 0
    while i < len(rows):
        lo = rows[i]
        hi = min(lo + COPY_BLOCK, src.shape[0])
        j = np.searchsorted(rows, hi, side='left')
        block = src[lo:hi]
        sel = rows[i:j] - lo
        dst[pos:pos + len(sel)] = block[sel]
        pos += len(sel)
        i = j
        if progress is not None:
            progress(i / len(rows))


def _write_parquet(plan_: VitPlan, path: Path, frame_rows: dict, log):
    """The bundle's per-frame parquet: each sample's rows for its kept frames, ids
    renumbered as in the hdf5, plus sample_name and cell_id_source."""
    def shifted(col, offset):
        """col + offset where col >= 0 (nulls and -1 'none' markers kept), same type."""
        col = pc.cast(col, pa.int64())
        return pc.if_else(pc.greater_equal(col, 0), pc.add(col, offset), col)

    def prepared(s: VitSample) -> pa.Table:
        t = pq.read_table(str(s.parquet))
        fi = t.column('frame_index').to_numpy()
        take = np.flatnonzero(np.isin(fi, s.rows))
        # Bundle frame_index = this sample's offset + rank among its kept rows.
        new_fi = s.frame_offset + np.searchsorted(s.rows, fi[take])
        order = np.argsort(new_fi, kind='stable')
        t = t.take(pa.array(take[order]))
        new_fi = new_fi[order].astype(np.int64)
        src_cid = pc.cast(t.column('cell_id'), pa.int64())

        def put(table, name, values):
            arr = values if isinstance(values, (pa.Array, pa.ChunkedArray)) else pa.array(values)
            i = table.schema.get_field_index(name)
            return (table.set_column(i, name, arr) if i >= 0
                    else table.append_column(name, arr))

        t = put(t, 'frame_index', new_fi)
        t = put(t, 'cell_id', shifted(src_cid, s.cell_offset))
        t = put(t, 'condition', pa.array([s.name] * len(t), pa.string()))
        t = put(t, 'condition_flag', pa.array(['Pass'] * len(t), pa.string()))
        for n in ('cell_index', 'mass_cell_index', 'volume_cell_index'):
            if n in t.column_names:
                t = put(t, n, shifted(t.column(n), s.cell_offset))
        if 'matched_peak_index' in t.column_names:
            t = put(t, 'matched_peak_index', shifted(t.column('matched_peak_index'),
                                                     s.peak_offset))
        t = put(t, 'sample_name', pa.array([s.name] * len(t), pa.string()))
        t = put(t, 'cell_id_source', src_cid)
        return t

    schemas = [pq.read_schema(str(s.parquet)) for s in plan_.samples]
    # Types of the columns rewritten above, then everything else unified.
    int_cols = ('frame_index', 'cell_id', 'cell_id_source', 'cell_index', 'mass_cell_index',
                'volume_cell_index', 'matched_peak_index')
    str_cols = ('condition', 'condition_flag', 'sample_name')
    unified = pa.unify_schemas(schemas, promote_options='permissive')
    fields = []
    for fld in unified:
        if fld.name in int_cols:
            fields.append(pa.field(fld.name, pa.int64()))
        elif fld.name in str_cols:
            fields.append(pa.field(fld.name, pa.string()))
        else:
            fields.append(fld)
    fixed = pa.schema([('sample_name', pa.string()), ('cell_id_source', pa.int64())])
    for fld in fixed:
        if fld.name not in unified.names:
            fields.append(fld)
    schema = pa.schema(fields)

    with pq.ParquetWriter(str(path), schema) as w:
        for s in plan_.samples:
            t = prepared(s)
            cols = []
            for fld in schema:
                if fld.name in t.column_names:
                    c = t.column(fld.name)
                    cols.append(c if c.type == fld.type else pc.cast(c, fld.type, safe=False))
                else:
                    cols.append(pa.nulls(len(t), fld.type))
            w.write_table(pa.Table.from_arrays(cols, schema=schema))
            frame_rows[s.name] = len(t)


def _write_strips(plan_: VitPlan, out: Path, frames_by_sample: dict, log, progress=None):
    """fl_strips.h5 for the stain samples (see the module docstring)."""
    width = STRIP_RIGHT - STRIP_LEFT + 1
    stains = plan_.stain_samples
    n = sum(len(s.rows) for s in stains)
    idx_dtype = np.dtype([('frame_index', '<i8'), ('cell_id', '<i4'), ('frame_in_cell', '<i4'),
                          ('sample', f'S{max(len(s.name.encode()) for s in stains)}'),
                          ('strip_x0', '<i4'), ('fl_x0', '<i4'), ('fl_cx', '<f8'),
                          ('fl_width', '<i4')])
    index = np.zeros(n, idx_dtype)
    raw_read = {}
    with h5py.File(out, 'w') as h:
        h.attrs['left'], h.attrs['right'] = STRIP_LEFT, STRIP_RIGHT
        h.attrs['fl_map'] = json.dumps({s.name: [s.scale, s.offset] for s in stains})
        strips = h.create_dataset('strips', (n, W, width), np.uint8,
                                  chunks=(256, W, width), compression='gzip',
                                  compression_opts=1)
        k0 = 0
        done = 0
        for s in stains:
            F = frames_by_sample[s.name]       # source meta/frames rows, as kept, in order
            bw, bh = int(F['bf_width'][0]), int(F['bf_height'][0])
            fw, fh = int(F['fl_width'][0]), int(F['fl_height'][0])
            for c in ('bf_width', 'bf_height', 'fl_width', 'fl_height'):
                if len(np.unique(F[c])) != 1:
                    raise ValueError(f'{s.name}: meta/frames {c} varies; one raw record '
                                     f'size is assumed')
            if bh != W or fh != W:
                raise ValueError(f'{s.name}: frames are {bh} and {fh} rows high, not {W}')
            rec = HEADER + bw * bh + fw * fh
            x0 = F['bf_crop_x0'].astype(float)
            bf_cx = x0 + F['bf_box_x0_local'] + F['bf_box_w'] / 2
            fl_cx = s.scale * bf_cx + s.offset
            fl_x0 = np.round(s.scale * (x0 + (W - 1) / 2) + s.offset - (W - 1) / 2).astype(int)
            strip_x0 = np.floor(fl_cx).astype(int) + STRIP_LEFT
            bad = (fl_x0 < strip_x0) | (fl_x0 + W > strip_x0 + width)
            if bad.any():
                raise ValueError(f'{s.name}: {int(bad.sum())} frame(s) whose FL crop falls '
                                 f'outside the strip; widen STRIP_LEFT / STRIP_RIGHT')
            sl = slice(k0, k0 + len(F))
            index['frame_index'][sl] = s.frame_offset + np.arange(len(F))
            index['cell_id'][sl] = F['cell_id'] + s.cell_offset
            index['frame_in_cell'][sl] = F['frame_in_cell']
            index['sample'][sl] = s.name.encode()
            index['strip_x0'][sl], index['fl_x0'][sl] = strip_x0, fl_x0
            index['fl_cx'][sl], index['fl_width'][sl] = fl_cx, fw

            # Frames in output order (seeks into the raw files are cheap), written
            # a chunk-sized block at a time so each compressed chunk is written once.
            fids = F['src_rec_file_id'].astype(int)
            checked = {int(fid): 0 for fid in np.unique(fids)}
            handles = {fid: open(s.raw_files[fid], 'rb') for fid in checked}
            sizes = {fid: s.raw_files[fid].stat().st_size for fid in checked}
            raw_read[s.name] = [s.raw_files[fid].name for fid in checked]
            block = 256
            try:
                with h5py.File(s.hdf5, 'r') as src:
                    bf_imgs = src['images/bf']
                    for b0 in range(0, len(F), block):
                        b1 = min(b0 + block, len(F))
                        buf = np.zeros((b1 - b0, W, width), np.uint8)
                        for j in range(b0, b1):
                            fid, r = int(fids[j]), int(F['src_rec_idx'][j])
                            name = s.raw_files[fid].name
                            if (r + 1) * rec > sizes[fid]:
                                raise ValueError(f'{name} ends before record {r}')
                            fh_ = handles[fid]
                            fh_.seek(r * rec)
                            a = np.frombuffer(fh_.read(rec), np.uint8, offset=HEADER)
                            if checked[fid] < N_VERIFY:
                                bf = a[:bw * bh].reshape(bh, bw)
                                c0 = int(F['bf_crop_x0'][j])
                                if not np.array_equal(bf[:, c0:c0 + W],
                                                      bf_imgs[int(s.rows[j])]):
                                    raise ValueError(f'{name} record {r}: BF does not match '
                                                     f'images/bf; wrong raw files')
                                checked[fid] += 1
                            fl = a[bw * bh:].reshape(fh, fw)
                            x_a = int(strip_x0[j])
                            lo, hi = max(x_a, 0), min(x_a + width, fw)
                            if hi > lo:
                                buf[j - b0, :, lo - x_a:hi - x_a] = fl[:, lo:hi]
                        strips[k0 + b0:k0 + b1] = buf
                        done += b1 - b0
                        if progress is not None:
                            progress(done / max(n, 1))
            finally:
                for fh_ in handles.values():
                    fh_.close()
            for fid, c in checked.items():
                log(f'  {s.name}: {s.raw_files[fid].name}, '
                    f'{int((fids == fid).sum()):,} FL strips, {c} BF crops match images/bf')
            k0 += len(F)
        h.create_dataset('index', data=index)
        h.attrs['raw_files'] = json.dumps(raw_read)


def write(plan_: VitPlan, out_parent: Path, records: list, log=print,
          progress=None, compression=None) -> Path:
    """Write the bundle into out_parent/<experiment>_vit_cache/ (via a temporary dir, renamed
    when complete). Returns the bundle dir. `records` supplies each sample's
    ungated mass CSV (for analysis/external/cells)."""
    def report(f, text):
        if progress is not None:
            progress(min(max(f, 0.0), 1.0), text)

    mass_by_name = {r['name']: r.get('mass_df_ungated') for r in records}
    final = out_parent / bundle_dirname(plan_.experiment)
    tmp = out_parent / (final.name + '.partial')
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    stem = f'{plan_.experiment}_CELLGROUPED'
    h5_path = tmp / f'{stem}.hdf5'
    notes = list(plan_.notes)
    n = plan_.n_frames
    stains = plan_.stain_samples
    img_share = 0.75 if not stains else 0.55

    frames_by_sample = {}
    with h5py.File(h5_path, 'w') as out:
        bf_out = out.create_dataset('images/bf', (n, W, W), np.uint8,
                                    chunks=(min(500, n), W, W),
                                    **({} if compression is None
                                       else {'compression': compression}))
        fl_out = out.create_dataset('images/fl', (n, 2 * W, W), np.uint8,
                                    chunks=(min(500, n), 2 * W, W),
                                    **({} if compression is None
                                       else {'compression': compression}))
        frames = np.zeros(n, plan_.frame_dtype)
        tables = {p: _TableAppender() for p in CELL_TABLES + (PEAKS,)}
        externals = []
        first_attrs = None
        fl_maps = set()

        for i_s, s in enumerate(plan_.samples):
            base = i_s / len(plan_.samples)
            report(img_share * base, f'Vision transformer cache: sample {i_s + 1}/'
                                     f'{len(plan_.samples)} ({s.name})')
            with h5py.File(s.hdf5, 'r') as src:
                if first_attrs is None:
                    first_attrs = dict(src.attrs)
                fl_maps.add((s.scale, s.offset))
                for key, dst in (('images/bf', bf_out), ('images/fl', fl_out)):
                    _copy_images(src[key], dst, s.rows, s.frame_offset,
                                 progress=lambda f, b=base, k=key: report(
                                     img_share * (b + (0.5 * f + (0.5 if k == 'images/fl'
                                                                  else 0))
                                                  / len(plan_.samples)),
                                     f'Vision transformer cache: copying {s.name} images'))
                mf = src['meta/frames'][:][s.rows]
                if s.is_stain:
                    frames_by_sample[s.name] = mf
                f_ = _conform(mf, plan_.frame_dtype, f'{s.name} meta/frames')
                sl = slice(s.frame_offset, s.frame_offset + len(s.rows))
                f_['frame_index'] = np.arange(sl.start, sl.stop)
                f_['cell_id'] = f_['cell_id'] + s.cell_offset
                f_['condition'] = s.name.encode('utf-8')
                f_['condition_flag'] = b'Pass'
                frames[sl] = f_

                keep = s.cell_ids
                mass_cells = None
                density_cells = None
                for path in CELL_TABLES:
                    if path not in src:
                        continue
                    t = src[path][:]
                    t = _remap_ids(t[np.isin(t['cell_id'], keep)], s)
                    tables[path].add(t, f'{s.name} {path}', notes)
                    if path == 'analysis/mass/cells':
                        mass_cells = t
                    elif path == 'analysis/density/cells':
                        density_cells = t
                if PEAKS in src:
                    p = src[PEAKS][:]
                    p = _remap_ids(p[np.isin(p['cell_id'], keep)], s)
                    tables[PEAKS].add(p, f'{s.name} {PEAKS}', notes)
                if mass_cells is not None:
                    externals.append(_external(s, mass_by_name.get(s.name), mass_cells,
                                               density_cells))

        out.create_dataset('meta/frames', data=frames)
        for path, app in tables.items():
            app.write(out, path)
        for path in CELL_TABLES:            # smr_vision checks they exist
            if path not in out:
                notes.append(f'no sample has {path}')
        if externals:
            ext = pd.concat(externals, ignore_index=True)
            cols = ['cell_id'] + [c for c in ext.columns if c != 'cell_id']
            ext = ext[cols]
            rec_dt = [('cell_id', '<i8')] + [(c, '<f8') for c in cols[1:]]
            arr = np.zeros(len(ext), rec_dt)
            for c in cols:
                arr[c] = ext[c].to_numpy()
            out.create_dataset('analysis/external/cells', data=arr)

        for k, v in (first_attrs or {}).items():
            out.attrs[k] = v
        out.attrs['SAMPLE'] = plan_.experiment
        out.attrs['SOURCE_FILE'] = plan_.experiment
        out.attrs['HAS_FL_CHANNEL'] = 1
        out.attrs['merged_from_samples'] = json.dumps([s.name for s in plan_.samples])
        out.attrs['merged_from_files'] = json.dumps([str(s.hdf5) for s in plan_.samples])
        if len(fl_maps) != 1:
            for k in ('SCALING_FACTOR', 'X_OFFSET'):
                if k in out.attrs:
                    del out.attrs[k]
            notes.append('samples have different SCALING_FACTOR / X_OFFSET; left out of '
                         'the root attributes (fl_strips.h5 has each sample\'s)')

    report(img_share, 'Vision transformer cache: writing the parquet')
    frame_rows = {}
    _write_parquet(plan_, tmp / f'{stem}_metadata.parquet', frame_rows, log)
    for s in plan_.samples:
        if frame_rows.get(s.name) != len(s.rows):
            raise ValueError(f'{s.name}: the parquet has {frame_rows.get(s.name)} rows for '
                             f'its {len(s.rows)} kept frames')

    if stains:
        report(img_share + 0.05, 'Vision transformer cache: cutting FL strips from raw files')
        _write_strips(plan_, tmp / STRIPS_NAME, frames_by_sample, log,
                      progress=lambda f: report(img_share + 0.05 + (0.93 - img_share) * f,
                                                'Vision transformer cache: cutting FL strips'))

    plan_.sheet.to_csv(tmp / SHEET_NAME, sep='\t', index=False)
    report(0.97, 'Vision transformer cache: checking')
    problems = self_check(tmp)
    for msg in notes:
        log(f'  [note] {msg}')
    if problems:
        for msg in problems:
            log(f'  [error] {msg}')
        raise ValueError(f'the vision transformer cache failed its own check '
                         f'(left in {tmp}): {problems[0]}')
    if final.exists():
        shutil.rmtree(final)
    tmp.rename(final)
    report(1.0, 'Vision transformer cache written')
    return final


def self_check(bundle: Path) -> list:
    """The bundle's internal consistency (the parts smr_vision's check relies on)."""
    problems = []
    h5s = sorted(bundle.glob('*_CELLGROUPED.hdf5'))
    if len(h5s) != 1:
        return [f'expected one *_CELLGROUPED.hdf5 in {bundle}, found {len(h5s)}']
    pq_path = h5s[0].with_name(h5s[0].name[:-len('.hdf5')] + '_metadata.parquet')
    with h5py.File(h5s[0], 'r') as f:
        n = f['images/bf'].shape[0]
        if f['images/fl'].shape[0] != n or f['meta/frames'].shape[0] != n:
            problems.append('images/bf, images/fl and meta/frames differ in length')
        mf = f['meta/frames']
        fi, cid, fic = mf['frame_index'][:], mf['cell_id'][:], mf['frame_in_cell'][:]
        if not np.array_equal(fi, np.arange(n)):
            problems.append('meta/frames frame_index is not 0..N-1')
        if pd.DataFrame({'c': cid, 'f': fic}).duplicated().any():
            problems.append('(cell_id, frame_in_cell) is not unique')
        if PEAKS in f:
            pc_ = f[PEAKS]['cell_id'][:]
            pc_ = pc_[pc_ > 0]
            if len(pc_) != len(np.unique(pc_)):
                problems.append('a cell_id is matched to more than one peak')
    t = pq.read_table(str(pq_path), columns=['frame_index', 'cell_id', 'frame_in_cell'])
    if t.num_rows != n:
        problems.append(f'the parquet has {t.num_rows} rows for {n} frames')
    elif not np.array_equal(t.column('frame_index').to_numpy(), np.arange(n)):
        problems.append('parquet frame_index is not 0..N-1 in row order')
    elif not np.array_equal(t.column('cell_id').to_numpy(), cid):
        problems.append('parquet cell_id differs from meta/frames')
    strips = bundle / STRIPS_NAME
    if strips.exists():
        with h5py.File(strips, 'r') as f:
            idx = f['index'][:]
            if f['strips'].shape[0] != len(idx):
                problems.append('fl_strips.h5 strips and index differ in length')
            if len(idx) and not np.array_equal(cid[idx['frame_index']], idx['cell_id']):
                problems.append('fl_strips.h5 cell_id differs from meta/frames')
    return problems


def summary_text(bundle: Path) -> str:
    """One line for the wizard's summary: frames, samples and size."""
    h5s = sorted(bundle.glob('*_CELLGROUPED.hdf5'))
    if not h5s:
        return 'not written'
    with h5py.File(h5s[0], 'r') as f:
        n = f['images/bf'].shape[0]
        samples = json.loads(f.attrs.get('merged_from_samples', '[]'))
    size = sum(p.stat().st_size for p in bundle.iterdir() if p.is_file())
    stain = ' + FL strips' if (bundle / STRIPS_NAME).exists() else ''
    return f'{len(samples)} samples, {n:,} frames{stain}, {size / 1e9:.1f} GB'
