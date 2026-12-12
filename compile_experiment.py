"""
compile_experiment.py

Automatically discovers and compiles all per-sample data for an experiment
into an Excel workbook (experiment_data.xlsx) plus a concatenated VQ-VAE crop
cache. Given a superdir, it walks each sample subdir, finds every known data
type (BM mass, iFXM volume, pairing, gating, crops), loads them, and writes a
structured output. Before writing, a spreadsheet-style GUI annotates the
samples (custom meta_ columns, optionally auto-detected from the sample names
— see sample_name_parser.py) and, with --coulter, associates Coulter columns.

Recognised sub-subdir types (all optional; most-recent used if multiple exist):
    *_mass_results          — mass CSV with mass_pg column
    *_imaging_fxm_results   — *_CELLGROUPED.hdf5, plus the *_CELLGROUPED.pt
                               crop cache (+ its metadata parquet), directly
                               in the results dir. Older runs from before
                               SMRFXMAnalysis flattened its output nest these
                               under a stage2_analysis/ subdir instead; both
                               layouts are checked.
    <timestamp>_gating      — <sample>_gate.yaml written by
                               gate_experiments_inplace.py (format in
                               gating/gates.py): lower/upper per attribute for
                               any of mass_pg, baseline_norm, bl_slope,
                               node_dev_mean, volume_fl. The older separate
                               *_bm_gating / *_ifxm-vol_gating folders are no
                               longer read (a warning is printed if a sample
                               has only those).

Gating:
    Every tabular block written to the workbook holds only the cells passing
    the logical AND of every gate in the sample's gate file:
      MASS   the four mass-table gates, on the mass CSV (baseline_norm is
             computed over the full, ungated table, as at gating time).
      PAIRED the same mass-table verdict, looked up on each matched cell's
             mass CSV row via analysis/density/cells' matched_peak_index,
             AND the volume_fl gate.
      VOLUME the volume_fl gate.
      CACHE  the concatenated VQ-VAE crop cache (.pt + parquet) holds the
             crops of exactly the cells the workbook keeps, by cell: a crop
             (one frame) is kept iff its cell_id is in the sample's PAIRED
             block (a successful pairing, status_code == 'ok', passing the
             PAIRED rule above), or, for a sample whose workbook block is
             VOLUME, a successful volume passing the VOLUME rule. So cells
             that failed pairing or volume lose their crops, gate file or
             not. A sample whose cache can't be filtered is left out of the
             merge rather than merged unfiltered.
    A sample with no gate file is written ungated (has_gate = False in the
    metadata sheet). The gate bounds themselves go in the metadata sheet's
    gate_<attr>_lower / gate_<attr>_upper columns, and the per-block
    n_<block>_ungated / n_<block>_gated counts (n_vqvae_* = crop rows; its
    "gated" count is the crops kept after both the status filter and the
    gates, which the console line breaks down).

The legacy *_ProcessedVolumes.csv (imaging_fxm_results) and
*_pairing_results/*_PairedSMRVolumes.csv sources are deprecated and no longer
read; every sample is expected to carry a *_CELLGROUPED.hdf5.

Pairing resolution:
    *_CELLGROUPED.hdf5's analysis/density/cells table, kept only where
    status_code == 'ok' (unpaired cells — unmatched mass, invalid volume,
    etc. — are dropped; only fully-matched cells are worth keeping). Mirrored
    essentially verbatim — every field of the row, including
    cell_density_g_per_mL (the ABSOLUTE density, computed directly by the
    hdf5's own media_density_g_per_mL) and volume_fl (already calibrated, in
    femtoliters). This is also where volume data is detected: a sample whose
    hdf5 paired successfully has volume_fl on every PAIRED row, so it is
    reported as having volume in the metadata sheet. For an FXM-only run with
    no SMR mass to pair against (so the hdf5 never got a
    analysis/density/cells table), volume instead lands in a standalone
    VOLUME block read straight from the hdf5's analysis/volume/cells table
    (see _load_cellgrouped_volume), and that is what counts as volume data
    for such a sample. A sample with neither gets no pairing key and no
    volume data.

Optional Coulter association (--coulter <csv>):
    The annotation GUI gains a coulter_col column that associates each sample
    having volume data with a Coulter Counter column, recorded verbatim in the
    metadata sheet's coulter_column field. It is a label only: no calibration
    factor is derived, no Coulter volume is read, and FXM volumes are never
    rescaled. Leaving rows unassigned is fine.

Output:
    <superdir>/YYYYMMDD.HHMMSS_compiled/
        experiment_data.xlsx — shareable workbook (one sheet per sample)
        <experiment>_vit_cache/ — the vision transformer cache (default on; --no-vit):
                               every sample's gated cells merged into one
                               smr_vision input (CELLGROUPED hdf5 + metadata
                               parquet + samples.tsv, and fl_strips.h5 for stain
                               samples). See vit_cache.py.
        concat_vqvae_cache.pt                  — every discovered sample's stage-2
        concat_vqvae_cache_metadata.parquet      VQ-VAE crop cache, gated (see
                                                 Gating) and concatenated
                                                 (default off; --vqvae)

Stain samples: an annotation column named fl_stain marks a sample whose FL
channel held a cell stain (or nothing) instead of dextran (empty or 'dextran'
= dextran). Such a sample has no volume, so the vision transformer cache keeps
its cells with a matched SMR mass passing the mass gates (no volume gate), and
cuts their FL strips from the raw *_VolumeImages_NNN.bin files.

Images are carried by the crop-cache pair alone. Earlier versions also wrote an
images.h5 of full per-transit BF frames read from the stage-1 CELLGROUPED file;
that is gone, so the field of view outside each crop is no longer compiled. The
pair is written by concat_vqvae_caches.py, which is imported rather than shelled
out to. Every row carries `experiment`, `sample_name` and `cache_row`, so
`sample_name` joins the parquet back to the metadata sheet and `cache_row`
indexes axis 0 of the tensors. The parquet's `cell_id` is made unique across
samples, as the string '<sample_name>_<cell_id>' (the form VAEImagingAnalysis
keys its per-cell split and clustering on). The hdf5's own per-sample integer
is kept as `cell_id_source`, which is what the workbook's pair_cell_id /
vol_cell_id hold, so a crop joins to its sheet row on (sample_name,
cell_id_source). Gating (_gate_cache_rows) reads the source parquets, so it
still matches on the integer. Samples without a cache are simply absent;
without --vqvae (the default) the pair is not written.

experiment_data.xlsx layout:
    metadata sheet   — one row per sample; sample_name, sheet_name (the sample's
                       worksheet name), hdf5_key, has_* flags,
                       density_category / category_mean_density (from
                       <superdir>/density_categories.json: the sample's
                       category and its mean density in g/mL, the media
                       density imaging was analysed at; the mean is NaN for
                       Skip, both are blank for a sample in no category),
                       gate bounds
                       (gate_<attr>_lower/upper, NaN where not gated), per-block
                       n_<block>_ungated / n_<block>_gated cell counts,
                       coulter_column (when --coulter is used), plus any custom
                       annotation columns added in the GUI, each written as
                       meta_<column name> (e.g. meta_is_activated) so they're
                       identifiable among the structural/gate columns.
    <one sheet per sample> — up to three independent, side-by-side blocks
                       separated by a single blank spacer column, with a
                       single header row. Columns are prefixed so the blocks
                       can be split again in code (df.filter(like='pair_')
                       etc.):
                         MASS   (mass_) every SMR cell: mass_pg (+ other mass cols;
                                        mass_cell_id = the imaged cell matched
                                        to the peak, from analysis/mass/cells,
                                        when there is a CELLGROUPED hdf5)
                         PAIRED (pair_) matched cells only (status_code=='ok'
                                        in analysis/density/cells), every
                                        field of that hdf5 row mirrored
                                        verbatim — including volume_fl
                                        (calibrated, femtoliters) and
                                        cell_density_g_per_mL (ABSOLUTE
                                        density; see "Pairing resolution"
                                        above)
                         VOLUME (vol_)  only present for an FXM-only sample
                                        with no SMR mass to pair against:
                                        every field of the hdf5's
                                        analysis/volume/cells row
                       Blocks are independent distributions (row N of one is
                       unrelated to row N of another). buoyant_density is RELATIVE
                       (add the experiment baseline for absolute g/mL) except
                       where cell_density_g_per_mL is present alongside it —
                       that column is already absolute.
    pairing sheet    — only when run pairing was used (the embedded page's
                       pair_runs, i.e. the analysis wizard's D2O-paired run) and
                       some sample got a group or run type: runs of one
                       biological sample in different fluids. Columns
                       group_id, run_type (h2o / d2o / optiprep),
                       sample_name, sheet_name, n_in_group,
                       density_category, category_mean_density; unpaired samples
                       are absent, or listed with an empty group_id if they
                       have a run type. See run_pairing.py.
    README sheet     — units, block meaning, and a pandas read recipe.

hdf5_key in the metadata sheet replaces - and . with _ so HDF5 key rules are
satisfied. The original sample directory name is preserved alongside it.

Usage:
    python compile_experiment.py <superdir>
    python compile_experiment.py <superdir> --coulter <coulter_csv>
    python compile_experiment.py <superdir> --vqvae       # also the VQ-VAE crop cache
    python compile_experiment.py <superdir> --no-vit      # no vision transformer cache
"""
import argparse
import json
import re
import sys
import queue
import threading
from datetime import datetime
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from fsutil import is_appledouble
from gating.gates import (GATE_KEYS, MASS_GATE_COLUMNS, MASS_GATE_KEYS,
                          VOLUME_GATE_KEY, find_gate_file, has_legacy_gate_dirs,
                          load_gate_file, mass_gate_mask, range_mask)

# The VQ-VAE crop-cache concatenator, reused so the pair written here is
# byte-identical to what `python concat_vqvae_caches.py <superdir>` produces.
# It imports no torch and no GUI, so this costs nothing at import time.
import concat_vqvae_caches as cvc
import density_categories
import run_pairing
import tk_gc
import vit_cache


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_cli_args() -> tuple[Path, Path | None, bool, bool]:
    parser = argparse.ArgumentParser(
        description="Compile per-sample experiment data into a shareable workbook."
    )
    parser.add_argument('superdir', type=str,
                        help='Path to the experiment superdir')
    parser.add_argument('--coulter', type=str, default=None, metavar='CSV',
                        help='Coulter Counter CSV. Only its column names are '
                             'used: they populate a picker in the annotation '
                             'GUI so each sample can be associated with a '
                             'Coulter column, recorded as a label in the '
                             'metadata sheet. Volumes are not calibrated.')
    # The same defaults as the analysis wizard's "ML caches" choice: the vision
    # transformer cache on, the VQ-VAE crop cache off.
    parser.add_argument('--vqvae', action=argparse.BooleanOptionalAction, default=False,
                        help='Write the concatenated VQ-VAE crop cache '
                             '(concat_vqvae_cache.pt + its metadata parquet; '
                             'default: no). The merge streams every sample\'s '
                             'stage-2 cache, so the output can be many gigabytes.')
    parser.add_argument('--vit', action=argparse.BooleanOptionalAction, default=True,
                        help='Write the vision transformer cache (<experiment>_vit_cache/: a '
                             'merged CELLGROUPED hdf5 + parquet + samples.tsv for '
                             'smr_vision; default: yes).')
    args = parser.parse_args()
    p = Path(args.superdir)
    if not p.is_dir():
        raise FileNotFoundError(f"Directory not found: {p}")
    coulter_path = None
    if args.coulter is not None:
        coulter_path = Path(args.coulter)
        if not coulter_path.is_file():
            raise FileNotFoundError(f"Coulter file not found: {coulter_path}")
    return p, coulter_path, args.vqvae, args.vit


# ---------------------------------------------------------------------------
# Key sanitisation
# ---------------------------------------------------------------------------

def _safe_key(name: str) -> str:
    """Replace characters invalid in HDF5 key names (- and .) with _."""
    return re.sub(r'[-.]', '_', name)


def _safe_sheet_name(name: str, taken: set) -> str:
    """
    Return an Excel-legal worksheet name for `name`, unique against `taken`.

    Excel sheet names must be <=31 chars and may not contain : \\ / ? * [ ].
    Invalid characters are replaced with '_' and the name is truncated to 31
    chars; collisions are disambiguated with a '~N' suffix. `taken` holds the
    lowercased names already used (Excel treats sheet names case-insensitively);
    the chosen name's lowercase form is added to it before returning.
    """
    cleaned = re.sub(r'[:\\/?*\[\]]', '_', name).strip() or 'sample'
    candidate = cleaned[:31]
    if candidate.lower() not in taken:
        taken.add(candidate.lower())
        return candidate
    # Disambiguate: append ~1, ~2, ... keeping the total <= 31 chars.
    n = 1
    while True:
        suffix = f'~{n}'
        candidate = cleaned[:31 - len(suffix)] + suffix
        if candidate.lower() not in taken:
            taken.add(candidate.lower())
            return candidate
        n += 1


# ---------------------------------------------------------------------------
# Per-sample discovery
# ---------------------------------------------------------------------------

def _last_matching_dir(parent: Path, pattern: re.Pattern) -> Path | None:
    """Return the lexicographically last subdir whose name matches pattern."""
    matches = sorted(
        d for d in parent.iterdir()
        if d.is_dir() and not is_appledouble(d) and pattern.search(d.name)
    )
    return matches[-1] if matches else None


def _resolve_stage2_dir(run_dir: Path) -> Path:
    """
    Where a run's stage-2 artifacts (the CELLGROUPED hdf5, the crop cache) live.

    Current SMRFXMAnalysis writes them directly in run_dir. Runs analyzed before
    the stage1/stage2 split was dropped still have them under stage2_analysis/.
    """
    stage2 = run_dir / 'stage2_analysis'
    return stage2 if stage2.is_dir() else run_dir


def _discover_sample(sample_dir: Path) -> dict:
    """
    Locate the relevant file path for each known data type inside sample_dir.

    Returns a dict with keys:
        mass_path, cellgrouped_path, gate_path
    Any key whose source is absent is set to None.

    The legacy *_ProcessedVolumes.csv and *_pairing_results/*_PairedSMRVolumes
    .csv sources are deprecated and deliberately not looked up any more: every
    sample's volume/pairing data is expected to live in its *_CELLGROUPED.hdf5.
    The stage-1 CELLGROUPED hdf5 and its Hdf5PathIndex.csv are also not looked
    up: images now come from the stage-2 crop cache alone, which
    concat_vqvae_caches finds for itself.
    """
    paths = {
        'mass_path':        None,
        'cellgrouped_path': None,
        'gate_path':        None,
    }

    # --- mass_results ---
    mass_dir = _last_matching_dir(sample_dir, re.compile(r'_mass_results$'))
    if mass_dir is not None:
        for f in sorted(mass_dir.iterdir()):
            if (f.is_file() and not is_appledouble(f) and f.suffix == '.csv'
                    and not f.name.startswith('curation_index')):
                try:
                    hdr = pd.read_csv(f, nrows=0)
                except Exception:
                    continue
                if 'mass_pg' in hdr.columns:
                    paths['mass_path'] = f
                    break

    # --- imaging_fxm_results ---
    # Per-cell mass/volume/density tables live in *_CELLGROUPED.hdf5.
    fxm_dir = _last_matching_dir(sample_dir, re.compile(r'_imaging_fxm_results$'))
    if fxm_dir is not None:
        stage2 = _resolve_stage2_dir(fxm_dir)
        for f in stage2.iterdir():
            if (f.is_file() and not is_appledouble(f)
                    and f.name.endswith('_CELLGROUPED.hdf5')):
                paths['cellgrouped_path'] = f
                break

    # --- gating ---
    paths['gate_path'] = find_gate_file(sample_dir)

    return paths


# ---------------------------------------------------------------------------
# Per-type loaders
# ---------------------------------------------------------------------------

def _matched_mass_keep(idx: np.ndarray, mass_keep: np.ndarray):
    """
    (passed, valid) for cells matched to mass-CSV rows by matched_peak_index:
    valid = the index points at a mass row (unmatched cells carry -1), passed =
    valid and that mass row passes the mass-table gates (mass_keep).
    """
    return vit_cache.matched_mass_keep(idx, mass_keep)


def _gate_cache_rows(gates: dict, mass_df, block: str | None,
                     cellgrouped_path: Path | None, src) -> tuple[np.ndarray, int]:
    """
    Per-row keep mask for a sample's crop cache, so its crops are those of the
    cells the workbook keeps: a cache row (one frame) is kept iff its cell_id
    belongs to a cell in the sample's workbook block that passes its gates,
    evaluated on the CELLGROUPED hdf5's per-cell table the same way
    _load_density_pairing / _load_cellgrouped_volume and _apply_gates
    build that block —

      block 'paired' (the sample has a PAIRED block): analysis/density/cells;
        status_code == 'ok' (a successful pairing) AND volume_fl within the
        volume gate AND, given mass-table gates, the cell's matched_peak_index
        mass-CSV row passing them.
      block 'volume' (a VOLUME block): analysis/volume/cells; status_code ==
        'ok' (a successful volume) AND the volume gate.
      block None (no tabular block; only reached with gates): analysis/
        volume/cells, volume gate only.

    So a cell that failed pairing, or whose volume failed, loses its crops
    even when the sample has no gate file (`gates` empty). NaN values fail
    any gate they're tested by. `mass_df` must be the full, ungated mass
    table. Returns (keep, n_status_dropped): n_status_dropped counts the rows
    removed by the status filter alone, before any gate. Raises ValueError if
    the mask can't be evaluated.
    """
    if cellgrouped_path is None:
        raise ValueError('no CELLGROUPED hdf5 to evaluate the gates on')
    # The cell rule is shared with the vision transformer cache (vit_cache.py).
    kept, status_ok = vit_cache.kept_cell_ids(gates, mass_df, block, cellgrouped_path)

    cache_ids = pq.read_table(str(src.parquet_path), columns=['cell_id']) \
                  .column('cell_id').to_numpy()
    n_status_dropped = int((~np.isin(cache_ids, status_ok)).sum())
    return np.isin(cache_ids, kept), n_status_dropped


def _apply_gates(name: str, gates: dict, mass_df, pairing_df, volume_df):
    """
    Filter each block's cells to the AND of every gate (see "Gating" in the
    module docstring). Returns (mass_df, pairing_df, volume_df, counts), where
    counts maps block -> (n_ungated, n_gated) for each block present.
    """
    counts = {}
    mass_gates = {k: g for k, g in gates.items() if k in MASS_GATE_KEYS}
    vol_gate = gates.get(VOLUME_GATE_KEY)

    mass_keep = None
    if mass_df is not None:
        missing = [c for c in MASS_GATE_COLUMNS if c not in mass_df.columns]
        if mass_gates and missing:
            raise ValueError(f"{name}: mass CSV is missing column(s) "
                             f"{', '.join(missing)} needed by its gates")
        mass_keep = mass_gate_mask(mass_df, mass_gates)
        counts['mass'] = (len(mass_df), int(mass_keep.sum()))
        mass_df = mass_df[mass_keep]

    if pairing_df is not None:
        keep = range_mask(pairing_df['volume_fl'], vol_gate)
        if mass_gates:
            if mass_keep is None:
                raise ValueError(f"{name}: has mass-table gates and paired cells "
                                 f"but no mass CSV to evaluate them on")
            passed, valid = _matched_mass_keep(
                pairing_df['matched_peak_index'].to_numpy(), mass_keep)
            if not valid.all():
                print(f"  [warn] {name}: {int((~valid).sum())} paired cell(s) "
                      f"have a matched_peak_index outside the mass CSV; dropped")
            keep &= passed
        counts['paired'] = (len(pairing_df), int(keep.sum()))
        pairing_df = pairing_df[keep]

    if volume_df is not None:
        keep = range_mask(volume_df['volume_fl'], vol_gate)
        counts['volume'] = (len(volume_df), int(keep.sum()))
        volume_df = volume_df[keep]

    return mass_df, pairing_df, volume_df, counts


def _load_coulter(path: Path) -> pd.DataFrame:
    """
    Load Coulter CSV: columns = sample names, rows = per-cell volumes in fL.

    Only the column names are consumed — they fill the association picker in the
    annotation GUI. The per-cell volumes are read but unused, since nothing is
    computed from the Coulter distribution any more.
    """
    return pd.read_csv(path)


def _load_density_pairing(hdf5_path: Path) -> pd.DataFrame | None:
    """
    Read the PAIRED distribution out of a *_CELLGROUPED.hdf5's
    analysis/density/cells table, mirroring the row essentially verbatim
    rather than hand-picking a few fields.

    Only cells whose status_code is 'ok' are kept — every other status
    (unmatched_mass, invalid_volume, ...) means mass/volume/density were not
    all successfully computed for that cell, so it is dropped rather than
    written with partial or NaN fields.

    Every field of the table is carried through (cell_density_g_per_mL — the
    ABSOLUTE density the hdf5 computed directly from its own
    media_density_g_per_mL — included, unlike the legacy PAIRED block, which
    only ever had the relative buoyant_density), except:
      - matched_peak_mass_pg -> mass_pg, buoyant_density_g_per_mL ->
        buoyant_density: renamed so this source lines up with the same-named
        columns the legacy CSV pairing sources use (downstream consumers,
        e.g. the plotting toolkit, key off mass_pg/buoyant_density).
      - status_code/status_text: decoded from bytes to str.
    Volume here (volume_fl) is analysis/volume/cells' calibrated value, not
    the legacy raw-AU volume_au — the two are different quantities and are
    never mixed in one sample's PAIRED block.
    """
    try:
        with h5py.File(hdf5_path, 'r') as f:
            if 'analysis/density/cells' not in f:
                # No SMR mass was ever paired against this run's FXM volume
                # (e.g. an FXM-only calibration run), so SMRFXMAnalysis never
                # wrote a density table. Not an error — see
                # _load_cellgrouped_volume for the volume-only fallback.
                return None
            cells = f['analysis/density/cells'][:]
    except Exception as exc:
        print(f"  [warn] could not read {hdf5_path.name}: {exc}")
        return None

    ok = cells[cells['status_code'] == b'ok']
    if ok.size == 0:
        return None

    df = pd.DataFrame({name: ok[name] for name in ok.dtype.names})
    df['status_code'] = df['status_code'].str.decode('utf-8')
    df['status_text'] = df['status_text'].str.decode('utf-8')
    return df.rename(columns={
        'matched_peak_mass_pg':     'mass_pg',
        'buoyant_density_g_per_mL': 'buoyant_density',
    })


def _load_cellgrouped_volume(hdf5_path: Path) -> pd.DataFrame | None:
    """
    Read the VOLUME block out of a *_CELLGROUPED.hdf5's analysis/volume/cells
    table, for samples with FXM volume data but no SMR mass to pair against
    (so analysis/density/cells was never written — see _load_density_pairing,
    which is tried first and takes priority whenever pairing succeeded).

    Mirrors the row essentially verbatim, like _load_density_pairing, keeping
    only status_code == 'ok' cells (every other status, e.g.
    no_valid_roi_frames, means volume was not successfully computed for that
    cell).
    """
    try:
        with h5py.File(hdf5_path, 'r') as f:
            if 'analysis/volume/cells' not in f:
                return None
            cells = f['analysis/volume/cells'][:]
    except Exception as exc:
        print(f"  [warn] could not read {hdf5_path.name}: {exc}")
        return None

    ok = cells[cells['status_code'] == b'ok']
    if ok.size == 0:
        return None

    df = pd.DataFrame({name: ok[name] for name in ok.dtype.names})
    for col in ('status_code', 'status_text', 'ordering_method'):
        if col in df.columns:
            df[col] = df[col].str.decode('utf-8')
    return df




# ---------------------------------------------------------------------------
# Main compilation
# ---------------------------------------------------------------------------

def compile_experiment(superdir: Path) -> list[dict]:
    """
    Walk every sample subdir, discover data, and return a list of sample
    records with loaded DataFrames ready for writing.
    """
    sample_records = []

    for sample_dir in sorted(superdir.iterdir()):
        if not sample_dir.is_dir():
            continue
        paths = _discover_sample(sample_dir)

        # The stage-2 VQ-VAE crop cache, if this sample has one. Looked up
        # through concat_vqvae_caches so the run-directory choice matches what
        # the standalone script would make. Discovery is metadata-only; the
        # tensors are not touched until the merge writes them.
        vqvae_src = cvc._sample_cache(
            superdir.name, sample_dir,
            lambda msg: print(f"  [warn] {msg}"))

        # Skip dirs that look like output dirs (no recognised data). A crop
        # cache counts as data, so a stage-2-only sample is still compiled.
        if all(v is None for v in paths.values()) and vqvae_src is None:
            continue

        name = sample_dir.name

        # Load each data type
        mass_df = None
        if paths['mass_path'] is not None:
            try:
                mass_df = pd.read_csv(paths['mass_path'])
            except Exception as exc:
                print(f"  [warn] {name}: could not read mass CSV: {exc}")

        # Pairing comes solely from the CELLGROUPED hdf5's
        # analysis/density/cells table now (status_code == 'ok' rows only —
        # unpaired cells are dropped, which is the intended behavior).
        pairing_df = None
        if paths['cellgrouped_path'] is not None:
            pairing_df = _load_density_pairing(paths['cellgrouped_path'])

        # A CELLGROUPED hdf5 with no mass to pair against (e.g. an FXM-only
        # calibration run) never gets a density/cells table, but still holds
        # volume data under analysis/volume/cells — pull it in as a
        # standalone VOLUME block instead. This, or a successful pairing
        # above (whose rows already carry volume_fl), is what counts as
        # volume data being detected for a sample.
        volume_df = None
        if pairing_df is None and paths['cellgrouped_path'] is not None:
            volume_df = _load_cellgrouped_volume(paths['cellgrouped_path'])

        # Gates: an unreadable gate file is fatal rather than silently
        # compiling that sample ungated.
        gates = None
        if paths['gate_path'] is not None:
            try:
                gates = load_gate_file(paths['gate_path'])
            except Exception as exc:
                raise ValueError(f"{name}: could not read gate file "
                                 f"{paths['gate_path']}: {exc}") from exc
        elif has_legacy_gate_dirs(sample_dir):
            print(f"  [warn] {name}: only old-format *_bm_gating / "
                  f"*_ifxm-vol_gating folders found; these are no longer "
                  f"read — re-run gate_experiments_inplace.py. Compiling "
                  f"UNGATED.")
        mass_df_ungated = mass_df
        mass_df, pairing_df, volume_df, gate_counts = _apply_gates(
            name, gates or {}, mass_df, pairing_df, volume_df)

        # Filter the crop cache to the cells the workbook keeps: the block's
        # own status filter (successful pairing / volume) plus the gates, by
        # cell. Applied whenever there is a block, gated or not. A cache whose
        # filter can't be evaluated is left out rather than merged unfiltered.
        cache_block = ('paired' if pairing_df is not None
                       else 'volume' if volume_df is not None else None)
        vqvae_drops = None
        if vqvae_src is not None and (gates or cache_block is not None):
            try:
                vqvae_src.row_keep, n_status = _gate_cache_rows(
                    gates or {}, mass_df_ungated, cache_block,
                    paths['cellgrouped_path'], vqvae_src)
                n_rows = len(vqvae_src.row_keep)
                n_kept = int(vqvae_src.row_keep.sum())
                gate_counts['vqvae'] = (n_rows, n_kept)
                vqvae_drops = (n_status, n_rows - n_kept - n_status)
            except Exception as exc:
                print(f"  [warn] {name}: could not filter the crop cache "
                      f"({exc}); leaving it out of the merge")
                vqvae_src = None

        def _tick(val):
            return 'ok' if val is not None else '--'

        has_volume = pairing_df is not None or volume_df is not None

        def _count(blk, n0, n1):
            text = f"{blk} {n0}->{n1}"
            if blk == 'vqvae' and vqvae_drops is not None:
                failed = 'unpaired' if cache_block == 'paired' else 'failed volume'
                text += f" ({failed} -{vqvae_drops[0]}, gates -{vqvae_drops[1]})"
            return text

        kept = '  '.join(_count(blk, n0, n1) for blk, (n0, n1) in gate_counts.items())
        print(
            f"[{name}]"
            f"  mass={_tick(mass_df)}"
            f"  volume={'ok' if has_volume else '--'}"
            f"  pairing={_tick(pairing_df)}"
            f"  gate={'--' if gates is None else ', '.join(gates) or 'none set'}"
            f"  vqvae={'ok' if vqvae_src is not None else '--'}"
            + (f"\n    kept: {kept}" if gate_counts else '')
        )

        sample_records.append({
            'name':        name,
            'sample_dir':  sample_dir,
            # Kept for the vision transformer cache, which applies its cell rule
            # (stain samples differ) only once annotations are known.
            'cellgrouped_path': paths['cellgrouped_path'],
            'mass_df_ungated':  mass_df_ungated,
            'mass_df':     mass_df,
            'volume_df':   volume_df,
            'has_volume':  has_volume,
            'pairing_df':  pairing_df,
            'gates':       gates,
            'gate_counts': gate_counts,
            'vqvae_src':   vqvae_src,
        })

    return sample_records


# ---------------------------------------------------------------------------
# Annotation + Coulter association GUI
# ---------------------------------------------------------------------------

ANNOTATIONS_FILENAME = 'compile_annotations.json'
_COMPILED_DIR_RE = re.compile(r'^\d{8}[._]\d{6}_compiled$')


def _annotation_sources(superdir: Path) -> tuple[Path, Path | None]:
    """(compile_annotations.json path, the newest *_compiled dir's
    experiment_data.xlsx or None) — CompileAnnotationWindow's state_path /
    seed_xlsx."""
    compiled = sorted(d for d in superdir.iterdir()
                      if d.is_dir() and _COMPILED_DIR_RE.match(d.name))
    seed = compiled[-1] / 'experiment_data.xlsx' if compiled else None
    return superdir / ANNOTATIONS_FILENAME, (seed if seed and seed.is_file() else None)


def _annotations_from_workbook(xlsx_path: Path) -> dict | None:
    """
    Annotation state (CompileAnnotationWindow's compile_annotations.json
    shape) recovered from a compiled workbook's metadata sheet: its meta_
    columns (a column holding only yes/no becomes a checkbox column), row
    order and coulter_column. None if the sheet can't be read.
    """
    try:
        meta = pd.read_excel(xlsx_path, sheet_name='metadata')
    except Exception as exc:
        print(f"  [warn] could not read annotations from {xlsx_path}: {exc}")
        return None
    if 'sample_name' not in meta.columns:
        return None

    def text(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return ''
        if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
            return '%.10g' % v
        return str(v).strip()

    cols, checkbox = [], set()
    for c in meta.columns:
        if not str(c).startswith('meta_'):
            continue
        name = str(c)[len('meta_'):]
        cols.append(name)
        vals = {text(v).lower() for v in meta[c]} - {''}
        if vals and vals <= {'yes', 'no'}:
            checkbox.add(name)
    values = {}
    for _, row in meta.iterrows():
        values[str(row['sample_name'])] = {
            name: (('yes' if text(row[f'meta_{name}']).lower() == 'yes' else '')
                   if name in checkbox else text(row[f'meta_{name}']))
            for name in cols}
    coulter = {}
    if 'coulter_column' in meta.columns:
        coulter = {str(r['sample_name']): text(r['coulter_column'])
                   for _, r in meta.iterrows() if text(r['coulter_column'])}
    return {'custom_cols': cols, 'checkbox_cols': sorted(checkbox), 'column_sources': {},
            'order': [str(s) for s in meta['sample_name']], 'values': values,
            'coulter': coulter}


class CompileAnnotationWindow(ttk.Frame):
    """
    Spreadsheet-style GUI over every discovered sample.

    Fixed columns:
        sample       — sample directory name (read-only).
        coulter_col  — present only when a Coulter CSV was supplied. An in-place
                       readonly Combobox associates each *volume* sample with a
                       Coulter column; mass-only rows show '—' and are skipped.
                       The association is recorded in the metadata sheet and
                       nothing is computed from it, so leaving rows unassigned is
                       fine and Done is always available.

    Plus any number of user-added annotation columns (free-text or yes/no
    checkbox), edited in place, with bulk "Set Cells", add/remove-column and
    row reordering — mirroring annotate_coulter_samples.py.

    A ttk.Frame so it can be packed into any parent widget — a throwaway
    standalone root or a page of a larger embedding application. Rather than
    blocking until closed and exposing results as instance attributes, it
    reports through the `on_result` callback:

        on_result(completed, pairing, annotations, custom_cols,
                  checkbox_cols, ordered_samples)

    called once, when the Done button is clicked (completed=True; see
    _finish) with:
        pairing          {sample_name: coulter_col}  ('' if unset)
        annotations      {sample_name: {col: value}}
        custom_cols      ordered annotation column names
        checkbox_cols    set of annotation columns that are checkboxes
        ordered_samples  sample names in final (possibly reordered) order

    A standalone caller that also wants "closing the window without Done
    still compiles, just without annotations" (the historical behavior of
    this script) should bind WM_DELETE_WINDOW on its own root to this
    instance's handle_close() method, which calls on_result(False, {}, {},
    [], set(), <original sample order>) — see main().

    "Auto-detect from names…" opens auto_metadata_dialog.AutoMetadataDialog,
    which proposes columns parsed from the sample names (sample_name_parser);
    its Apply adds/fills them here as one undoable step. `column_sources`
    ({column: parser rule}) records which columns came from it, for the
    workbook's README sheet. `auto_detect_on_open` opens that dialog as soon
    as the table appears (the analysis wizard does) — unless annotations were
    restored, see below.

    Persistence: with `state_path` (compile_annotations.json in the
    experiment dir), every change — cell edits, Set Cells, columns added /
    removed, auto-detect, Undo, row order — is saved there, and a new window
    restores it, so re-compiling (e.g. after re-gating) doesn't mean
    re-annotating. Samples no longer present are dropped, new ones start
    blank. With no saved file, `seed_xlsx` (the previous compile's
    experiment_data.xlsx) seeds the table from its metadata sheet's meta_
    columns (yes/no-only columns become checkboxes) and coulter_column.
    """

    def __init__(self, parent: tk.Widget, sample_names: list,
                 volume_names, coulter_cols: list, on_result=None,
                 auto_detect_on_open: bool = False,
                 state_path: Path | None = None,
                 seed_xlsx: Path | None = None,
                 done_text: str = 'Done'):
        super().__init__(parent)
        self._on_result = on_result
        self._done_text = done_text
        self._state_path = Path(state_path) if state_path else None
        self._save_job = None
        self._samples = list(sample_names)
        self._volume_names = set(volume_names)
        self._coulter_cols = list(coulter_cols)
        self._has_coulter = bool(coulter_cols)

        self._custom_cols: list = []
        self._checkbox_cols: set = set()
        self._active_editor = None
        self._vlines: list = []
        self._last_col = None
        self.column_sources: dict = {}

        # Undo history: each entry is a list of (sample, col, old_value) tuples
        # describing the cells a single action changed, so one action (a cell
        # edit or a bulk Set Cells) is undone atomically — or, for an
        # auto-detect Apply, a dict {'cells': [...], 'added_cols': [...]} whose
        # undo also removes the columns it added.
        self._undo_stack: list = []

        # Per-sample cell values; the Coulter assignment lives here too, under
        # the 'coulter_col' key.
        self._row_data: dict = {name: {} for name in self._samples}

        self.title = ('Annotate & associate samples' if self._has_coulter
                     else 'Annotate samples')
        restored = self._restore(seed_xlsx)
        self._build_ui()
        if restored:
            self._restore_label.config(text=restored)
        self._setup_columns()
        self._populate_table()
        if auto_detect_on_open and not restored:
            self.after_idle(self._auto_detect)

    # ------------------------------------------------------------------
    # Persistence (compile_annotations.json / previous compile)
    # ------------------------------------------------------------------

    def _restore(self, seed_xlsx) -> str:
        """Load saved annotations (or seed from a previous compile); returns
        a one-line description of what was restored, '' if nothing."""
        state, origin = None, ''
        if self._state_path is not None and self._state_path.is_file():
            try:
                state = json.loads(self._state_path.read_text(encoding='utf-8'))
                saved = datetime.fromtimestamp(self._state_path.stat().st_mtime)
                origin = f'{self._state_path.name} (saved {saved:%Y-%m-%d %H:%M})'
            except (OSError, ValueError) as exc:
                print(f"  [warn] could not read {self._state_path}: {exc}")
                state = None
        if state is None and seed_xlsx is not None and Path(seed_xlsx).is_file():
            state = _annotations_from_workbook(Path(seed_xlsx))
            if state is not None:
                origin = f'the previous compile ({Path(seed_xlsx).parent.name})'
        if not state:
            return ''

        cols = [c for c in state.get('custom_cols', []) if isinstance(c, str)
                and c not in ('sample', 'coulter_col')]
        self._custom_cols = list(dict.fromkeys(cols))
        self._checkbox_cols = {c for c in state.get('checkbox_cols', []) if c in self._custom_cols}
        self.column_sources = {c: s for c, s in (state.get('column_sources') or {}).items()
                               if c in self._custom_cols}
        values = state.get('values') or {}
        coulter = state.get('coulter') or {}
        n_restored = 0
        for s in self._samples:
            rd = self._row_data[s]
            sv = values.get(s)
            if sv is not None:
                n_restored += 1
            for c in self._custom_cols:
                v = '' if sv is None else str(sv.get(c, '') or '')
                rd[c] = ('yes' if v == 'yes' else '') if c in self._checkbox_cols else v
            if self._has_coulter and coulter.get(s) in self._coulter_cols:
                rd['coulter_col'] = coulter[s]
        order = [s for s in state.get('order', []) if s in self._row_data]
        self._samples = order + [s for s in self._samples if s not in order]
        new = len(self._samples) - n_restored
        text = (f'Restored {len(self._custom_cols)} column(s) for {n_restored} sample(s) '
                f'from {origin}.')
        if new:
            text += (f' {new} new sample(s) start blank — Auto-detect from names can fill '
                     f'them in.')
        return text

    def _schedule_save(self):
        """Save once the current action has finished updating the table."""
        if self._state_path is not None and self._save_job is None:
            self._save_job = self.after_idle(self._save_state)

    def _save_state(self):
        self._save_job = None
        if self._state_path is None:
            return
        state = {
            'version': 1,
            'saved': datetime.now().isoformat(timespec='seconds'),
            'custom_cols': list(self._custom_cols),
            'checkbox_cols': sorted(self._checkbox_cols),
            'column_sources': dict(self.column_sources),
            'order': list(self._tree.get_children()),
            'values': {s: {c: self._row_data[s].get(c, '') for c in self._custom_cols}
                       for s in self._samples},
            'coulter': {s: self._row_data[s].get('coulter_col', '') for s in self._samples
                        if self._row_data[s].get('coulter_col')},
        }
        try:
            self._state_path.write_text(json.dumps(state, indent=1), encoding='utf-8')
        except OSError as exc:
            print(f"  [warn] could not save annotations to {self._state_path}: {exc}")

    # ------------------------------------------------------------------
    # Column lists
    # ------------------------------------------------------------------

    def _fixed_cols(self) -> list:
        return ['sample', 'coulter_col'] if self._has_coulter else ['sample']

    def _all_cols(self) -> list:
        return self._fixed_cols() + self._custom_cols

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        n = len(self._samples)
        header = (f"{n} sample(s) discovered — "
                  + ("associate Coulter columns (optional), then annotate"
                     if self._has_coulter else "annotate"))
        tk.Label(
            self, text=header,
            font=('TkDefaultFont', 10, 'bold'), anchor='w',
        ).pack(fill=tk.X, padx=10, pady=(8, 2))
        # Filled in by __init__ when annotations were restored (see _restore).
        self._restore_label = tk.Label(self, text='', fg='#14532d', anchor='w',
                                       justify='left')
        self._restore_label.pack(fill=tk.X, padx=10, pady=(0, 2))
        tk.Label(self, fg='#555', anchor='w', justify='left',
                 text=(f'Stain samples (the FL channel held a cell stain, or nothing, '
                       f'instead of dextran): add a column named {vit_cache.FL_STAIN_COL} '
                       f'and enter the stain (e.g. calcein, none); empty = dextran. The '
                       f'vision transformer cache then keeps their cells without a volume '
                       f'and cuts their FL strips from the raw files.')
                 ).pack(fill=tk.X, padx=10, pady=(0, 2))

        # 'clam' renders Treeview row-tag backgrounds reliably (the macOS aqua
        # theme ignores them), which the zebra striping below relies on.
        style = ttk.Style()
        try:
            style.theme_use('clam')
        except tk.TclError:
            pass

        tree_frame = tk.Frame(self)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 4))

        vsb = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL)
        self._hsb = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL)

        self._tree = ttk.Treeview(
            tree_frame, selectmode='extended',
            yscrollcommand=vsb.set, xscrollcommand=self._on_xscroll,
            show='headings', height=24,
        )
        vsb.config(command=self._tree.yview)
        self._hsb.config(command=self._tree.xview)

        self._tree.grid(row=0, column=0, sticky='nsew')
        vsb.grid(row=0, column=1, sticky='ns')
        self._hsb.grid(row=1, column=0, sticky='ew')
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        self._tree.tag_configure('evenrow', background='#ffffff')
        self._tree.tag_configure('oddrow', background='#e8eef4')

        self._tree.bind('<ButtonRelease-1>', self._on_cell_click)
        self._tree.bind('<ButtonRelease-1>',
                        lambda e: self._draw_gridlines(), add='+')
        self._tree.bind('<Configure>',
                        lambda e: self._draw_gridlines(), add='+')

        self._setup_columns()

        btn_frame = tk.Frame(self)
        btn_frame.pack(fill=tk.X, padx=10, pady=(0, 8))

        tk.Button(btn_frame, text="Auto-detect from names…",
                  command=self._auto_detect).pack(side=tk.LEFT, padx=(0, 12))
        tk.Button(btn_frame, text="Add Column",
                  command=self._add_column).pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(btn_frame, text="Remove Column",
                  command=self._remove_column).pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(btn_frame, text="Set Cells…",
                  command=self._set_cells).pack(side=tk.LEFT, padx=(0, 12))

        self._undo_btn = tk.Button(btn_frame, text="Undo",
                                   command=self._undo, state=tk.DISABLED)
        self._undo_btn.pack(side=tk.LEFT, padx=(0, 12))

        tk.Button(btn_frame, text="↑",
                  command=self._move_up).pack(side=tk.LEFT, padx=(0, 2))
        tk.Button(btn_frame, text="↓",
                  command=self._move_down).pack(side=tk.LEFT, padx=(0, 12))

        # When a Coulter CSV is loaded, let the user hide already-assigned
        # columns from the per-cell picker so only unassigned ones remain.
        if self._has_coulter:
            self._hide_assigned_var = tk.BooleanVar(master=self, value=False)
            tk.Checkbutton(
                btn_frame, text="Only unassigned Coulter columns",
                variable=self._hide_assigned_var).pack(side=tk.LEFT, padx=(0, 12))
        else:
            self._hide_assigned_var = None

        self._done_btn = tk.Button(btn_frame, text=self._done_text, command=self._finish)
        self._done_btn.pack(side=tk.RIGHT)

    def _setup_columns(self):
        cols = self._all_cols()
        self._tree['columns'] = cols
        for col in cols:
            if col == 'sample':
                label, w, stretch = 'Sample', 240, tk.YES
            elif col == 'coulter_col':
                label, w, stretch = 'Coulter Column', 200, tk.NO
            elif col in self._checkbox_cols:
                label, w, stretch = f'☑ {col}', 160, tk.NO
            else:
                label, w, stretch = col.replace('_', ' ').title(), 160, tk.NO
            self._tree.heading(col, text=label)
            self._tree.column(col, width=w, minwidth=60, anchor='w',
                              stretch=stretch)

    def _row_values(self, sample: str) -> list:
        rd = self._row_data[sample]
        vals = [sample]
        if self._has_coulter:
            vals.append(rd.get('coulter_col', '')
                        if sample in self._volume_names else '—')
        for c in self._custom_cols:
            if c in self._checkbox_cols:
                vals.append('✓' if rd.get(c) == 'yes' else '')
            else:
                vals.append(rd.get(c, ''))
        return vals

    def _populate_table(self):
        for item in self._tree.get_children():
            self._tree.delete(item)
        for sample_name in self._samples:
            self._tree.insert('', tk.END, iid=sample_name,
                              values=self._row_values(sample_name))
        self._restripe()
        self._check_done()
        self._tree.after_idle(self._draw_gridlines)

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------

    def _restripe(self):
        """Reapply alternating row tags by current visual position."""
        for i, item in enumerate(self._tree.get_children()):
            self._tree.item(item, tags=('evenrow' if i % 2 == 0 else 'oddrow',))

    def _on_xscroll(self, *args):
        self._hsb.set(*args)
        self._draw_gridlines()

    def _draw_gridlines(self):
        """
        Overlay thin vertical separators at each visible column boundary.
        Uses bbox() so positions track horizontal scrolling and column widths.
        """
        for ln in self._vlines:
            ln.destroy()
        self._vlines = []

        children = self._tree.get_children()
        if not children:
            return
        first = children[0]
        cols = self._tree['columns']
        for col in cols[:-1]:
            bbox = self._tree.bbox(first, col)
            if not bbox:
                continue
            bx, _, bw, _ = bbox
            line = tk.Frame(self._tree, width=1, bg='#b0b0b0')
            line.place(x=bx + bw, y=0, relheight=1.0)
            self._vlines.append(line)

    def _refresh_row(self, sample: str):
        tags = self._tree.item(sample, 'tags')
        self._tree.item(sample, values=self._row_values(sample), tags=tags)

    def _check_done(self):
        """
        Always enabled.

        Coulter assignment used to be mandatory because every volume sample
        needed a calibration factor. Nothing is derived from the assignment now,
        so a partial (or empty) mapping is a legitimate result and Done stays
        available. Kept as a method because the edit handlers call it.
        """
        self._done_btn.config(state=tk.NORMAL)

    # ------------------------------------------------------------------
    # In-place cell editing
    # ------------------------------------------------------------------

    def _on_cell_click(self, event):
        if self._active_editor:
            try:
                self._active_editor.destroy()
            except tk.TclError:
                pass
            self._active_editor = None

        region = self._tree.identify_region(event.x, event.y)
        if region != 'cell':
            return

        col_id = self._tree.identify_column(event.x)
        item = self._tree.identify_row(event.y)
        if not item:
            return

        cols = self._tree['columns']
        col_idx = int(col_id[1:]) - 1
        if col_idx < 0 or col_idx >= len(cols):
            return
        col_name = cols[col_idx]

        if col_name == 'sample':
            return
        if col_name == 'coulter_col':
            self._open_coulter_editor(item)
            return

        self._last_col = col_name
        if col_name in self._checkbox_cols:
            current = self._row_data[item].get(col_name, '')
            self._commit_edit(item, col_name, '' if current == 'yes' else 'yes', None)
            return

        self._open_editor(item, col_name)

    def _open_coulter_editor(self, item: str):
        """Readonly Combobox to pick a Coulter column (volume samples only)."""
        if item not in self._volume_names:
            return
        bbox = self._tree.bbox(item, 'coulter_col')
        if not bbox:
            return
        x, y, w, h = bbox

        current = self._row_data[item].get('coulter_col', '')
        widget = ttk.Combobox(self._tree,
                              values=self._available_coulter_cols(current),
                              state='readonly', width=30)
        widget.set(current)
        widget.bind('<<ComboboxSelected>>',
                    lambda e, ww=widget: self._commit_coulter(item, ww.get(), ww))
        widget.bind('<Escape>', lambda _, ww=widget: ww.destroy())
        widget.place(x=x, y=y, width=w, height=h)
        widget.focus_set()
        self._active_editor = widget

        def _post(ww=widget):
            try:
                ww.tk.call('ttk::combobox::Post', ww)
            except tk.TclError:
                pass
        widget.after_idle(_post)

    def _available_coulter_cols(self, current: str) -> list:
        """
        Coulter columns to offer in the picker. With 'only unassigned' checked,
        drop columns already assigned to another sample; always keep `current`
        so the row's existing value still shows and can be reselected.
        """
        if not self._has_coulter or not self._hide_assigned_var.get():
            return list(self._coulter_cols)
        assigned = {
            self._row_data[s].get('coulter_col', '')
            for s in self._samples if s in self._volume_names}
        assigned.discard('')
        return [c for c in self._coulter_cols
                if c not in assigned or c == current]

    def _commit_coulter(self, item: str, value: str, widget):
        try:
            widget.destroy()
        except tk.TclError:
            pass
        self._active_editor = None
        old = self._row_data[item].get('coulter_col', '')
        if value != old:
            self._push_undo([(item, 'coulter_col', old)])
        self._row_data[item]['coulter_col'] = value
        self._tree.set(item, 'coulter_col', value)
        self._check_done()

    def _open_editor(self, item: str, col_name: str):
        """
        Open an in-place text Entry on (item, col_name). Enter or Tab commits
        and advances to the same column of the next row; FocusOut commits
        without advancing; Escape cancels.
        """
        if self._active_editor:
            try:
                self._active_editor.destroy()
            except tk.TclError:
                pass
            self._active_editor = None

        bbox = self._tree.bbox(item, col_name)
        if not bbox:
            return
        x, y, w, h = bbox

        current_val = self._tree.set(item, col_name)

        var = tk.StringVar(value=current_val)
        widget = tk.Entry(self._tree, textvariable=var)

        def _commit(advance):
            self._commit_edit(item, col_name, var.get(), widget)
            if advance:
                self._edit_next_row(item, col_name)

        widget.bind('<Return>', lambda e: (_commit(True), 'break')[1])
        widget.bind('<Tab>',    lambda e: (_commit(True), 'break')[1])
        widget.bind('<FocusOut>', lambda e: _commit(False))
        widget.bind('<Escape>', lambda e, ww=widget: ww.destroy())
        widget.select_range(0, tk.END)

        widget.place(x=x, y=y, width=w, height=h)
        widget.focus_set()
        self._active_editor = widget

    def _edit_next_row(self, item: str, col_name: str):
        """Open the editor on the same column of the row below `item`, if any."""
        children = self._tree.get_children()
        try:
            idx = children.index(item)
        except ValueError:
            return
        if idx + 1 < len(children):
            nxt = children[idx + 1]
            self._tree.see(nxt)
            self._tree.update_idletasks()
            self._open_editor(nxt, col_name)

    def _commit_edit(self, item: str, col_name: str, value: str, widget):
        if widget is not None:
            try:
                widget.destroy()
            except tk.TclError:
                pass
            if self._active_editor is widget:
                self._active_editor = None

        old = self._row_data[item].get(col_name, '')
        if value != old:
            self._push_undo([(item, col_name, old)])
        self._row_data[item][col_name] = value
        self._refresh_row(item)

    # ------------------------------------------------------------------
    # Undo
    # ------------------------------------------------------------------

    def _push_undo(self, changes: list):
        """Record a completed action's prior cell values for later undo.
        Every edit passes through here, so it also schedules the save."""
        self._undo_stack.append(changes)
        self._undo_btn.config(state=tk.NORMAL)
        self._schedule_save()

    def _clear_undo(self):
        """Drop undo history (used when columns are added/removed)."""
        self._undo_stack.clear()
        self._undo_btn.config(state=tk.DISABLED)
        self._schedule_save()

    def _undo(self):
        """Revert the most recent cell edit or bulk Set Cells action."""
        if self._active_editor:
            try:
                self._active_editor.destroy()
            except tk.TclError:
                pass
            self._active_editor = None

        if not self._undo_stack:
            return
        entry = self._undo_stack.pop()
        if isinstance(entry, dict):          # an auto-detect Apply
            for sample, col, old_value in entry['cells']:
                self._row_data[sample][col] = old_value
            for col in entry['added_cols']:
                self._custom_cols.remove(col)
                self._checkbox_cols.discard(col)
                self.column_sources.pop(col, None)
                for rd in self._row_data.values():
                    rd.pop(col, None)
            for col, source in entry.get('old_sources', {}).items():
                if source is None:
                    self.column_sources.pop(col, None)
                else:
                    self.column_sources[col] = source
            self._rebuild_table()
        else:
            for sample, col, old_value in entry:
                self._row_data[sample][col] = old_value
                self._refresh_row(sample)

        if not self._undo_stack:
            self._undo_btn.config(state=tk.DISABLED)
        self._check_done()
        self._schedule_save()

    # ------------------------------------------------------------------
    # Auto-detect from sample names
    # ------------------------------------------------------------------

    def _auto_detect(self):
        import auto_metadata_dialog
        existing = {c: ('checkbox' if c in self._checkbox_cols else 'text')
                    for c in self._custom_cols}
        auto_metadata_dialog.AutoMetadataDialog(
            self, self._samples, existing_columns=existing,
            on_apply=self._apply_auto_columns)

    def _apply_auto_columns(self, columns: list, overwrite: bool):
        """
        Add/fill the dialog's columns: a new name becomes a column; an
        existing one only has its empty cells filled (all cells with
        `overwrite`). Recorded as a single undo step that also removes the
        columns it added.
        """
        added, cells, old_sources = [], [], {}
        for col in columns:
            name = col['name']
            if name not in self._custom_cols:
                self._custom_cols.append(name)
                if col['kind'] == 'checkbox':
                    self._checkbox_cols.add(name)
                for rd in self._row_data.values():
                    rd[name] = ''
                added.append(name)
            is_checkbox = name in self._checkbox_cols
            for sample, value in col['values'].items():
                if sample not in self._row_data:
                    continue
                if is_checkbox:
                    value = 'yes' if value == 'yes' else ''
                old = self._row_data[sample].get(name, '')
                if value == old or (value == '' and not is_checkbox):
                    continue
                if old != '' and not overwrite:
                    continue
                cells.append((sample, name, old))
                self._row_data[sample][name] = value
            old_sources[name] = self.column_sources.get(name)
            self.column_sources[name] = col.get('source', 'sample name')

        if added or cells:
            self._push_undo({'cells': cells, 'added_cols': added,
                             'old_sources': old_sources})
        self._rebuild_table()

    def _rebuild_table(self):
        """Re-lay out the columns and rows, keeping the user's row order."""
        order = list(self._tree.get_children())
        self._setup_columns()
        self._populate_table()
        for i, item in enumerate(order):
            if self._tree.exists(item):
                self._tree.move(item, '', i)
        self._restripe()
        self._tree.after_idle(self._draw_gridlines)

    # ------------------------------------------------------------------
    # Button actions
    # ------------------------------------------------------------------

    def _add_column(self):
        result = {'name': None, 'checkbox': False}
        top = tk.Toplevel(self)
        top.title("Add column")
        top.grab_set()
        top.resizable(False, False)

        tk.Label(top, text="Column name:").grid(
            row=0, column=0, padx=10, pady=(10, 4), sticky='w')
        name_var = tk.StringVar()
        name_entry = tk.Entry(top, textvariable=name_var, width=24)
        name_entry.grid(row=0, column=1, padx=10, pady=(10, 4))
        name_entry.focus_set()

        checkbox_var = tk.BooleanVar(value=False)
        tk.Checkbutton(top, text="Checkbox values (yes / no)",
                       variable=checkbox_var).grid(
            row=1, column=0, columnspan=2, padx=10, pady=(0, 4), sticky='w')

        def _ok():
            result['name']     = name_var.get().strip()
            result['checkbox'] = checkbox_var.get()
            top.destroy()

        def _cancel():
            top.destroy()

        btn_frame = tk.Frame(top)
        btn_frame.grid(row=2, column=0, columnspan=2, pady=(4, 10))
        tk.Button(btn_frame, text="OK",     command=_ok,     width=8).pack(side=tk.LEFT, padx=6)
        tk.Button(btn_frame, text="Cancel", command=_cancel, width=8).pack(side=tk.LEFT, padx=6)

        top.bind('<Return>', lambda e: _ok())
        top.protocol('WM_DELETE_WINDOW', _cancel)
        self.wait_window(top)

        name = result['name']
        if not name:
            return
        if name in self._all_cols():
            messagebox.showwarning("Duplicate",
                                   f"Column '{name}' already exists.",
                                   parent=self.winfo_toplevel())
            return
        self._custom_cols.append(name)
        if result['checkbox']:
            self._checkbox_cols.add(name)
        for rd in self._row_data.values():
            rd[name] = ''
        self._rebuild_table()
        self._clear_undo()

    def _remove_column(self):
        if not self._custom_cols:
            messagebox.showinfo("No columns", "No custom columns to remove.",
                                parent=self.winfo_toplevel())
            return

        result = {'name': None}
        top = tk.Toplevel(self)
        top.title("Remove column")
        top.grab_set()
        top.resizable(False, False)

        tk.Label(top, text="Select column to remove:").pack(
            padx=14, pady=(12, 4), anchor='w')

        listbox = tk.Listbox(top, selectmode=tk.SINGLE, height=min(8, len(self._custom_cols)),
                             width=30, exportselection=False)
        for col in self._custom_cols:
            listbox.insert(tk.END, col)
        listbox.select_set(0)
        listbox.activate(0)
        listbox.pack(padx=14, pady=(0, 8))
        listbox.focus_set()

        def _ok():
            sel = listbox.curselection()
            if sel:
                result['name'] = self._custom_cols[sel[0]]
            top.destroy()

        def _cancel():
            top.destroy()

        btn_frame = tk.Frame(top)
        btn_frame.pack(pady=(0, 12))
        tk.Button(btn_frame, text="Remove", command=_ok,     width=8).pack(side=tk.LEFT, padx=6)
        tk.Button(btn_frame, text="Cancel", command=_cancel, width=8).pack(side=tk.LEFT, padx=6)

        top.bind('<Return>', lambda e: _ok())
        top.protocol('WM_DELETE_WINDOW', _cancel)
        self.wait_window(top)

        name = result['name']
        if not name:
            return
        self._custom_cols.remove(name)
        self._checkbox_cols.discard(name)
        self.column_sources.pop(name, None)
        for rd in self._row_data.values():
            rd.pop(name, None)
        self._rebuild_table()
        self._clear_undo()

    def _set_cells(self):
        if not self._custom_cols:
            messagebox.showinfo("No columns", "Add a custom column first.",
                                parent=self.winfo_toplevel())
            return

        selected = self._tree.selection()

        top = tk.Toplevel(self)
        top.title("Set cells")
        top.grab_set()
        top.resizable(False, False)

        tk.Label(top, text="Column:").grid(
            row=0, column=0, padx=10, pady=(10, 4), sticky='w')
        default_col = (self._last_col if self._last_col in self._custom_cols
                       else self._custom_cols[0])
        col_var = tk.StringVar(value=default_col)
        col_box = ttk.Combobox(top, values=self._custom_cols, textvariable=col_var,
                               state='readonly', width=22)
        col_box.grid(row=0, column=1, padx=10, pady=(10, 4))

        tk.Label(top, text="Value:").grid(
            row=1, column=0, padx=10, pady=4, sticky='w')
        value_frame = tk.Frame(top)
        value_frame.grid(row=1, column=1, padx=10, pady=4, sticky='w')

        value_var = tk.StringVar()
        # Whether the value widget currently shown is the yes/no combobox
        # (None before the first build).
        shown_as_checkbox = {'value': None}

        def _build_value_widget(*_):
            for child in value_frame.winfo_children():
                child.destroy()
            is_checkbox = col_var.get() in self._checkbox_cols
            was_checkbox = shown_as_checkbox['value']
            shown_as_checkbox['value'] = is_checkbox
            if is_checkbox:
                # Keep typed text only if it's already a valid yes/no choice.
                if value_var.get() not in ('yes', 'no'):
                    value_var.set('yes')
                widget = ttk.Combobox(value_frame, values=['yes', 'no'],
                                      textvariable=value_var, state='readonly',
                                      width=20)
            else:
                # Keep typed text across text columns; a yes/no picked from
                # a checkbox column's dropdown wasn't typed, so drop it.
                if was_checkbox is not False:
                    value_var.set('')
                widget = tk.Entry(value_frame, textvariable=value_var, width=23)
            widget.pack()
            widget.focus_set()

        col_box.bind('<<ComboboxSelected>>', _build_value_widget)
        _build_value_widget()

        all_var = tk.BooleanVar(value=False)
        tk.Checkbutton(top, text="Apply to all rows (ignore selection)",
                       variable=all_var).grid(
            row=2, column=0, columnspan=2, padx=10, pady=(4, 0), sticky='w')

        tk.Label(top, text=f"{len(selected)} row(s) selected",
                 fg='#555').grid(
            row=3, column=0, columnspan=2, padx=10, pady=(0, 4), sticky='w')

        result = {'ok': False}

        def _ok():
            result.update(ok=True, col=col_var.get(),
                          value=value_var.get(), all=all_var.get())
            top.destroy()

        def _cancel():
            top.destroy()

        btn_frame = tk.Frame(top)
        btn_frame.grid(row=4, column=0, columnspan=2, pady=(4, 10))
        tk.Button(btn_frame, text="OK",     command=_ok,     width=8).pack(side=tk.LEFT, padx=6)
        tk.Button(btn_frame, text="Cancel", command=_cancel, width=8).pack(side=tk.LEFT, padx=6)

        top.bind('<Return>', lambda e: _ok())
        top.protocol('WM_DELETE_WINDOW', _cancel)
        self.wait_window(top)

        if not result['ok']:
            return

        targets = self._tree.get_children() if result['all'] else selected
        if not targets:
            messagebox.showwarning(
                "No selection",
                "Select one or more rows, or check 'Apply to all rows'.",
                parent=self.winfo_toplevel())
            return

        col = result['col']
        value = result['value']
        if col in self._checkbox_cols:
            value = 'yes' if value == 'yes' else ''

        changes = [(item, col, self._row_data[item].get(col, ''))
                   for item in targets
                   if self._row_data[item].get(col, '') != value]
        if changes:
            self._push_undo(changes)
        for item in targets:
            self._row_data[item][col] = value
            self._refresh_row(item)

    def _move_up(self):
        for item in self._tree.selection():
            idx = self._tree.index(item)
            if idx > 0:
                self._tree.move(item, '', idx - 1)
        self._restripe()
        self._schedule_save()

    def _move_down(self):
        children = self._tree.get_children()
        n = len(children)
        for item in reversed(self._tree.selection()):
            idx = self._tree.index(item)
            if idx < n - 1:
                self._tree.move(item, '', idx + 1)
        self._restripe()
        self._schedule_save()

    # ------------------------------------------------------------------
    # Finish / close
    # ------------------------------------------------------------------

    def _finish(self):
        # Save now (not on idle) so the saved annotations predate the compiled
        # dir — experiment_status would otherwise call the compile stale.
        if self._save_job is not None:
            self.after_cancel(self._save_job)
        self._save_state()
        ordered_samples = list(self._tree.get_children())
        pairing = {s: self._row_data[s].get('coulter_col', '')
                  for s in self._samples}
        annotations = {
            s: {c: self._row_data[s].get(c, '') for c in self._custom_cols}
            for s in self._samples}

        # Writing the workbook (and possibly a VQ-VAE cache) can take a
        # noticeable moment; disable Done immediately so a second click
        # can't restart it, and force that to actually paint before
        # on_result runs the write (blocking this thread when standalone; in
        # a worker thread when embedded — see build_embedded_page).
        self._done_btn.config(state=tk.DISABLED)
        self.update_idletasks()

        if self._on_result is not None:
            self._on_result(True, pairing, annotations,
                            list(self._custom_cols), set(self._checkbox_cols),
                            ordered_samples)

    def handle_close(self):
        """
        Bind to a standalone host window's WM_DELETE_WINDOW to preserve this
        script's historical behavior: closing without clicking Done still
        proceeds to compile, just without annotations or Coulter
        associations. Not used when embedded (no window to close).
        """
        if self._on_result is not None:
            self._on_result(False, {}, {}, [], set(), list(self._samples))



# ---------------------------------------------------------------------------
# Per-sample workbook blocks
# ---------------------------------------------------------------------------
#
# Each sample sheet holds up to three independent, side-by-side blocks. Their
# columns are prefixed so the blocks can be separated again in analysis code
# with df.filter(like='pair_') etc.:
#     MASS   (mass_)  — every SMR cell:   mass_pg (+ any other mass columns)
#     PAIRED (pair_)  — matched cells only (status_code=='ok' in
#                       analysis/density/cells): every field of that hdf5 row
#                       mirrored verbatim, including cell_id, volume_fl
#                       (calibrated, femtoliters), buoyant_density, and
#                       cell_density_g_per_mL (ABSOLUTE density) — see
#                       _load_density_pairing
#     VOLUME (vol_)   — only present for an FXM-only sample with no SMR mass
#                       to pair against: every field of the hdf5's
#                       analysis/volume/cells row — see _load_cellgrouped_volume
# The blocks are independent distributions (row N of one is unrelated to row N
# of another), so they are never joined — only placed next to each other.

def _build_volume_block(volume_df: pd.DataFrame) -> pd.DataFrame:
    """
    VOLUME block (vol_-prefixed) — every column of the standalone
    analysis/volume/cells fallback (see _load_cellgrouped_volume), mirrored
    verbatim with a few well-known columns ordered first for readability.
    """
    lead = ['cell_id', 'volume_fl']
    ordered = [c for c in lead if c in volume_df.columns]
    ordered += [c for c in volume_df.columns if c not in ordered]
    out = volume_df[ordered].reset_index(drop=True)
    out.columns = [f'vol_{c}' for c in out.columns]
    return out


def _mass_row_cell_ids(cellgrouped_path, n_rows: int) -> np.ndarray | None:
    """
    Per mass-CSV row (ungated row order), the CELLGROUPED cell_id of the
    imaged cell matched to that SMR peak, NaN where none. A cell counts when
    analysis/mass/cells has matched_peak_index >= 0 and matched_peak_mass_pg
    > 0 (the vision transformer cache's stain-sample rule). None when there is
    no hdf5 or no analysis/mass/cells table. A peak claimed by more than one
    cell gets NaN (ambiguous) and a warning.
    """
    if cellgrouped_path is None:
        return None
    with h5py.File(cellgrouped_path, 'r') as f:
        if 'analysis/mass/cells' not in f:
            return None
        cells = f['analysis/mass/cells'][:]
    idx = cells['matched_peak_index'].astype(np.int64)
    ok = (idx >= 0) & (idx < n_rows) & (cells['matched_peak_mass_pg'] > 0)
    out = np.full(n_rows, np.nan)
    out[idx[ok]] = cells['cell_id'][ok]
    rows, counts = np.unique(idx[ok], return_counts=True)
    dup = rows[counts > 1]
    if len(dup):
        out[dup] = np.nan
        print(f"  [warn] {Path(cellgrouped_path).name}: {len(dup)} SMR peak(s) matched to "
              f"more than one imaged cell; their mass_cell_id is left empty")
    return out


def _build_mass_block(mass_df: pd.DataFrame, cellgrouped_path=None,
                      n_ungated: int | None = None) -> pd.DataFrame:
    """MASS block (mass_-prefixed) — the full SMR mass distribution.

    With the sample's CELLGROUPED hdf5, also mass_cell_id: the imaged cell
    matched to each row's peak (NaN for peaks with no imaged cell). mass_df
    is the gated table, whose index is still the mass-CSV row (= peak index);
    n_ungated is the CSV's row count."""
    ids = _mass_row_cell_ids(cellgrouped_path,
                             len(mass_df) if n_ungated is None else n_ungated)
    out = mass_df.reset_index(drop=True).copy()
    if ids is not None:
        out['cell_id'] = ids[mass_df.index.to_numpy()]
    out.columns = [f'mass_{c}' for c in out.columns]
    return out


def _build_paired_block(pairing_df: pd.DataFrame) -> pd.DataFrame:
    """
    PAIRED block (pair_-prefixed) — matched cells with mass+volume+density.

    Every column of the analysis/density/cells source (see
    _load_density_pairing) is kept — that table is already exactly the fields
    worth keeping (e.g. cell_density_g_per_mL, the ABSOLUTE density) — with a
    few well-known columns ordered first for readability, then everything
    else in source order.
    """
    lead = ['cell_id', 'mass_pg', 'volume_fl', 'buoyant_density',
            'cell_density_g_per_mL']
    ordered = [c for c in lead if c in pairing_df.columns]
    ordered += [c for c in pairing_df.columns if c not in ordered]
    out = pairing_df[ordered].reset_index(drop=True)
    out.columns = [f'pair_{c}' for c in out.columns]
    return out


def _build_readme_df(timestamp: str, has_vqvae: bool = False,
                     has_vit: bool = False, superdir_name: str = '') -> pd.DataFrame:
    """Two-column (Field, Value) sheet documenting units and the read recipe."""
    rows = [
        ('Compiled',        timestamp),
        ('Layout',          'One worksheet per sample, plus this README. Each '
                            'sample sheet holds three independent, side-by-side '
                            'blocks separated by one blank column.'),
        ('VOLUME block',    'Columns vol_* — only present for an FXM-only sample '
                            'with no SMR mass to pair against. Every field of the '
                            'CELLGROUPED hdf5\'s analysis/volume/cells row, '
                            'including vol_volume_fl (already calibrated, '
                            'femtoliters).'),
        ('MASS block',      'Columns mass_* — every SMR cell: mass_mass_pg '
                            '(+ any other columns from the mass CSV). When the '
                            'sample has a CELLGROUPED hdf5, mass_cell_id is the '
                            'imaged cell matched to that SMR peak (its '
                            'analysis/mass/cells cell_id, the same id space as '
                            'pair_cell_id), empty for peaks with no imaged cell.'),
        ('PAIRED block',    'Columns pair_* — cells matched between SMR and FXM '
                            '(status_code==\'ok\' in the CELLGROUPED hdf5\'s '
                            'analysis/density/cells table; unmatched/invalid cells '
                            'are dropped). Every field of that hdf5 row, including '
                            'pair_volume_fl (already calibrated, femtoliters) and '
                            'pair_cell_density_g_per_mL (ABSOLUTE density) and '
                            'confidence/QC columns.'),
        ('Gating',          'Every block holds only cells passing the AND of all '
                            'gates in the sample\'s gate file (from '
                            'gate_experiments_inplace.py): mass_pg, baseline_norm, '
                            'bl_slope, node_dev_mean on MASS (and on PAIRED, via '
                            'each matched cell\'s mass row), volume_fl on PAIRED '
                            'and VOLUME. The VQ-VAE crop cache (if written) holds '
                            'the crops of exactly the cells kept in the PAIRED '
                            '(or VOLUME) block: a cell that failed pairing or '
                            'volume, or fails a gate, has no crops in it. The '
                            'bounds are in the '
                            'metadata sheet (gate_<attr>_lower/upper; NaN = not '
                            'gated, has_gate = False = no gate file, written '
                            'ungated), with n_<block>_ungated / n_<block>_gated '
                            'counts (n_vqvae_* count crop rows, i.e. frames, '
                            'before / after both the pairing-or-volume status '
                            'filter and the gates).'),
        ('Blocks are independent',
                            'Row N of one block is unrelated to row N of another; '
                            'they are separate distributions, not aligned.'),
        ('mass_pg',         'Buoyant mass in picograms (pg).'),
        ('volume_fl',       'Cell volume in femtoliters (fL), already calibrated '
                            'by the hdf5 pipeline. A coulter_column in the '
                            'metadata sheet records which Coulter distribution a '
                            'sample corresponds to, but is a label only — no '
                            'rescaling is applied to volume_fl.'),
        ('buoyant_density', 'RELATIVE buoyant density (g/mL). Absolute density = '
                            'buoyant_density + experiment-specific baseline_density '
                            '(NOT stored here) — unless pair_cell_density_g_per_mL '
                            'is also present on that sample, which already IS the '
                            'absolute density (computed by the hdf5 pipeline itself, '
                            'no baseline needed).'),
        ('density_category',
                            'Metadata sheet: the density category the sample was put '
                            'in (calculate_baseline_density / the analysis wizard\'s '
                            'step 2; "Skip (don\'t analyse)" = not imaging-analysed; '
                            'empty = in none). category_mean_density is that '
                            'category\'s mean baseline density (g/mL, 4 decimals) — '
                            'the media density the imaging analysis was run at, so the '
                            'one pair_cell_density_g_per_mL was computed with (NaN for '
                            'Skip / no category). Per-sample baseline densities are not '
                            'stored here.'),
        ('metadata sheet',  'One row per sample; the sheet_name column gives each '
                            'sample\'s worksheet name for programmatic lookup. Any '
                            'custom annotation column added in the GUI is written '
                            'as meta_<column name> (e.g. meta_is_activated).'),
        ('Read in Python',  'meta = pd.read_excel(f, sheet_name="metadata")'),
        ('',                'for _, r in meta.iterrows():'),
        ('',                '    s = pd.read_excel(f, sheet_name=r["sheet_name"])'),
        ('',                '    s = s.dropna(axis=1, how="all")  # drop spacers'),
        ('',                '    vol  = s.filter(regex="^vol_").dropna(how="all")'),
        ('',                '    mass = s.filter(regex="^mass_").dropna(how="all")'),
        ('',                '    pair = s.filter(regex="^pair_").dropna(how="all")'),
        ('Note',            'Use regex="^mass_" (anchored), not like="mass_", '
                            'since "mass_" also occurs inside "pair_mass_pg".'),
    ]
    if has_vqvae:
        rows += [
            ('VQ-VAE cache',
                            'concat_vqvae_cache.pt + concat_vqvae_cache_metadata'
                            '.parquet sit beside this workbook and hold every '
                            'sample\'s stage-2 crop cache concatenated along '
                            'axis 0 — only for samples whose metadata row has '
                            'has_vqvae = True, and only crops of cells passing '
                            'that sample\'s gates (see Gating).'),
            ('cache row alignment',
                            'Parquet row i describes tensor row i. Join back to '
                            'this workbook on sample_name; use cache_row to index '
                            'axis 0 of the tensors.'),
            ('cache cell ids',
                            'The parquet\'s cell_id is unique across samples: the '
                            'string "<sample_name>_<n>". cell_id_source holds the '
                            'original per-sample integer n, which is what '
                            'pair_cell_id / vol_cell_id in the sample sheets '
                            'hold, so a crop matches its sheet row on '
                            '(sample_name, cell_id_source).'),
            ('Read the cache',
                            'import pyarrow.parquet as pq; import torch'),
            ('',            'md = pq.read_table("concat_vqvae_cache_metadata'
                            '.parquet").to_pandas()'),
            ('',            'bf = torch.load("concat_vqvae_cache.pt", '
                            'mmap=True)["bf_u8"]'),
            ('',            'rows = md[md.sample_name == name].cache_row.values'),
            ('',            'crops = bf[rows]   # (n, 1, S, S) uint8'),
        ]
    if has_vit:
        rows += [
            ('Vision transformer cache',
                            f'{vit_cache.bundle_dirname(superdir_name)}/ beside this '
                            'workbook: the '
                            'samples\' CELLGROUPED hdf5 + metadata parquet merged into '
                            'one smr_vision input, with samples.tsv (smr_vision\'s sample '
                            'sheet, from these annotations) and, when some sample is a '
                            'stain sample, fl_strips.h5. Copy the folder to the cluster, '
                            'then: smr_vision init <run dir> --hdf5 '
                            '<folder>/<experiment>_CELLGROUPED.hdf5'),
            ('vit cache cells',
                            'Only samples whose metadata row has has_vit = True, and '
                            'every frame of the cells they keep: dextran samples keep '
                            'the PAIRED block\'s cells (see Gating); stain samples '
                            '(meta_fl_stain set and not "dextran") keep cells with a '
                            'matched SMR mass passing the mass gates, with no volume '
                            'gate. n_vit_ungated / n_vit_gated count frames in the '
                            'sample\'s hdf5 / in the cache.'),
            ('vit cache ids',
                            'condition = sample_name. cell_id is renumbered to be '
                            'unique across samples (an integer); the parquet keeps the '
                            'sample\'s own id as cell_id_source, so a cell matches its '
                            'sheet row on (sample_name, cell_id_source) = '
                            '(sample_name, pair_cell_id).'),
        ]
    return pd.DataFrame(rows, columns=['Field', 'Value'])


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def _plan_vqvae(sample_records: list) -> tuple[object, list[str]]:
    """
    Validate the crop caches of every record that has one.

    Returns (plan_or_None, merged_sample_names). Metadata-only, so it runs
    before the workbook is written and the metadata sheet's has_vqvae flag can
    report which samples actually survived validation rather than merely which
    ones had a cache file. A plan that cannot be built is reported and dropped:
    the caches are a bonus output, and losing them must not cost the workbook.
    """
    sources = [r['vqvae_src'] for r in sample_records if r.get('vqvae_src')]
    if not sources:
        return None, []

    print(f"\nValidating {len(sources)} VQ-VAE crop cache(s)...")
    try:
        plan = cvc.plan_concat(
            sources,
            note=lambda m: print(f"  [note] {m}"),
            log=print)
    except ValueError as exc:
        print(f"  [warn] no concatenated crop cache written: {exc}")
        return None, []

    print(f"  {len(plan.usable)} usable, {plan.total_rows:,} rows, "
          f"keys {', '.join(plan.keys)}")
    return plan, [s.sample_name for s in plan.usable]


def _write_output(superdir: Path, sample_records: list,
                  pairing: dict | None = None,
                  annotations: dict | None = None,
                  custom_cols: list | None = None,
                  checkbox_cols: set | None = None,
                  ordered_samples: list | None = None,
                  save_vqvae: bool = True,
                  column_sources: dict | None = None,
                  progress=None,
                  run_pairs: dict | None = None,
                  save_vit: bool = False) -> Path:
    """`save_vqvae` / `save_vit`: write the concatenated VQ-VAE crop cache /
    the vision transformer cache (vit_cache.py; a sample's fl_stain annotation
    column, if any, marks it a stain sample there).
    `column_sources`: {annotation column: sample-name parser rule} for
    the columns auto-detected from sample names, listed in the README.
    `run_pairs`: {sample: {'group', 'run_type'}} from run_pairing's panel;
    written as the 'pairing' sheet when any sample has a group or run type.
    `progress(fraction, text)`, if given, is called as the write advances
    (0..1) — the embedded GUI runs this in a worker thread with a progress
    bar; it must not touch Tk itself."""
    def report(fraction, text):
        if progress is not None:
            progress(fraction, text)

    pairing       = pairing       or {}
    annotations   = annotations   or {}
    custom_cols   = custom_cols   or []
    checkbox_cols = checkbox_cols or set()

    # Honour the row order chosen in the annotation window, if provided.
    if ordered_samples:
        order = {name: i for i, name in enumerate(ordered_samples)}
        sample_records = sorted(
            sample_records, key=lambda r: order.get(r['name'], len(order)))

    report(0.0, 'Checking the crop caches')
    # Planned before the workbook so has_vqvae and the README can describe the
    # crop caches accurately. The .pt and .parquet themselves are written last,
    # since they are by far the largest and slowest part of the output.
    vqvae_plan, vqvae_samples = ((None, [])
                                 if not save_vqvae
                                 else _plan_vqvae(sample_records))
    vqvae_names = set(vqvae_samples)

    categories = density_categories.sample_categories(superdir)

    # The vision transformer cache is planned (tables only) before anything is
    # written, so a problem — e.g. a stain sample's raw files missing — stops
    # the compile with nothing half-written.
    vit_plan = None
    if save_vit:
        report(0.01, 'Planning the vision transformer cache')
        print("\nPlanning the vision transformer cache...")
        vit_plan = vit_cache.plan(superdir.name, sample_records, annotations, custom_cols,
                                  checkbox_cols, categories, log=print)
        if vit_plan is None:
            print("  [warn] no sample can go in the vision transformer cache")
        else:
            for name, why in vit_plan.skipped:
                print(f"  [skip] {name}: {why}")
            stains = ', '.join(f'{s.name} ({s.stain})' for s in vit_plan.stain_samples)
            print(f"  {len(vit_plan.samples)} sample(s), {vit_plan.n_frames:,} frames"
                  + (f"; stain samples: {stains}" if stains else ''))
    vit_counts = vit_plan.counts if vit_plan is not None else {}

    timestamp = datetime.now().strftime('%Y%m%d.%H%M%S')
    out_dir = superdir / f'{timestamp}_compiled'
    out_dir.mkdir()
    xlsx_path      = out_dir / 'experiment_data.xlsx'

    # Assign each sample an Excel-legal, unique worksheet name. 'metadata',
    # 'readme' and 'pairing' are reserved so a sample can never collide with
    # them.
    taken_sheets = {'metadata', 'readme', run_pairing.SHEET_NAME}
    sheet_names = {rec['name']: _safe_sheet_name(rec['name'], taken_sheets)
                   for rec in sample_records}
    # Density categories (calculate_baseline_density / the wizard's step 2):
    # the category each sample was imaging-analysed in and that category's
    # mean density, i.e. the media density its PAIRED absolute densities were
    # computed with (`categories`, read above).
    pairing_df = run_pairing.pairing_sheet(
        run_pairs or {}, sheet_names, [rec['name'] for rec in sample_records],
        categories=categories)

    meta_rows = []
    for rec in sample_records:
        name  = rec['name']
        gates = rec['gates'] or {}
        entry = {
            'sample_name':       name,
            'sheet_name':        sheet_names[name],
            'hdf5_key':          _safe_key(name),
            'has_mass':          rec['mass_df'] is not None,
            'has_volume':        rec['has_volume'],
            'has_pairing':       rec['pairing_df'] is not None,
            'has_gate':          rec['gates'] is not None,
            'has_vqvae':         rec['name'] in vqvae_names,
            'has_vit':           rec['name'] in vit_counts,
        }
        cat_name, cat_mean = categories.get(name, ('', None))
        entry['density_category'] = cat_name
        entry['category_mean_density'] = float('nan') if cat_mean is None else cat_mean
        for key in GATE_KEYS:
            lo, hi = gates.get(key, (float('nan'), float('nan')))
            entry[f'gate_{key}_lower'] = lo
            entry[f'gate_{key}_upper'] = hi
        for blk in ('mass', 'paired', 'volume', 'vqvae'):
            n0, n1 = rec['gate_counts'].get(blk, (float('nan'), float('nan')))
            entry[f'n_{blk}_ungated'] = n0
            entry[f'n_{blk}_gated'] = n1
        # Frames (not cells) in the sample's hdf5 / in the vision transformer cache.
        n0, n1 = vit_counts.get(name, (float('nan'), float('nan')))
        entry['n_vit_ungated'], entry['n_vit_gated'] = n0, n1
        entry['coulter_column'] = pairing.get(name, '')
        # Append custom annotation columns (checkbox cols normalised to yes/no),
        # prefixed meta_ so they're identifiable (e.g. by other tools keying off
        # that prefix) among the sheet's structural/gate columns.
        row_ann = annotations.get(name, {})
        for col in custom_cols:
            val = row_ann.get(col, '')
            if col in checkbox_cols:
                val = 'yes' if val == 'yes' else 'no'
            entry[f'meta_{col}'] = val
        meta_rows.append(entry)

    meta_df = pd.DataFrame(meta_rows)
    # A text annotation column whose every non-empty value is a number is
    # written as numbers (blanks -> empty cells), so time_h / dose_uM / ...
    # reach downstream tools numeric rather than as text.
    for col in custom_cols:
        key = f'meta_{col}'
        if col in checkbox_cols or key not in meta_df.columns:
            continue
        vals = meta_df[key].astype(str).str.strip()
        filled = vals[vals != '']
        if len(filled) and pd.to_numeric(filled, errors='coerce').notna().all():
            meta_df[key] = pd.to_numeric(vals.where(vals != '', None), errors='coerce')

    _EXCEL_MAX_ROWS = 1_048_576   # incl. the header row

    # Rough split of the work for the progress bar: the workbook is most of
    # it unless caches follow; the vision transformer cache gets the last part.
    has_cache = save_vqvae and vqvae_plan is not None
    has_vit = vit_plan is not None
    wb_end = 0.25 if has_cache and has_vit else 0.45 if has_cache or has_vit else 0.95
    vq_end = 0.6 if has_cache and has_vit else 0.99

    with pd.ExcelWriter(str(xlsx_path), engine='openpyxl') as xw:
        meta_df.to_excel(xw, sheet_name='metadata', index=False)
        if not pairing_df.empty:
            pairing_df.to_excel(xw, sheet_name=run_pairing.SHEET_NAME, index=False)

        n_recs = max(len(sample_records), 1)
        for i_rec, rec in enumerate(sample_records):
            name   = rec['name']
            sheet  = sheet_names[name]
            report(0.02 + (wb_end - 0.07) * i_rec / n_recs,
                   f'Writing the workbook: sample {i_rec + 1}/{len(sample_records)} ({name})')

            # Build the blocks this sample has, in VOLUME | MASS | PAIRED order.
            blocks = []
            if rec['volume_df'] is not None:
                blocks.append(_build_volume_block(rec['volume_df']))
            if rec['mass_df'] is not None:
                ungated = rec.get('mass_df_ungated')
                blocks.append(_build_mass_block(
                    rec['mass_df'], rec.get('cellgrouped_path'),
                    None if ungated is None else len(ungated)))
            if rec['pairing_df'] is not None:
                blocks.append(_build_paired_block(rec['pairing_df']))

            if not blocks:
                # Sample with no tabular data still gets an (empty) sheet.
                pd.DataFrame().to_excel(xw, sheet_name=sheet, index=False)
                continue

            # A block longer than Excel allows is dumped to a sibling CSV and
            # truncated in the sheet so the workbook still opens.
            startcol = 0
            for blk in blocks:
                if len(blk) + 1 > _EXCEL_MAX_ROWS:
                    prefix = blk.columns[0].split('_', 1)[0]
                    csv_path = out_dir / f'{sheet}_{prefix}_overflow.csv'
                    blk.to_csv(csv_path, index=False)
                    print(f"  [warn] {name}: {prefix} block has {len(blk)} rows "
                          f"(> Excel limit); full data written to {csv_path.name}")
                    blk = blk.iloc[:_EXCEL_MAX_ROWS - 1]
                blk.to_excel(xw, sheet_name=sheet, index=False, startcol=startcol)
                startcol += len(blk.columns) + 1   # +1 blank spacer column

        readme_df = _build_readme_df(timestamp, vqvae_plan is not None,
                                     vit_plan is not None, superdir.name)
        sources = {c: s for c, s in (column_sources or {}).items() if c in custom_cols}
        if sources:
            readme_df = pd.concat([readme_df, pd.DataFrame(
                [('Auto-detected columns',
                  'Parsed from the sample names (then editable in the GUI): '
                  + '; '.join(f'meta_{c} <- {s}' for c, s in sources.items()))],
                columns=readme_df.columns)], ignore_index=True)
        if not pairing_df.empty:
            n_groups = pairing_df.loc[pairing_df.group_id != '', 'group_id'].nunique()
            readme_df = pd.concat([readme_df, pd.DataFrame(
                [('pairing sheet',
                  f'Runs of one biological sample in different fluids ({n_groups} group(s)). '
                  'One row per sample with a group or a run type: group_id (G01, ...; '
                  'empty = not paired), run_type (h2o / d2o / optiprep), sample_name '
                  '(joins the metadata sheet), sheet_name, n_in_group (0 = not paired), '
                  'density_category and category_mean_density (as in the metadata '
                  'sheet). Samples not listed were not paired.')],
                columns=readme_df.columns)], ignore_index=True)
        readme_df.to_excel(xw, sheet_name='README', index=False)
        report(wb_end - 0.05, 'Saving the workbook')

    print(f"\nCompiled {len(sample_records)} sample(s) -> {xlsx_path}")
    report(wb_end, 'Workbook written')

    if not save_vqvae:
        if any(r.get('vqvae_src') for r in sample_records):
            print("Skipping the concatenated VQ-VAE crop cache (not selected)")
    elif vqvae_plan is not None:
        # plan.usable preserves the order the sources were collected in, which
        # is the (possibly reordered) sample_records order, so the concatenated
        # tensors run in the same sample order as the metadata sheet.
        print(f"\nWriting concatenated VQ-VAE crop cache "
              f"({vqvae_plan.total_rows:,} rows) -> {out_dir.name}/")
        result = cvc.run_concat(
            vqvae_plan, out_dir, log=lambda m: print(f"  {m}"),
            progress=lambda f, text: report(wb_end + (vq_end - wb_end) * f,
                                            f'{text} ({vqvae_plan.total_rows:,} crops)'))
        cvc.summarize(vqvae_plan, result,
                      len(vqvae_plan.usable) + len(vqvae_plan.skipped))
        if result.problems:
            print("  [warn] the crop cache failed its own consistency check "
                  "(see above); the workbook is unaffected.")

    if has_vit:
        start = vq_end if has_cache else wb_end
        print(f"\nWriting the vision transformer cache ({vit_plan.n_frames:,} frames) "
              f"-> {out_dir.name}/{vit_cache.bundle_dirname(superdir.name)}/")
        bundle = vit_cache.write(
            vit_plan, out_dir, sample_records, log=print,
            progress=lambda f, text: report(start + (0.99 - start) * f, text))
        print(f"  {vit_cache.summary_text(bundle)}")

    report(1.0, 'Done')
    return out_dir


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    superdir, coulter_path, save_vqvae, save_vit = parse_cli_args()
    print(f"Compiling {superdir.name}...")
    records = compile_experiment(superdir)
    if not records:
        print("No sample data found.")
        sys.exit(1)

    coulter_cols: list = []
    if coulter_path is not None:
        # Only the column names are needed: the assignment is recorded as a
        # label, and no per-cell Coulter volume is read or used.
        coulter_cols = list(_load_coulter(coulter_path).columns)
        print(f"Loaded Coulter CSV: {coulter_path.name}  "
              f"({len(coulter_cols)} columns)")

    # --- Annotation + (optional) Coulter association GUI ---
    def on_result(completed, pairing, annotations, custom_cols,
                 checkbox_cols, ordered_samples):
        if not completed:
            print("[warn] annotation window closed without Done — "
                  "compiling without annotations or Coulter associations.")

        assigned = sum(1 for v in pairing.values() if v)
        if assigned:
            print(f"\n{assigned} sample(s) associated with a Coulter column "
                  f"(recorded in the metadata sheet; volumes are not rescaled).")

        _write_output(superdir, records, pairing,
                      annotations, custom_cols, checkbox_cols, ordered_samples,
                      save_vqvae, column_sources=aw.column_sources,
                      save_vit=save_vit)
        ann_root.destroy()

    ann_root = tk.Tk()
    volume_names = {r['name'] for r in records if r['has_volume']}
    state_path, seed_xlsx = _annotation_sources(superdir)
    aw = CompileAnnotationWindow(
        ann_root, [r['name'] for r in records], volume_names, coulter_cols,
        on_result=on_result, state_path=state_path, seed_xlsx=seed_xlsx)
    ann_root.title(aw.title)
    aw.pack(fill=tk.BOTH, expand=True)
    ann_root.protocol('WM_DELETE_WINDOW', aw.handle_close)
    ann_root.mainloop()   # blocks until on_result destroys ann_root


# ---------------------------------------------------------------------------
# Embedding
# ---------------------------------------------------------------------------

def build_embedded_page(parent: tk.Widget, *,
                        initial_superdir: str | None = None,
                        on_done=None,
                        auto_detect_names: bool = False,
                        records_provider=None,
                        on_busy=None,
                        on_compiled=None,
                        pair_runs=False,
                        save_vqvae=False,
                        save_vit=True) -> ttk.Frame:
    """
    Build this tool's discover-and-compile UI as a Frame suitable for
    embedding in a larger application, e.g. a wizard page.

    Directory (+ optional Coulter CSV) fields and a "Discover Samples"
    button stand in for the CLI's positional/--coulter arguments; clicking
    it runs compile_experiment() (+ _load_coulter if a CSV was given) and
    embeds a fresh CompileAnnotationWindow below, whose Done button writes
    the workbook via _write_output() — same as the standalone path, just
    without an owned window to close.

    `on_done`, if given, is called after a successful compile (i.e. after
    the embedded window's Done button is clicked) — e.g. a wizard hosting
    this as its final page can pass its own root.destroy to close on Done.

    `auto_detect_names` opens the "Auto-detect from names" dialog each time
    Discover Samples builds a fresh annotation table (unless saved
    annotations were restored — see CompileAnnotationWindow).
    `records_provider(superdir) -> records`, if given, replaces the call to
    compile_experiment() — the wizard passes its sample_qc.RecordsCache so
    samples already loaded for QC aren't loaded again.

    Done writes the workbook (and crop cache) in a worker thread, with a
    progress bar and the current step under the directory fields, so the
    window stays responsive; Done and Discover are disabled meanwhile.
    `on_busy(bool)` is called when that write starts / ends (e.g. a wizard
    locks its navigation), and `on_compiled(info)` after a successful write,
    before `on_done`, with a dict: out_dir, n_samples, custom_cols,
    column_sources, checkbox_cols, coulter_pairs, completed, run_groups (the
    number of run-pairing groups written).

    `pair_runs` adds a step after annotation: the annotation table's Done
    (relabelled "Next: pair runs →") swaps in a run_pairing.RunPairingPanel,
    where samples measured in different fluids (h2o / d2o / optiprep) are
    grouped — optionally, per sample — and its Compile writes the workbook
    with a 'pairing' sheet (see run_pairing). "← Back to annotations" returns
    to the annotation table with its edits intact. It may be a bool or a
    callable() -> bool, read when the annotation table's Done is clicked (a
    host can offer the choice elsewhere); after changing it, call the
    returned frame's `refresh_pair_runs()` to relabel an open table's Done.

    `save_vqvae` / `save_vit` choose the ML caches written beside the workbook
    (the VQ-VAE crop cache, off by default; the vision transformer cache for
    smr_vision, on by default). Like `pair_runs`, each may be a bool or a
    callable() -> bool, read when the write starts. on_compiled's info also
    gets `caches`: the names of the caches selected.

    The returned frame has `primary_action()` (Discover, or Done / Compile
    on whichever table is open) and `is_busy()` for a host's shortcuts.
    """
    page = ttk.Frame(parent)

    def _flag(value) -> bool:
        return bool(value() if callable(value) else value)

    def _pairing() -> bool:
        return _flag(pair_runs)

    def _done_text() -> str:
        return 'Next: pair runs →' if _pairing() else 'Done'

    top = ttk.Frame(page)
    top.pack(fill=tk.X, padx=8, pady=8)
    top.columnconfigure(1, weight=1)

    ttk.Label(top, text='Experiment superdir:').grid(row=0, column=0, sticky='w')
    superdir_var = tk.StringVar(value=initial_superdir or '')
    ttk.Entry(top, textvariable=superdir_var).grid(
        row=0, column=1, sticky='ew', padx=(6, 6))

    def _browse_superdir():
        chosen = filedialog.askdirectory(
            title='Select experiment superdir',
            initialdir=superdir_var.get() or None)
        if chosen:
            superdir_var.set(chosen)

    ttk.Button(top, text='Browse…', command=_browse_superdir).grid(row=0, column=2)

    ttk.Label(top, text='Coulter CSV (optional):').grid(
        row=1, column=0, sticky='w', pady=(6, 0))
    coulter_var = tk.StringVar(value='')
    ttk.Entry(top, textvariable=coulter_var).grid(
        row=1, column=1, sticky='ew', padx=(6, 6), pady=(6, 0))

    def _browse_coulter():
        chosen = filedialog.askopenfilename(
            title='Select Coulter Counter CSV',
            initialdir=(str(Path(coulter_var.get()).parent)
                       if coulter_var.get() else None),
            filetypes=[('CSV files', '*.csv'), ('All files', '*.*')])
        if chosen:
            coulter_var.set(chosen)

    ttk.Button(top, text='Browse…', command=_browse_coulter).grid(
        row=1, column=2, pady=(6, 0))

    status_var = tk.StringVar(value='')
    status_label = ttk.Label(page, textvariable=status_var, foreground='#a00')
    status_label.pack(fill=tk.X, padx=8)

    _STATUS_COLORS = {'error': '#a00', 'progress': '#8a6d00', 'done': '#1a6b1a'}

    def _set_status(text: str, kind: str = 'error'):
        status_label.configure(foreground=_STATUS_COLORS[kind])
        status_var.set(text)

    # Lazy: gating.common pulls in matplotlib, which headless compiles don't need.
    from gating.common import green_progressbar_style
    progress_bar = ttk.Progressbar(page, mode='determinate', maximum=1.0,
                                   style=green_progressbar_style())
    busy = {'value': False}

    panel_container = ttk.Frame(page)
    panel_container.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))

    def _set_busy(value: bool):
        busy['value'] = value
        discover_btn.state(['disabled'] if value else ['!disabled'])
        if value:
            progress_bar['value'] = 0.0
            progress_bar.pack(fill=tk.X, padx=8, pady=(2, 0), before=panel_container)
        else:
            progress_bar.pack_forget()
        if on_busy is not None:
            on_busy(value)

    def _discover():
        if busy['value']:
            return
        for child in panel_container.winfo_children():
            child.destroy()
        status_var.set('')

        superdir_text = superdir_var.get().strip()
        if not superdir_text:
            _set_status('Choose an experiment superdir first.')
            return
        superdir = Path(superdir_text)
        if not superdir.is_dir():
            _set_status(f'Directory not found: {superdir}')
            return

        coulter_text = coulter_var.get().strip()
        coulter_cols: list = []
        if coulter_text:
            coulter_path = Path(coulter_text)
            if not coulter_path.is_file():
                _set_status(f'Coulter CSV not found: {coulter_path}')
                return
            coulter_cols = list(_load_coulter(coulter_path).columns)

        records = (records_provider(superdir) if records_provider is not None
                   else compile_experiment(superdir))
        if not records:
            _set_status(f'No sample data found under {superdir}.')
            return

        pair_panel: list = []    # the RunPairingPanel, once built

        def on_result(completed, pairing, annotations, custom_cols,
                     checkbox_cols, ordered_samples):
            if not (_pairing() and completed):
                _write(completed, pairing, annotations, custom_cols,
                       checkbox_cols, ordered_samples, None)
                return
            # Pairing step: keep the annotation table (packed away) so Back
            # returns to it as it was.
            args = (completed, pairing, annotations, custom_cols,
                    checkbox_cols, ordered_samples)

            def back():
                pair_panel[0].pack_forget()
                aw.pack(fill=tk.BOTH, expand=True)
                aw._done_btn.config(state=tk.NORMAL)

            def done(assignments):
                _write(*args, assignments)

            if not pair_panel:
                pair_panel.append(run_pairing.RunPairingPanel(
                    panel_container, [r['name'] for r in records],
                    state_path=superdir / run_pairing.STATE_FILENAME))
            panel = pair_panel[0]
            panel._on_back, panel._on_done = back, done
            panel.set_annotations(annotations, custom_cols, ordered_samples)
            aw.pack_forget()
            panel.pack(fill=tk.BOTH, expand=True)

        def _write(completed, pairing, annotations, custom_cols,
                   checkbox_cols, ordered_samples, run_pairs):
            note = ('Closed without Done — compiling without annotations or '
                    'Coulter associations. ' if not completed else '')
            column_sources = dict(aw.column_sources)
            run_groups = len({a['group'] for a in (run_pairs or {}).values() if a['group']})
            want_vqvae, want_vit = _flag(save_vqvae), _flag(save_vit)
            caches = ([n for n, on in (('vision transformer', want_vit),
                                       ('VQ-VAE', want_vqvae)) if on])
            _set_status(f'{note}Compiling…', kind='progress')
            _set_busy(True)

            # The write runs in a worker thread (it can take minutes with a
            # crop cache); it reports through this queue, drained on Tk's
            # thread, and never touches a widget itself.
            msgs: queue.Queue = queue.Queue()

            def work():
                try:
                    out = _write_output(
                        superdir, records, pairing, annotations, custom_cols,
                        checkbox_cols, ordered_samples, want_vqvae,
                        column_sources=column_sources,
                        progress=lambda f, text: msgs.put(('progress', f, text)),
                        run_pairs=run_pairs, save_vit=want_vit)
                    msgs.put(('done', out))
                except Exception as exc:   # reported in the page, not just a traceback
                    import traceback
                    traceback.print_exc()
                    msgs.put(('error', f'{type(exc).__name__}: {exc}'))

            def poll():
                finished = None
                while True:
                    try:
                        msg = msgs.get_nowait()
                    except queue.Empty:
                        break
                    if msg[0] == 'progress':
                        progress_bar['value'] = msg[1]
                        _set_status(f'{note}Compiling — {msg[2]}…', kind='progress')
                    else:
                        finished = msg
                if finished is None:
                    tk_gc.tick()
                    page.after(100, poll)
                    return
                tk_gc.resume()
                _set_busy(False)
                if finished[0] == 'error':
                    _set_status(f'Compile failed: {finished[1]} — fix the problem and click '
                                f'Done again.', kind='error')
                    if run_pairs is not None and pair_panel and pair_panel[0].winfo_exists():
                        pair_panel[0].enable_done()
                    elif aw.winfo_exists():
                        aw._done_btn.config(state=tk.NORMAL)
                    return
                out_dir = finished[1]
                _set_status(f'Compiled -> {out_dir}', kind='done')
                if on_compiled is not None:
                    try:
                        on_compiled({
                            'out_dir': out_dir, 'n_samples': len(records),
                            'custom_cols': list(custom_cols),
                            'column_sources': {c: v for c, v in column_sources.items()
                                               if c in custom_cols},
                            'checkbox_cols': sorted(checkbox_cols),
                            'coulter_pairs': sum(1 for v in pairing.values() if v),
                            'completed': completed,
                            'run_groups': run_groups,
                            'caches': caches})
                    except Exception as exc:
                        print(f'  [warn] on_compiled failed: {exc}')
                if on_done is not None:
                    on_done()

            # GC stays on Tk's thread while the worker runs (see tk_gc).
            tk_gc.pause()
            threading.Thread(target=work, daemon=True).start()
            page.after(100, poll)

        volume_names = {r['name'] for r in records if r['has_volume']}
        state_path, seed_xlsx = _annotation_sources(superdir)
        aw = CompileAnnotationWindow(
            panel_container, [r['name'] for r in records], volume_names,
            coulter_cols, on_result=on_result,
            auto_detect_on_open=auto_detect_names,
            state_path=state_path, seed_xlsx=seed_xlsx,
            done_text=_done_text())
        aw.pack(fill=tk.BOTH, expand=True)

    discover_btn = ttk.Button(top, text='Discover Samples', command=_discover)
    discover_btn.grid(row=2, column=1, sticky='w', pady=(8, 0))

    def primary_action():
        """Discover, or Done / Compile on whichever table is open."""
        if busy['value']:
            return
        panels = [w for w in panel_container.winfo_children()
                  if isinstance(w, run_pairing.RunPairingPanel) and w.winfo_ismapped()]
        if panels:
            panels[0].finish()
            return
        windows = [w for w in panel_container.winfo_children()
                   if isinstance(w, CompileAnnotationWindow)]
        if windows:
            if str(windows[0]._done_btn['state']) != tk.DISABLED:
                windows[0]._finish()
        else:
            _discover()

    def refresh_pair_runs():
        """Relabel an open annotation table's Done for the current pair_runs,
        and leave an open run-pairing table (back to the annotations) when
        pair_runs is now off, so Compile can't write a pairing sheet."""
        if not _pairing() and not busy['value']:
            for w in panel_container.winfo_children():
                if (isinstance(w, run_pairing.RunPairingPanel) and w.winfo_manager()
                        and w._on_back is not None):
                    w._on_back()
        for w in panel_container.winfo_children():
            if isinstance(w, CompileAnnotationWindow):
                w._done_btn.config(text=_done_text())

    def set_superdir(text: str):
        """Point the directory field at another experiment and drop the open
        table (it belongs to the previous one). Ignored while compiling, and
        when the field already names that directory."""
        if busy['value']:
            return
        old = superdir_var.get().strip()
        new = (text or '').strip()
        if old and new and density_categories.same_path(old, new):
            return
        superdir_var.set(new)
        for child in panel_container.winfo_children():
            child.destroy()
        status_var.set('')

    page.primary_action = primary_action
    page.refresh_pair_runs = refresh_pair_runs
    page.set_superdir = set_superdir
    page.is_busy = lambda: busy['value']
    return page


if __name__ == '__main__':
    main()
