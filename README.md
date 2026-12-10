# biophys_helpers

Helper scripts for analyzing biophysical single-cell data from **Coulter counter**
(cell volume), **SMR / suspended microchannel resonator** (buoyant mass), and
**imaging fluorescence exclusion (iFXM)** instruments.

The scripts fall into two kinds:

- **Batch / CLI** tools that process directories and write output non-interactively.
- **Interactive GUI** tools (tkinter / matplotlib) for gating, pairing, annotation,
  and browsing. These open a window and must be run on a machine with a display.

---

## Installation

The project ships a conda environment spec ([`environment.yaml`](environment.yaml)):

```bash
conda env create -f environment.yaml
conda activate biophys_helpers
```

This installs Python 3.12 plus `numpy`, `scipy`, `pandas`, `openpyxl`, `matplotlib`,
`pyyaml`, `h5py`, `pytables`, `pillow`, and `pyarrow`.

> **Notes**
> - When adding or referencing a new third-party dependency, add it to
>   [`environment.yaml`](environment.yaml) in the same change — including backends an
>   existing library needs (e.g. `openpyxl` for pandas `.xlsx` I/O). See
>   [`CLAUDE.md`](CLAUDE.md) for the full policy.
> - **openpyxl** is the backend `pandas` uses to write the `experiment_data.xlsx`
>   workbook from `compile_experiment.py`. It is an optional pandas extra, so a missing
>   install only surfaces at write time.
> - **PyTables** (the `tables` module) is what `pandas` uses to write the `data.h5`
>   HDFStore file from `pair_bm_runs.py`. Also an optional pandas backend; install via
>   conda (preferred on Windows: `conda install -n biophys_helpers pytables`) rather than pip.
> - **SciPy** is used only by the deprecated SMR/FXM cross-correlation pairing scripts
>   (`deprecated/`, via `pipeline/stage2/pairing_utils.py`).
> - **h5py** reads the SMRFXMAnalysis `*_CELLGROUPED.hdf5` files (volume, pairing/density
>   and analysis status) in `compile_experiment.py`, `gate_experiments_inplace.py`,
>   `browse_h5.py` and the analysis wizard's imaging-analysis step.
> - **Pillow** (`PIL`) is required by `browse_experiment.py` for image display, and by the
>   Images tab in `browse_pt.py`, which renders crops decoded straight from a `.pt` blob.
> - **pyarrow** is the Parquet reader behind `browse_parquet.py`, and is also what
>   `browse_pt.py` uses to read the sibling metadata parquet next to a crop cache,
>   what `compile_experiment.py` / `concat_vqvae_caches.py` write the merged crop
>   metadata with, and what the analysis wizard's Summary step counts crops from. Like
>   `openpyxl`, pandas treats it as an optional extra, so it must be installed explicitly.
> - **No PyTorch is needed** to inspect `.pt` files. `browse_pt.py` parses the zip
>   archive and stubs the pickle, recovering every tensor shape, dtype and device without
>   a ~2 GB `torch` install and without reading any tensor data. Its Images tab reads crop
>   pixels the same way, by seeking into the raw storage blob.
> - The GUI tools (`analysis_wizard`, `new_analysis_dir`, `crop_smr_timeseries`, `gate_*`,
>   `pair_bm_runs`, `annotate_coulter_samples`, `annotate_sickle_cells`, `browse_experiment`,
>   `browse_h5`, `browse_parquet`, `browse_pt`, and the GUI forms of
>   `calculate_baseline_density` / `compile_experiment`) require a display — except
>   `browse_h5.py`, `browse_parquet.py` and `browse_pt.py` with `--dump`, which print to
>   stdout. They are
>   cross-platform (macOS / Windows / Linux); on macOS the tkinter theme is forced to
>   `clam` so table row colors render correctly. The analysis wizard's notification
>   sound and taskbar flash ([`desktop_notify.py`](desktop_notify.py), standard library
>   only) work on Windows; elsewhere they fall back to the Tk bell or do nothing. Scripts that scan external
>   (exFAT/FAT) drives skip macOS AppleDouble sidecar files (`._*`) via
>   [`fsutil.py`](fsutil.py).

**Tests.** Unit tests live in [`tests/`](tests/) and use the standard library's `unittest`
(no pytest needed):

```bash
python -m unittest discover -s tests
```

**Per-user settings** (not in the repo):
- `~/.biophys_helpers/sample_name_rules.json` — the sample-name parsing rules used by
  `compile_experiment.py`'s *Auto-detect from names* (created when you first save a rule).
- `~/.biophys_helpers/wizard_state.json` — the analysis wizard's remembered settings
  ([`user_state.py`](user_state.py)): last and recent experiment directories, window
  size / position / maximized, sidebar widths, the per-sample reference-frequency box,
  the last calibration JSON used for baseline density, and the notification sound.
  Delete it to reset them.
- `SMRFXM_PYTHON` / `SMRFXM_REPO` environment variables — where the analysis wizard finds
  the `paella_analysis` Python and the SMRFXMAnalysis checkout (defaults: the
  `paella_analysis` conda env beside this one, and `../SMRFXMAnalysis`).

---

## Typical workflow

The usual path through one experiment is the [analysis wizard](#analysis-wizard), which
walks the middle of this chain step by step:

```
SMR binaries ──> crop_smr_timeseries.py ──> (MATLAB SMR analysis) ──> <sample>/*_mass_results/
                                                                       (buoyant mass CSV)
                                                   │
       calculate_baseline_density.py  <────────────┤  per-sample fluid baseline density,
       (+ density categories)                      │  samples grouped by shared media density
                │                                  │
                ▼                                  │
iFXM images ──> SMRFXMAnalysis batch run  ─────────┼──> <sample>/*_imaging_fxm_results/
                (one run per density category)     │      *_CELLGROUPED.hdf5   (volume, mass↔volume
                                                   │                            pairing, density)
                                                   │      *_CELLGROUPED.pt + _metadata.parquet
                                                   │                           (VQ-VAE crop cache)
                                                   ▼
                     gate_experiments_inplace.py  (mass + volume gates ──> <sample>/*_gating/*.yaml)
                                                   │
                                                   ▼
                     compile_experiment.py ──> *_compiled/{experiment_data.xlsx,
                     (annotate samples;                   <exp>_vit_cache/ (smr_vision),
                      auto-detect from names)             concat_vqvae_cache.pt + .parquet}
                                                           │
                                                   ┌───────┴────────┐
                                                   ▼                ▼
                     new_analysis_dir.py           annotate_sickle_cells.py ──> make_sickle_montage.py
                     (scaffold downstream          browse_pt.py / browse_parquet.py / browse_h5.py
                      analysis; plotting plugin)

Coulter .#m4 files ──> extract_coulter_data.py ──> *_sc_volumes.csv ──> annotate_coulter_samples.py
                                                                    └─> gate_bm_coulter.py

Population-level / legacy CSV tools:
  aggregate_bm_vol_files.py  (collect mass CSVs [+ legacy *_ProcessedVolumes.csv] ──> mass_pg.csv)
  gate_bm_coulter.py         (gate one aggregated CSV into a new dir)
  pair_bm_runs.py            (multi-fluid density grouping of BM runs)

VQ-VAE crop caches across experiments: concat_vqvae_caches.py ──> *_vqvae_concat/
  (compile_experiment.py does the same merge for one experiment into its *_compiled/ dir)

Vision transformer cache (smr_vision bundle, vit_cache.py) for an experiment compiled
before it existed, without the wizard: add_vit_cache.py <experiment> [...] [--dry-run]
[--stain SAMPLE=STAIN] [--force] ──> <newest *_compiled>/<experiment>_vit_cache/
  (also the wizard Summary page's "Add to this compile…" button)

Housekeeping: prune_timestamped_subdirs.py

Provenance: the analysis wizard records each checkpoint above in <experiment>/analysis_log.md
  (copied into the data_analysis dir with the compiled data)
```

The standalone SMR/FXM cross-correlation pairing scripts are retired: pairing now comes
from SMRFXMAnalysis' `*_CELLGROUPED.hdf5` (see [Deprecated](#deprecated)).

---

## Analysis wizard

### `analysis_wizard.py`  · _GUI_

One-stop-shop wizard that walks one experiment through the pipeline above as a
sequence of step pages, embedding the existing GUIs for
`calculate_baseline_density.py`, `gate_experiments_inplace.py` (combined
mass + volume mode), `compile_experiment.py` and `new_analysis_dir.py` rather than
reimplementing them. Each of those scripts still works standalone exactly as
documented below — the wizard just calls a `build_embedded_page(...)` function each
one exposes for this purpose.

A **step sidebar** on the left (drag its edge to resize) lists every step with its
status read from disk (✓ done, ◐ partial, ! stale, ○ not started) and jumps to any
step on click; **Previous / Next** walk them in order. The experiment directory is
shared by every page (typing in one updates the others live) and remembered between
sessions, along with the window layout (see *Remembered settings* below).

1. **Overview** — the experiment directory (starts at the last one used; type, paste
   or **Browse** to change it, or pick it from **Recent ▾** — the last 10 — or
   **Newest in raw_data**, the latest date-named folder in `D:\raw_data`, calibration
   folders excluded) and a checklist of where the experiment is, read from
   disk by [`experiment_status.py`](experiment_status.py): buoyant mass (the MATLAB
   SMR analysis, run outside the wizard), baseline density & categories, imaging per
   category, gating, compile (flagged *stale* when gate files, the samples' newest
   imaging HDF5s or the saved annotations changed after it), and the new analysis
   dir, each with an **Open** button. **Continue where I left off** jumps to the
   first unfinished step after the furthest finished one (**Go to the summary**
   once everything is done); **Open analysis log** opens the experiment's log.
   **Analysis type** picks **Standard** or **D2O-paired**, which adds the run-pairing
   table to step 6 (below). It starts on Standard (`--pair-runs` starts it on
   D2O-paired), and switches to D2O-paired for an experiment that already has a
   saved `run_pairing.json`.
   A **Sample names** check runs the auto-detect rules over the sample folder names
   up front: it lists tokens no rule recognises and **possible typos** (a rare token
   spelled almost like a known word, e.g. `prolfi` ≈ `prolif`, or two values of one
   column spelled almost alike, e.g. drug `wnk436` / `wnk463` — numbers that merely
   differ, like `150mM` / `180mM`, are not flagged), so a misnamed folder can be fixed
   before it is analysed. **Review names…** opens the auto-detect dialog to turn
   tokens into columns or ignore them (saved to your rules). Information only — it
   never blocks Next.
2. **Baseline density & categories** — `calculate_baseline_density.py`'s GUI with
   its **density categories** (see that section): group the samples to be
   imaging-analysed at one shared media density, with **Skip** for samples not to
   analyse. A directory's last saved result (`*_baseline_density.csv`) and its
   categories are shown straight away, without re-running. The calibration JSON is
   filled in automatically (the experiment folder's own, else the last one used —
   see that section); Browse or typing always wins. Next needs every sample in a
   category.
3. **Imaging analysis by category** — one card per category (samples, their
   densities and reference frequencies, the mean, on-disk analysis status) with a
   **Copy for batch window** button. SMRFXMAnalysis' Bulk Run Queue window opens
   automatically the first time this page is shown (directly, already scanned on the
   experiment directory, in the `paella_analysis` env; **Open batch analysis
   window** reopens it). In that window, **Paste category** ticks exactly the
   category's samples and locks the media density to its mean (with an override).
   Status is read from the samples' HDF5s on showing the page, every 30 s, and on
   **Refresh status**: a category is *Analysed* once every sample's newest
   `*_imaging_fxm_results` run has finished volume and density analysis at that
   category's density (4 decimals; BF-only systems need only the image stage,
   samples with no image binaries have nothing to analyse), *Needs rerun* when a
   sample ran at a different density. Next needs every category analysed; a sample
   that can't be analysed can be moved to Skip in step 2. **Notifications:** when a
   check finds a category newly analysed ("✓ Sucrose analysed — 2 categories left",
   or "all categories done — Next is unlocked"), or the batch window closes (with
   **Show log** if it exited with an error), a message bar appears at the top of the
   page, the Windows notification sound plays (untick **Sound** to mute; remembered)
   and the wizard's taskbar button flashes if it isn't in front.
4. **Gating: Buoyant Mass + Volume** — `gate_experiments_inplace.py` in combined
   mode: mass, normalized baseline, baseline slope, average node deviation and iFXM
   volume, all gated per-sample together (see below). Auto-discovers as soon as the
   directory is set. Next needs **Finalize gating** — or every sample already having
   a gate file on disk, which Next then keeps as they are.
5. **Sample QC** — [`sample_qc.py`](sample_qc.py): one row per sample with its
   category and baseline density, mass cells (before / after gates), paired cells
   as a share of the mass cells and of the imaged cells, cells and crops kept after
   gating, whether it has a gate file, and its imaging status. Rows are flagged
   (highlighted) for: no gate file; paired share of mass cells under 20% or under
   half the experiment median; gates keeping under half the median fraction; under
   100 cells kept; imaging pending or run at a different density than its category.
   Click a header to sort. Loads in the background; the loaded samples are reused
   by step 6 as long as nothing it reads changed on disk. Nothing here blocks Next.
6. **Compile experiment** — `compile_experiment.py`'s GUI, directory pre-filled but
   still requiring an explicit **Discover Samples** click. The annotation table is
   saved as you edit (`<experiment>/compile_annotations.json`) and restored on the
   next Discover, so re-compiling after re-gating doesn't mean re-annotating; with
   no saved file it is seeded from the previous compile's metadata sheet. A table
   that starts empty opens **Auto-detect from names**. Done writes the workbook and
   crop cache in the background with a progress bar and the current step (sample
   *n*/*N*, crop cache); the wizard's navigation is locked until it finishes (closing
   the window asks first), an error is shown on the page with Done re-enabled, and a
   successful compile advances. Next needs a successful **Done** in this session — an
   existing compiled folder on disk doesn't count, and finalizing new gates or
   switching experiments locks it again. The sidebar can still jump ahead.

   When the Overview's **Analysis type** is **D2O-paired**, the annotation table's Done becomes **Next: pair runs →**
   and opens a run-pairing table: group each sample with its runs in the other
   fluids (h2o / d2o / optiprep). Run types are detected from the names (or an
   annotation column holding them) and can be set per cell or with **Set Run
   Type…**. **Auto-pair from annotations…** groups samples whose annotation
   values match on the ticked columns (time-like columns are unticked by
   default, since paired runs are measured at different times). A condition with
   a repeated run type is left for you to pair by hand. Pairing is optional per
   sample; Compile only waits on a group of one, a grouped sample with no run
   type, or a run type twice in a group. **← Back to annotations** keeps both
   tables' edits. The pairing is saved as you edit
   (`<experiment>/run_pairing.json`, which also marks a compile stale) and
   written to the workbook's `pairing` sheet.
7. **New analysis dir** — `new_analysis_dir.py`'s GUI, using the shared directory as
   its raw data dir (no list picker): **Create** scaffolds the code and
   data_analysis dirs named after it, then offers to copy in its `*_compiled` and
   `*_gating_summary` dirs. The compiled dir's VQ-VAE crop cache
   (`concat_vqvae_cache.pt` + metadata parquet, often GBs) has its own checkbox, off by
   default: unticked, the compiled dir is copied without it (noted in the analysis log). A finished copy also copies the analysis log into
   `<data_analysis>/<name>/` and moves on to the summary; Close closes the wizard.
8. **Summary** — what was produced, each with an **Open** button: the experiment, the
   newest compiled folder, its workbook (size), its crop cache (size and crop count),
   the analysis and code folders, and the analysis log. A ready-to-paste prompt for
   the biophys-plotting plugin (`Plot my experiment: <…>\data\experiment_data.xlsx`)
   with **Copy**, the final checklist, and any Sample QC flags still standing.

**Analysis log.** The wizard appends its checkpoints to
`<experiment>/analysis_log.md` ([`analysis_log.py`](analysis_log.py)), a plain
Markdown file with one section per session: baseline density runs (calibration file
and where it came from, reference-frequency mode, the CSV written), the density
categories whenever you leave step 2 with changes (names, mean densities, members),
each category's imaging as the wizard sees it complete, gating finalized (or the
existing gate files kept), each compile (output folder, annotation columns and which
were auto-detected) with the Sample QC flags at that moment, the new analysis dir,
and the copy. Only checkpoints are logged, not individual edits.

**Keyboard shortcuts.** **Alt+→ / Alt+←** Next / Previous; **Ctrl+1…8** jump to a
step; **Ctrl+Enter** the step's main action (Overview: Continue; baseline: Run;
imaging: Refresh status; gating: Finalize gating; QC: Recompute; compile: Discover,
or Done once the table is open; new analysis dir: Create, then Copy; summary: copy
the plotting prompt); **F5** refresh status. All but Ctrl+Enter are ignored while
typing in a text field. They are listed in the bottom bar and in tooltips.

**Remembered settings** (`~/.biophys_helpers/wizard_state.json`): the last and
recent experiments, the window's size, position and maximized state (a position
that is no longer on any monitor is dropped), both sidebar widths, the per-sample
reference-frequency box, the last calibration JSON and the notification sound.

The batch window is found at the `paella_analysis` conda env beside this one
and an `SMRFXMAnalysis` checkout beside this repo (whatever branch it has
checked out); set the `SMRFXM_PYTHON` (its `python.exe`) and `SMRFXM_REPO`
environment variables to override either. If it exits during startup, the
wizard shows the tail of `%TEMP%\analysis_wizard_batch_window.log`.

```bash
python analysis_wizard.py
python analysis_wizard.py --pair-runs   # start with "D2O-paired" selected on the Overview
```

**Running it as an `analysis-wizard` shell command (Windows)**

Add a function like the following to your PowerShell profile (`$PROFILE`;
typically `Documents\WindowsPowerShell\Microsoft.PowerShell_profile.ps1`)
to launch the wizard from any shell, using the `biophys_helpers` conda env's
interpreter directly (no `conda activate` needed):

```powershell
function analysis-wizard {
    & "C:\Users\<you>\anaconda3\envs\biophys_helpers\python.exe" "C:\path\to\biophys_helpers\analysis_wizard.py" @args
}
```

Reload the profile (`. $PROFILE`, or open a new shell) and run:

```powershell
analysis-wizard
```

### `new_analysis_dir.py`  · _GUI_

Scaffolds a new downstream analysis and pulls in its compiled raw data. Lists
the subdirs of `RAW_DATA_DIR` (newest first, filterable); the chosen dir's name
becomes the analysis name `<name>`, and it creates

- `<BIOPHYS_CODE_DIR>/<name>/` — code (plotting drivers etc.)
- `<DATA_ANALYSIS_DIR>/<name>/{data,fig}/` — data + figures

then looks in the chosen raw dir for the newest `*_compiled` (contents →
`<name>/data/`) and `*_gating_summary` (→ `<name>/gating/`) and offers to copy
them, with a progress bar and cancel. Nothing is copied until you click Copy,
and existing files are never overwritten. The compiled dir's VQ-VAE crop cache
(`concat_vqvae_cache.pt` + `concat_vqvae_cache_metadata.parquet`) is left out
unless its own checkbox — unticked by default — is ticked.

The three paths are machine-specific constants at the top of the script — edit
them when running on a different computer. The analysis wizard uses them too:
`RAW_DATA_DIR` for **Newest in raw_data**, and the other two for its Summary step.

In the wizard (step 7), a finished copy also places the experiment's
`analysis_log.md` in `<DATA_ANALYSIS_DIR>/<name>/` and moves on to the summary.

```bash
python new_analysis_dir.py            # pick from the list
python new_analysis_dir.py wnki       # prefill the list filter
```

---

## Coulter counter

### `extract_coulter_data.py`  · _batch_

Parses a directory of Coulter counter `.#m4` files and writes output files into a
timestamped `<YYYYMMDD-HHMMSS>_coulter-processed/` directory. Outputs include:

- `<dirname>_sc_volumes.csv` — all single-cell volume measurements (ungated), one column per file, NaN-padded to equal length
- `<dirname>_volume_stats.csv` — summary statistics pre-selected in the Multisizer software, one column per file
- `fig/<sample>.png` — ungated histogram per sample

**Usage**

```
python extract_coulter_data.py <directory> [-stats] [-single-stats] [-r]
```

| Argument | Description |
|---|---|
| `directory` | Path to folder containing `.#m4` files |
| _(no flags)_ | Write single-cell volumes CSV and histograms (default) |
| `-stats` | Write only the stats CSV (no volumes, no histograms) |
| `-single-stats` | Write both the single-cell volumes CSV and the stats CSV + histograms |
| `-r` | Recursively include `.#m4` files from subdirectories; column names are prefixed with the relative subdir path |

**Examples**

```bash
# Write single-cell volumes CSV and histograms (default)
python extract_coulter_data.py "E:/data/my_experiment"

# Write only the stats CSV
python extract_coulter_data.py "E:/data/my_experiment" -stats

# Write both single-cell volumes CSV and stats CSV + histograms
python extract_coulter_data.py "E:/data/my_experiment" -single-stats

# Include .#m4 files from all subdirectories
python extract_coulter_data.py "E:/data/my_experiment" -r
```

---

## SMR / buoyant mass

### `crop_smr_timeseries.py`  · _GUI_

Interactive GUI for cropping junk data from raw SMR binary run files. A directory
containing three binary files (`prefix_frequencies`, `prefix_valvestates`,
`prefix_time`) is loaded and displayed chunk-by-chunk so that large datasets
(millions to tens of millions of points) can be navigated efficiently. You mark one
or more removal regions on the frequency-vs-time plot, then save the cropped binary
files to a new directory.

**Workflow**

1. The three binary files in the supplied directory are discovered and loaded into memory.
2. The frequency signal is shown in fixed-size chunks; **Prev / Next** navigate between chunks.
3. To mark a removal region, click **"Set lower boundary"** then click the plot to place
   the lower boundary (red dashed line); then **"Set upper boundary"** and click to place
   the upper boundary. The region between is shaded red.
4. Multiple regions can be added across any chunks. **Delete** removes a committed region.
5. **Crop & Save** writes the three cropped binary files (and copies any `.json` / image
   files) to `<input_dir>_cropped/` alongside the input directory.

**Usage**

```
python crop_smr_timeseries.py <directory> [--chunk-size N]
```

| Argument | Description |
|---|---|
| `directory` | Path containing the three SMR binary files |
| `--chunk-size N` | Number of data points per displayed chunk (default: `100000`) |

**Examples**

```bash
# Crop a run with the default chunk size
python crop_smr_timeseries.py "E:/data/2026-05-22_run01"

# Use a larger chunk for faster navigation of very long runs
python crop_smr_timeseries.py "E:/data/2026-05-22_run01" --chunk-size 500000
```

---

### `aggregate_bm_vol_files.py`  · _batch_

Aggregates buoyant mass (BM) CSVs from SMR runs and/or FXM volume
(`_ProcessedVolumes.csv`) CSVs from iFXM runs across one or more experiment
superdirectories. Results are copied into a timestamped output directory organised
by data type and superdir name. Also writes a combined `mass_pg.csv` summary and
per-sample histogram PNGs.

> **Volume is legacy-only here.** It collects only `*_ProcessedVolumes.csv` files, which
> current SMRFXMAnalysis runs no longer write (their volume lives in
> `*_CELLGROUPED.hdf5`), so on current data only the BM side is aggregated. For per-sample
> mass + volume use `compile_experiment.py`.

```
<YYYYMMDD-HHMMSS>_aggregated/
  smr_data/
    <superdir_name>/
      <csv files>
  imaging_fxm/
    <superdir_name>/
      <csv files>
  mass_pg.csv
  fig/
    mass_pg/
      <sample>.png
```

**Expected directory structure**

BM files (produced by SMR software) — searched recursively for any directory
named `*_mass_results`; all CSVs within (except `curation_index*.csv`) are collected:
```
<superdir>/
  .../<any_depth>/
    <name>_mass_results/
      <csv files>
```

FXM volume files (produced by SMRFXMAnalysis):
```
<superdir>/
  <sample_subdir>/
    <YYYYMMDD.HHMMSS>_imaging_fxm_results/
      <sample_name>_ProcessedVolumes.csv
```
(runs from before SMRFXMAnalysis dropped its stage1/stage2 split instead nest
the CSV under a `stage2_analysis/` subdirectory; both are checked)

**Usage**

```
python aggregate_bm_vol_files.py <superdir1> [superdir2 ...]
python aggregate_bm_vol_files.py --from-file <paths.txt> [--output <output_dir>]
python aggregate_bm_vol_files.py --summary-only <aggr_dir>
```

| Argument | Description |
|---|---|
| `directories` | One or more superdir paths (positional) |
| `--from-file FILE` | Text file listing superdir paths, one per line |
| `--output DIR` | Parent directory for the output folder (default: parent of first superdir) |
| `--summary-only DIR` | Path to an existing aggregated directory; re-generates `mass_pg.csv` from its `smr_data/` contents without re-copying files |

`--from-file` and positional `directories` are mutually exclusive.
`--output` is compatible with both `directories` and `--from-file`.
`--summary-only` is mutually exclusive with all other arguments.

**Examples**

```bash
# Single superdir
python aggregate_bm_vol_files.py "E:/data/6um_silica"

# Multiple superdirs
python aggregate_bm_vol_files.py "E:/data/6um_silica" "E:/data/10um_silica"
find expm_dir -type d -name "l1210_data_*" | xargs python aggregate_bm_vol_files.py

# Superdirs listed in a text file
python aggregate_bm_vol_files.py --from-file my_experiments.txt

# Specify where the output folder is written
python aggregate_bm_vol_files.py "E:/data/6um_silica" --output "E:/results"
python aggregate_bm_vol_files.py --from-file my_experiments.txt --output "E:/results"

# Re-generate mass_pg.csv from an existing aggregated directory
python aggregate_bm_vol_files.py --summary-only "E:/results/20260324-123456_aggregated"
```

**Example path list file (`my_experiments.txt`)**

```
E:/data/6um_silica
E:/data/10um_silica
E:/data/control_run
```

---

### `calculate_baseline_density.py`  · _batch / GUI_

Computes the **fluid baseline density** for every sample in an experiment superdir
from its buoyant-mass data, and writes a single timestamped summary CSV. For each
sample subdir the newest `*_mass_results` CSV is read (the same discovery convention
as `gate_experiments_inplace.py`), the mean of the per-cell `avg_baseline` column is
taken, and it is converted to a density via a base-frequency / density calibration:

```
baseline_density = (rfreq - mean_avg_baseline - intercept) / slope
```

`slope` and `intercept` come from a calibration JSON; `rfreq` is the experiment's
resonant frequency (Hz). This value is the absolute-density offset to add to the
**relative** `buoyant_density` written by `compile_experiment.py`. The calibration JSON
is required: given on the command line together with the superdir and an rfreq source,
the calculation runs headlessly; otherwise the GUI form opens to collect what's missing.

`rfreq` is either one value applied to every sample (`--rfreq`), or **per-sample**
(`--per-sample-rfreq`): each sample's `reference_frequency` from the newest
`<YYYYMMDD_HHMM>_reference_values.json` (written by the acquisition LabVIEW)
directly inside that sample's subdir. A sample without one gets `rfreq` and
`baseline_density` = `NaN`. In the GUI (standalone or the analysis wizard's
step 2, where it starts ticked), a **Use per-sample reference frequency** checkbox picks the mode; when
ticked, the single-value field is disabled, the results table gains a per-sample
*Ref. frequency* column, and samples with no JSON are unchecked and left out of
the average.

**Density categories (GUI).** Tick samples and use **Add Selection to Category ▾**
(a new category, an existing one, or **Skip (don't analyse)**) to group samples
that will be imaging-analysed at one shared media density; **Remove Selection
from Category** takes them back out. A sample is in at most one category
(moving one asks first), and a category left empty disappears. Rows are coloured
by category, and a resizable sidebar on the right has one box per category: mean
baseline density (over members with a density), n, min/max, an expandable sample
list, rename (✎), delete (🗑) and **Copy**, which puts the category on the
clipboard for SMRFXMAnalysis' Bulk Run Queue (**Paste category** there). The
categories are saved to `<superdir>/density_categories.json` on every change
(name, colour, samples, mean) and restored when that superdir is computed again.
This replaces the old *Mark Selected Red* row marking.

**Calibration JSON (GUI).** While the field is empty (or still holds an automatic
pick), it fills itself whenever the superdir changes: with the newest
`<YYYYMMDD>_density_baseline_calibration.json` directly in the superdir, else with
the calibration of the last successful run (remembered in
`~/.biophys_helpers/wizard_state.json`). A grey note under the field says which.
A path you type or Browse is never replaced; clear the field to go back to the
automatic pick. The per-sample box and the category sidebar's width are
remembered too.

**Output** (written inside `<superdir>`, at the same level as the sample subdirs)

```
<YYYYMMDD_HHMMSS>_baseline_density.csv
    one row per sample: sample, n_cells, mean_avg_baseline, baseline_density,
    rfreq, rfreq_source, slope, intercept, source_csv
    (rfreq_source: 'user' for --rfreq, else the sample's reference-values JSON
    path relative to <superdir>, or empty if it had none)
```

**Usage**

```
python calculate_baseline_density.py <superdir> --rfreq <hz> --calib-json <path>
python calculate_baseline_density.py <superdir> --per-sample-rfreq --calib-json <path>
python calculate_baseline_density.py            # GUI form (with density categories)
```

| Argument | Description |
|---|---|
| `superdir` | Experiment superdir whose immediate subdirs are samples, each with a `*_mass_results` folder |
| `--rfreq HZ` | Resonant frequency in Hz, applied to every sample (this or `--per-sample-rfreq` is required) |
| `--per-sample-rfreq` | Use each sample's own `*_reference_values.json` instead of `--rfreq` |
| `--calib-json PATH` | Calibration JSON with `slope` and `intercept` keys (required for a headless run; without it the GUI opens) |

**Example**

```bash
python calculate_baseline_density.py "E:/data/2026-05-22_tcell_act" \
    --rfreq 1167183 --calib-json "E:/data/density_calibration.json"
```

---

## Gating

Two gating tools share the histogram / cutoff UI in [`gating/common.py`](gating/common.py).
Use `gate_bm_coulter.py` to gate a **single aggregated CSV** into a new output directory,
or `gate_experiments_inplace.py` to gate **per-sample data in place** (writing a YAML gate
file into each sample subfolder, which downstream tools like `pair_bm_runs.py` and
`compile_experiment.py` pick up automatically).

Both cutoff windows include an **X-axis view** control (min/max entry boxes with
**Apply** / **Reset**): typing a range re-bins and redraws the histograms over just
that span, so you can zoom into a single size population before placing cutoffs
without changing the underlying data.

### `gate_bm_coulter.py`  · _GUI_

Interactive GUI for applying upper/lower cutoffs to columns of a `mass_pg.csv` or
single-cell volumes CSV file. Supports both buoyant mass (linear scale) and Coulter
counter volume (log scale) data.

**Workflow**

1. A dialog asks whether you are gating **Buoyant Mass** or **Coulter Counter Volume** data.
   This sets the histogram scale, bin layout, and output directory naming.
2. A scrollable multi-select list of all column names is shown with a running
   counter of columns remaining.
3. Select one or more columns and click **"Set cutoffs for selection"**. A histogram
   window opens showing the selected columns overlaid with shared bin edges.
4. Click once on the histogram to set a lower cutoff (red dashed line), then again
   to set an upper cutoff (blue dashed line). The accepted region is shaded green.
   Use **Reset** to start over, **Accept** to confirm.
5. Repeat steps 3–4 until all columns are assigned. **Done** then becomes available.
6. Output is written to a timestamped directory alongside the input file.

**Output structure**

```
<YYYYMMDD-HHMMSS>_gated_bm_data/    (or _gated_cc_data/ for Coulter Counter Volume)
  <stem>_cutoff.csv         gated data (values outside cutoffs removed, columns NaN-padded)
  <stem>_cutoff_log.txt     per-column removal statistics
  <stem>_cutoff_stats.csv   descriptive statistics on gated data (n, mean, median, mode, std, CV)
  histograms/
    group_01.png            overlaid histogram for each cutoff group, with cutoff lines
    group_02.png
    ...
```

**Usage**

```
python gate_bm_coulter.py <csv_file>
```

| Argument | Description |
|---|---|
| `csv_file` | Path to a CSV file where each column is a dataset (no row index). Typically `mass_pg.csv` from `aggregate_bm_vol_files.py` or a `sc_volumes.csv` from `extract_coulter_data.py`. |

**Examples**

```bash
# Gate buoyant mass data
python gate_bm_coulter.py "E:/results/20260324-123456_aggregated/mass_pg.csv"

# Gate Coulter counter volume data
python gate_bm_coulter.py "E:/data/20260324-123456_coulter-processed/my_experiment_sc_volumes.csv"
```

**Example cutoff log (`mass_pg_cutoff_log.txt`)**

```
apply_bm_cutoffs — Buoyant Mass Cutoff Log
============================================================
Input:   E:/results/.../mass_pg.csv
Output:  mass_pg_cutoff.csv
Run:     2026-03-24 14:32:01

Cutoff groups
------------------------------------------------------------
Group 1   lower = 5.2 pg   upper = 45.7 pg
  tester_6um_silica_rep1_2026-02-10...csv    1842 → 1801  (41 removed, 2.2%)
  tester_6um_silica_rep2_2026-02-10...csv    1956 → 1923  (33 removed, 1.7%)

Total: 3798 → 3724 values retained across 2 column(s)  (74 removed, 1.9%)
```

---

### `gate_experiments_inplace.py`  · _GUI_

Interactive GUI for gating buoyant mass (BM) and iFXM volume data across all sample
subfolders in an experiment superdir, writing the gate bounds **back into each sample
subfolder** as one YAML file (plus a timestamped summary folder in the superdir).

**Workflow**

1. The script discovers each sample subdir's mass table and volume data, and
   shows up to **five** independent histograms in a 2x3 grid — buoyant mass,
   normalized baseline (`avg_baseline` divided by its mean over the first 10%
   of the run), baseline slope (`bl_slope`), and average node deviation
   (`node_dev_mean`), porting the four-attribute gate from this repo's MATLAB
   `gate_mass_results.m`, plus iFXM volume (log x axis). A sample with only
   mass or only volume data just doesn't appear in the other kind's
   histogram(s); the volume histogram is omitted if no sample has volume data.
2. A single window shows the sample list on the left and the histograms on
   the right. Selecting (or deselecting) samples in the list immediately
   previews their overlaid histograms, with shared bin edges — no separate
   step needed to "activate" a selection.
3. Click on a histogram to set a lower cutoff (red dashed line), then again
   for an upper cutoff (blue dashed line); changing the left-list selection
   while doing this restarts the cutoffs for the new selection. Each
   histogram is independently clickable at all times (no per-plot "arm"
   button) and gating each one is optional — the eventual per-sample gate is
   the logical AND of whichever attribute(s) were actually gated. Each gated
   histogram shows a live "Retained: X%" readout (its own data only); the
   bottom bar shows the pooled % of mass cells retained by the AND of every
   mass attribute currently gated and, for samples with matched mass+volume
   cells, the % of paired cells inside both the mass and volume gates.
   **Apply cutoffs** commits the group (confirming first if nothing is
   gated) and returns the panel to an idle preview.
4. Repeat step 2–3 until all samples are assigned; **Finalize gating**
   (highlighted green) then becomes available.
5. **← Back** undoes the last group of cutoffs, restoring those samples to the
   remaining list (can be pressed repeatedly).

**Output**

One gate file per sample subfolder, and a summary folder in the superdir:

```
<sample_subdir>/<YYYYMMDD_HHMMSS>_gating/<sample_subdir_name>_gate.yaml
<superdir>/<YYMMDD.HHMMSS>_gating_summary/
  cutoff_log.txt
  cutoff_stats.csv
  histograms/group_NN.png                (one panel per attribute)
```

The gate file (format defined in [`gating/gates.py`](gating/gates.py)) holds a
`gates:` mapping with `lower`/`upper` for every attribute actually gated for that
sample — any of `mass_pg`, `baseline_norm`, `bl_slope`, `node_dev_mean`, `volume_fl`,
limited to the kinds of data the sample has. `gates: {}` means the sample was
deliberately left ungated (it still supersedes any older gate file on disk).
`compile_experiment.py` applies the AND of all of them. The older separate
`*_bm_gating` / `*_ifxm-vol_gating` folders are no longer written or read.

**Expected directory structure**

```
BM:    <superdir>/<sample_subdir>/<name>_mass_results/<date>_<name>.csv
           columns: mass_pg, avg_baseline, bl_slope, node_dev_mean, peak_time_m
iFXM:  <superdir>/<sample_subdir>/<YYYYMMDD.HHMMSS>_imaging_fxm_results/
           <sample>_CELLGROUPED.hdf5      (table analysis/volume/cells, column volume_fl)
```
(legacy runs without a CELLGROUPED hdf5 fall back to `<sample>_ProcessedVolumes.csv`,
directly in the results dir or under `stage2_analysis/` for runs from before
SMRFXMAnalysis dropped its stage1/stage2 split)

**Usage**

```
python gate_experiments_inplace.py <superdir>
```

| Argument | Description |
|---|---|
| `superdir` | Path to the experiment superdir containing sample subdirs |

**Example**

```bash
python gate_experiments_inplace.py "E:/data/2026-05-22_tcell_act"
```

---

## Pairing, annotation & compilation

### `pair_bm_runs.py`  · _GUI_

Interactive spreadsheet-like GUI for organizing buoyant mass runs from multiple fluid
conditions (h2o, d2o, optiprep) into paired/triplet groups for **population-level SMR
density analysis**. Optionally associates Coulter counter volume data with each sample
group.

**Workflow**

1. Discovers all sample subdirs under the given superdir that contain a `*_mass_results`
   folder with a `mass_pg` CSV. Any gate file from `gate_experiments_inplace.py` is
   pre-loaded so its `mass_pg` thresholds are saved automatically.
2. If `--coulter` is given, that CSV's column names become a per-row **"Coulter Col"**
   dropdown. Setting a Coulter column on any run in a group auto-fills it for all runs
   in that group.
3. Assign each sample a run type (h2o / d2o / optiprep), optional Coulter column, and
   group ID. Custom metadata columns can be added (free-text, checkbox, or
   shared-within-group). **Set Cells…** bulk-assigns a value to a chosen column across
   all selected rows.
4. **Group Selected** associates multiple runs as one biological sample. **Done** writes output.

**Output** (`<superdir>/YYYYMMDD_HHMMSS_populationlevel_smr_pairing/`)

```
metadata.csv   one row per run; all assigned attributes + gate thresholds
data.h5        /metadata DataFrame
               /data/{gid}/{run_type}   full mass CSV per run
               /data/{gid}/coulter      Coulter volumes per group (if a Coulter column assigned)
```

**Usage**

```
python pair_bm_runs.py <superdir> [--coulter <csv_path>]
```

| Argument | Description |
|---|---|
| `superdir` | Path to the experiment superdir |
| `--coulter CSV` | Optional Coulter counter CSV whose columns are sample names |

**Examples**

```bash
# Pair BM runs only
python pair_bm_runs.py "E:/data/2026-05-22_tcell_act"

# Pair BM runs and associate Coulter volume columns
python pair_bm_runs.py "E:/data/2026-05-22_tcell_act" --coulter "E:/data/coulter_sc_volumes_cutoff.csv"
```

---

### `annotate_coulter_samples.py`  · _GUI_

A stripped-down sibling of `pair_bm_runs.py` for **per-sample annotation of Coulter
samples** — no run types, no grouping. Each column of a summary Coulter CSV becomes one
table row; you add custom metadata columns (free-text or yes/no checkbox), edit cells in
place, and bulk-fill with **Set Cells…**.

**Output** (`<csv_dir>/YYYYMMDD_HHMMSS_coulter_sample_annotation/`)

```
metadata.csv       one row per sample; sample_name + all annotation columns
<input_csv_name>   a copy of the input single-cell Coulter CSV, columns
                   reordered to match the metadata row order
```

The `sample_name` column of `metadata.csv` holds the exact column headers of the
copied CSV, so the two files cross-reference by name (and, after reordering, by
position). Both outputs are plain CSVs, so annotation mistakes can be fixed by
editing `metadata.csv` directly.

**Usage**

```
python annotate_coulter_samples.py <coulter_csv>
```

| Argument | Description |
|---|---|
| `coulter_csv` | Summary Coulter CSV whose columns are sample names and rows are volume measurements |

**Example**

```bash
python annotate_coulter_samples.py "E:/data/coulter-processed/my_experiment_sc_volumes.csv"
```

---

### `compile_experiment.py`  · _batch + GUI_

Automatically discovers and compiles **all** per-sample data for an experiment into a
shareable Excel workbook plus a concatenated VQ-VAE crop cache. Given a superdir, it walks
each sample subdir, finds every known data type (BM mass, iFXM volume, pairing, gating,
crops), loads them, and writes structured output. Most-recent is used if multiple of a
type exist.

> **Images now come from the crop cache only.** Earlier versions also wrote an `images.h5`
> of full per-transit BF frames read from each sample's CELLGROUPED file. That output is
> gone, along with `--no-images`, so the field of view *outside* each crop is no longer
> compiled and only samples with a crop cache carry pixels at all. Inspect the crops with
> [`browse_pt.py`](browse_pt.py) (the `browse_images.py` viewer this replaced has been
> removed, since its `images.h5` input no longer exists).

**Recognised sub-subdir types** (all optional)

```
*_mass_results          mass CSV with mass_pg column              -> MASS block
*_imaging_fxm_results   *_CELLGROUPED.hdf5:
                          analysis/density/cells (mass↔volume pairing, status_code
                          'ok' rows)                              -> PAIRED block
                          analysis/volume/cells (FXM-only samples) -> VOLUME block
                        *_CELLGROUPED.pt (+ _metadata.parquet)    -> crop cache
                        (runs from before SMRFXMAnalysis dropped its stage1/stage2
                        split nest these under stage2_analysis/ instead)
<timestamp>_gating      <sample>_gate.yaml from gate_experiments_inplace.py
```

The legacy `*_ProcessedVolumes.csv` and `*_pairing_results/*_PairedSMRVolumes.csv`
sources are no longer read; every sample's volume and pairing come from its
`*_CELLGROUPED.hdf5`.

**Gating.** Every block in the workbook holds only cells passing the logical AND of
every gate in the sample's gate file: the four mass-table gates (`mass_pg`,
`baseline_norm`, `bl_slope`, `node_dev_mean`) filter the MASS block, and also the PAIRED
block via each matched cell's mass-CSV row (`matched_peak_index`); `volume_fl` filters
the PAIRED and VOLUME blocks. The VQ-VAE crop cache (`.pt` + parquet) holds the crops of
exactly the cells the workbook keeps, by cell: a crop (one frame) is kept only if its
`cell_id` is a cell of the sample's PAIRED block — a successful pairing (`status_code ==
'ok'` in `analysis/density/cells`) that passes the gates — or, for a sample whose workbook
block is VOLUME, a successful volume (`status_code == 'ok'` in `analysis/volume/cells`)
within the volume gate. A cell that failed pairing or volume therefore has no crops, even
in a sample with no gate file; on existing data this drops roughly 10–50% of a paired
sample's crops. A sample whose cache can't be filtered is left out of the merge (with a
warning) rather than merged unfiltered. The metadata sheet records the bounds
(`gate_<attr>_lower` / `gate_<attr>_upper`, NaN where not gated), `has_gate` (False = no
gate file, sample written ungated), and `n_<block>_ungated` / `n_<block>_gated` counts
(`n_vqvae_*` count crop rows before / after the status filter and gates; the console line
splits the drop into its two causes).

**Output** (`<superdir>/YYYYMMDD_HHMMSS_compiled/`)

```
experiment_data.xlsx  (Excel workbook — shareable, no HDF5 tooling needed)
  metadata sheet         one row per sample (summary + gate values); the
                         sheet_name column names each sample's worksheet;
                         density_category / category_mean_density give the
                         sample's density category (density_categories.json)
                         and that category's mean density in g/mL — the media
                         density its imaging was analysed at (NaN for Skip,
                         blank for no category)
  <one sheet per sample> three side-by-side blocks, one blank spacer column
                         between them, single header row, columns prefixed so
                         they split back apart in code (df.filter(like='vol_')):
                           VOLUME (vol_)   every FXM cell: volume_au
                           MASS   (mass_)  every SMR cell: mass_pg
                           PAIRED (pair_)  matched cells: mass_pg, volume_au,
                                           buoyant_density
                         buoyant_density is RELATIVE (add the experiment
                         baseline for absolute g/mL)
  pairing sheet          only after run pairing (the wizard's D2O-paired type) with
                         at least one group or run type: group_id, run_type,
                         sample_name, sheet_name, n_in_group,
                         density_category, category_mean_density — one row per
                         sample with a group or a run type. An unpaired row has
                         an empty group_id (NaN in pd.read_excel) and
                         n_in_group 0; samples not listed weren't paired
  README sheet           units, block meaning, and a pandas read recipe

concat_vqvae_cache.pt                every discovered sample's stage-2 crop cache,
concat_vqvae_cache_metadata.parquet  gated and concatenated along axis 0 (see below)
```

> The `buoyant_density` column is **relative**. Add the per-sample offset from
> `calculate_baseline_density.py` to get absolute density in g/mL.

**Annotations are saved.** The annotation table is written to `<superdir>/compile_annotations.json` on every change (cells, Set Cells, columns, auto-detect, Undo, row order) and restored the next time the experiment is discovered — samples no longer present are dropped, new ones start blank. With no saved file, the newest `*_compiled/experiment_data.xlsx` seeds it from its metadata sheet's `meta_` columns (a yes/no-only column becomes a checkbox) and `coulter_column`.

**Annotation columns, auto-detected from sample names**

The annotation GUI's **Auto-detect from names…** button (opened automatically in the
analysis wizard) proposes `meta_` columns parsed from the sample directory names
([`sample_name_parser.py`](sample_name_parser.py)). Names are split into tokens on `_`
only (`-` stays inside a token, as in `4uM-wnk463` or `300mOsmL-RPMI+150mM-sucrose`), and
each token is recognised by its pattern wherever it appears:

| token | example | columns |
|---|---|---|
| `<int>p<frac>h` / `<n>h` | `2p38h`, `72h` | `time_h` = 2.38, 72 |
| `<n><nM\|uM\|mM>-<drug>` | `4uM-wnk463` | `drug` = wnk463, `dose_uM` = 4 (converted to µM) |
| `dmso` | `dmso` | `drug` = dmso, `dose_uM` = 0 |
| `<n>mOsmL[-<osmolyte>]` | `300mOsmL-RPMI+150mM-sucrose` | `osmolarity_mOsmL` = 300, `osmolyte` |
| `+name` / `-name` | `+l-glut` | yes/no column `l-glut` |
| word lists | `prolif`, `starving`, … | `state` = proliferating / starving |
| `rep<n>` | `rep2` | `rep` = 2 |

A second match in one name goes to suffixed columns (`drug_2`, `dose_uM_2`). The dialog
previews every sample's values; each proposed column can be unticked, renamed or switched
between text and yes/no. Unrecognised tokens (e.g. `tm1`, `tru`, `after-act`) are listed
with their sample counts and can become a new column (**Make column…**, each token a
value), a yes/no column (**Make yes/no column…**), or be ignored; with *Remember for future
experiments* ticked those choices are saved to `~/.biophys_helpers/sample_name_rules.json`
(also editable via **Rules…**), so the next experiment detects them automatically. **Apply**
adds the columns to the table — an existing column of the same name only has its empty
cells filled unless *Overwrite* is ticked — as a single step that **Undo** reverses; keep
editing by hand afterwards as usual. The README sheet lists which `meta_` columns came from
the names and by which rule.

Text annotation columns whose every non-empty value is a number (auto-detected or typed)
are written to the metadata sheet as numbers.

**Coulter association (`--coulter`)**

Passing a Coulter CSV adds a `coulter_col` picker to the annotation GUI, letting you record
which Coulter column each sample corresponds to. Only the CSV's **column names** are read;
the value is carried through to the metadata sheet's `coulter_column` field as a label and
nothing is computed from it. Assignment is optional — leave rows blank and Done still works.

> **No volume calibration.** Volume is written once, as `volume_au` in raw FXM arbitrary
> units. Earlier versions followed the association with a per-sample calibration window that
> percentile-matched against the Coulter distribution to fit a `vol_au → fL` factor, wrote a
> second `volume_fL` column beside the raw value, recorded a `calibration_factor` in the
> metadata sheet, and emitted a `calibration_plots/` directory. All of that is gone: there
> is one volume column, unscaled.

**VQ-VAE crop caches**

Every sample that has a stage-2 `*_vqvae_cache.pt` is merged into a single `.pt` +
`.parquet` pair beside the workbook, by importing
[`concat_vqvae_caches.py`](concat_vqvae_caches.py) rather than shelling out to it — so the
pair has the same format and `experiment` / `sample_name` / `cache_row` columns as that
script's output, minus the gated-out rows (see **Gating** above; an ungated sample's rows
are all kept, byte-identical to the standalone merge). `cache_row` is renumbered over the
kept rows, so it still indexes axis 0 of the tensors. The merge streams
blobs a chunk at a time, so it is flat in memory no matter how large the caches are, but
the output can still be many gigabytes; `--no-vqvae` skips it.

Which samples made it in is recorded in the metadata sheet's `has_vqvae` column, and the
README sheet gains a read recipe. Join the parquet back to the workbook on `sample_name`
(and to a sheet's `pair_cell_id` / `vol_cell_id` on `cell_id_source`; the parquet's own
`cell_id` is the globally unique `<sample_name>_<n>` form, see `concat_vqvae_caches.py`
below), then use `cache_row` to index axis 0 of the tensors:

```python
md   = pq.read_table('concat_vqvae_cache_metadata.parquet').to_pandas()
bf   = torch.load('concat_vqvae_cache.pt', mmap=True)['bf_u8']
rows = md[md.sample_name == 'sampleA'].cache_row.values
crops = bf[rows]          # (n, 1, S, S) uint8
```

A cache whose parquet row count disagrees with its tensor `N` is excluded from the merge
(and reported) rather than corrupting the output; the workbook is written regardless, so a
crop-cache problem never costs you the compilation.

**Writing.** Standalone, Done writes the output in the foreground and the window closes
when it's finished (progress goes to the console). Embedded in the
[analysis wizard](#analysis-wizard), Done writes in a background thread with a progress
bar and the current step (sample *n*/*N*, then the crop cache), so the window stays
responsive. A failed write is reported on the page with Done re-enabled. The output is
identical either way.

**Usage**

```
python compile_experiment.py <superdir>
```

| Argument | Description |
|---|---|
| `superdir` | Path to the experiment superdir containing sample subdirs |
| `--coulter CSV` | Coulter Counter CSV; adds a per-sample Coulter-column picker to the annotation GUI (label only, no calibration) |
| `--no-vqvae` | Skip the concatenated crop-cache pair — workbook only |

**Example**

```bash
python compile_experiment.py "E:/data/2026-05-22_tcell_act"

# Workbook only — no crop caches
python compile_experiment.py "E:/data/2026-05-22_tcell_act" --no-vqvae
```

---

### `concat_vqvae_caches.py`  · _batch_

Concatenates the stage-2 VQ-VAE crop caches of many experiments into one `.pt` plus one
`.parquet`, so a model can be trained on every experiment at once while each crop stays
traceable to where it came from.

> For a **single** experiment you usually do not need to run this directly:
> [`compile_experiment.py`](compile_experiment.py) imports this module and writes the same
> pair into its `*_compiled/` output dir. Reach for this script when merging across
> superdirs, or when you want the caches without a full compilation.

A crop cache is a pair: `<base_id>_CELLGROUPED.pt` holding `bf_u8` (and `fl_u8` when
fluorescence export is on) as `uint8 (N, 1, S, S)`, and `<base_id>_CELLGROUPED_metadata.parquet`
holding one row per crop. **The two are joined by position and nothing else** — parquet row
`i` describes tensor row `i`. This script drives both outputs from one ordered list of
sources so they cannot drift, and adds three columns to every row:

| Column | Meaning |
|---|---|
| `experiment` | the superdir the row came from |
| `sample_name` | the sample subdir the row came from |
| `cache_row` | the row's index into the concatenated tensor |

`cache_row` makes the correspondence explicit rather than merely implied, so it survives any
later sort or filter of the parquet: `bf_u8[row.cache_row]` is always that row's crop.

It also makes `cell_id` unique across the merge. Each source numbers its cells 1, 2, 3, … so
the bare ids collide between samples; in the output `cell_id` is the string
`<sample_name>_<cell_id>` (e.g. `normox-pbs_12`), and the original value is kept beside it:

| Column | Meaning |
|---|---|
| `cell_id` | `<sample_name>_<n>`: unique across samples; what VAEImagingAnalysis' cell-ID split and per-cell clustering key on |
| `cell_id_source` | the source's own per-sample id `n`: the key into the CELLGROUPED hdf5's per-cell tables, and what a compiled workbook's `pair_cell_id` / `vol_cell_id` hold |

The ids are only unique while sample names are, so merging two experiments that share a
sample name prints a warning.

Caches are found under the same layout the other aggregators walk —
`<superdir>/<sample>/<YYYYMMDD.HHMMSS>_imaging_fxm_results/` (or, for runs from before
SMRFXMAnalysis dropped its stage1/stage2 split, `.../stage2_analysis/`) — with the
newest run directory winning when a sample has been reprocessed. Samples missing any part
of that chain are skipped with a warning rather than failing the run.

Sources whose parquet row count disagrees with their tensor `N` are **excluded**, because
that means the pairing is already broken upstream and merging would spread mislabeled rows.
Parquets with differing columns are merged on the union of their columns, null-filling what
a source lacks, and the report names every column that was filled. Crop sizes that differ
between sources are a hard error, not a silent ragged write.

**No PyTorch is required, and no file is read whole.** `torch.save` writes an uncompressed
zip whose storage blobs are 64-byte aligned, so for a contiguous tensor the blob is exactly
the C-order buffer and concatenating along axis 0 is byte concatenation. Blobs are streamed
from input to output a chunk at a time: merging 234 MB of caches peaks at ~130 MB of RAM
rather than scaling with the output. Tensors that are *not* byte-concatenable — non-contiguous
(e.g. permuted) or offset into a larger storage (e.g. sliced) — are detected and skipped
rather than silently corrupted.

**Usage**

```
python concat_vqvae_caches.py <superdir> [<superdir> ...] [--from-file FILE]
                              [--output DIR] [--keys KEYS] [--require-fl] [--dry-run]
```

| Argument | Description |
|---|---|
| `superdir` | One or more experiment superdirs to scan. Mutually exclusive with `--from-file` |
| `--from-file FILE` | Read superdirs from a file, one path per line (`#` comments and blanks skipped) |
| `--output DIR` | Parent directory for the output folder (default: the first superdir) |
| `--keys KEYS` | Comma-separated tensor keys to merge (default: those present in every source) |
| `--require-fl` | Fail if any source lacks `fl_u8`, instead of dropping it |
| `--dry-run` | Discover and validate, print the plan, write nothing |

**Examples**

```bash
# Check what would be merged, and why anything is being skipped
python concat_vqvae_caches.py --dry-run "E:/data/2026-05-22_tcell_act" "E:/data/2026-06-03_drug"

# Merge two experiments into E:/training/<timestamp>_vqvae_concat/
python concat_vqvae_caches.py --output "E:/training" \
    "E:/data/2026-05-22_tcell_act" "E:/data/2026-06-03_drug"

# Merge everything listed in a file, requiring fluorescence crops
python concat_vqvae_caches.py --from-file experiments.txt --require-fl
```

> Output goes to `<parent>/<timestamp>_vqvae_concat/{concat_vqvae_cache.pt,
> concat_vqvae_cache_metadata.parquet}`. Before exiting, the script reopens both and asserts
> that every tensor's `N`, the parquet row count and `max(cache_row) + 1` all agree, so a
> misalignment fails loudly instead of reaching training. Inspect the result with
> `browse_pt.py` and `browse_parquet.py`.

---

### `browse_experiment.py`  · _GUI_

Interactive viewer for a `*_compiled/` directory produced by `compile_experiment.py`.
Displays three per-sample boxplots (volume, buoyant mass, density) with clickable scatter
overlays; clicking any data point loads that transit's BF image frames into a scrollable
panel. Up to 3 transit panels stack at the bottom (FIFO eviction of the oldest).

> Requires **Pillow** (`PIL`) for image display — see Installation notes.

> **Out of sync with the current compiler.** This viewer reads `experiment_data.h5` and
> `images.h5`; `compile_experiment.py` now writes `experiment_data.xlsx` and a crop-cache
> `.pt`/`.parquet` pair instead, so it only opens older `*_compiled/` directories. Use
> [`browse_pt.py`](browse_pt.py) for crops from a current compilation.

**Usage**

```
python browse_experiment.py <compiled_dir>
```

| Argument | Description |
|---|---|
| `compiled_dir` | Path to a `*_compiled/` directory containing `experiment_data.h5` and (optionally) `images.h5` — i.e. one written before those outputs were dropped |

**Example**

```bash
python browse_experiment.py "E:/data/2026-05-22_tcell_act/20260611_235527_compiled"
```

---

## Sickle-cell annotation

### `annotate_sickle_cells.py`  · _GUI_

Manual per-transit classification of a compiled experiment's crop cache. Shows one
transit (every crop frame of one cell) at a time; classify it **sickled / unsickled /
indeterminate** with the buttons or the **S / U / I** keys, and it advances to the next.
**Back** revises the previous transit; **End** marks every unreviewed transit
indeterminate and writes the results. Transits are reviewed in one shuffled order across
all samples (persisted to `sickle_review_order.json`), so stopping early still leaves a
representative subset of every sample.

Every decision is appended to `<compiled_dir>/sickle_annotations.jsonl`, so closing the
window at any point is safe and relaunching resumes where you left off. **End** merges the
annotations into the compiled outputs:

```
concat_vqvae_cache_metadata.parquet   new column sickle_class, one value per crop row
experiment_data.xlsx                  sickle_annotations sheet, one row per transit:
                                      experiment, sample_name, cell_id, cell_id_source,
                                      n_frames, sickle_class
```

Join the sheet to a sample sheet's `pair_cell_id` on `(sample_name, cell_id_source)`
(`cell_id` is the cache's sample-namespaced id; caches compiled before that have no
`cell_id_source`, and their `cell_id` is already the per-sample integer). Reads the `.pt`
without torch, via `browse_pt.py`'s reader. Needs a compilation made with the crop cache
(not `--no-vqvae`).

```
python annotate_sickle_cells.py <compiled_dir | experiment_data.xlsx>
```

### `make_sickle_montage.py`  · _batch_

Montage figure of BF crops from randomly chosen sickled and unsickled transits, from a
compiled directory already annotated by `annotate_sickle_cells.py` (unreviewed and
indeterminate transits are excluded). Modes: **grid** (default; one middle frame per
transit, a SICKLED section above an UNSICKLED one), **filmstrip** (every frame of a few
transits per class) and **mixed** (one blind, shuffled n×n grid of both classes, numbered
only). A sibling `<stem>_manifest.csv` records which sample / cell / frame is at each
position; for mixed mode it is the only record of each cell's class.

```
python make_sickle_montage.py <compiled_dir> <out_path.png>
    [--mode {grid,filmstrip,mixed}] [--n-per-class N] [--grid-size N] [--seed SEED]
```

| Argument | Description |
|---|---|
| `--n-per-class N` | Transits per class (default 48 for grid, 4 for filmstrip; fewer if a class has fewer) |
| `--grid-size N` | Mixed mode: an N×N grid split evenly between the classes (default 6) |
| `--seed SEED` | Random seed for a reproducible selection |

---

## Inspection

### `browse_h5.py`  · _GUI_

Generic structure browser for any `.h5` / `.hdf5` file. Displays the hierarchy as a
lazily-expanded tree with the kind, shape, dtype and attributes of every node — for
answering "what is actually inside this file?" when you no longer remember the layout.

Unlike `browse_images.py` and `browse_experiment.py`, which each expect one specific
schema, this tool assumes nothing about the contents.

Objects written by pandas (`pd.HDFStore` / `DataFrame.to_hdf`) are shown **logically**:
a stored DataFrame is one leaf with its real row/column counts and column dtypes, rather
than the PyTables internals (`axis0`, `block0_values`, `table`) that back it. Tick **Show
raw HDF5 nodes** to see the underlying hierarchy verbatim. `Copy path` puts the selected
node's key on the clipboard, ready to paste into `store[...]`.

Selecting any node with rows — a pandas DataFrame/Series, or a raw compound dataset such as
a CELLGROUPED file's `meta/frames` — fills the **Data** pane below the tree with a paged,
column-labelled table, the same way `browse_pt.py` shows a metadata parquet: **Prev** /
**Next** and a **Go to row** box page through the whole dataset (200 rows at a time)
without ever loading it all into memory, so a hundred-thousand-row table opens as fast as
a ten-row one.

**Usage**

```
python browse_h5.py [<h5_path>] [--raw] [--dump]
```

| Argument | Description |
|---|---|
| `h5_path` | Path to a `.h5` / `.hdf5` file. If omitted, a file picker opens. |
| `--raw` | Start in raw-HDF5 mode (show pandas internals rather than grouping them) |
| `--dump` | Print the structure to stdout and exit; no window is opened. Requires `h5_path` |

**Examples**

```bash
# Browse interactively
python browse_h5.py "E:/data/2026-05-22_tcell_act/20260611_235527_paired/data.h5"

# Print the structure to the terminal (no display needed)
python browse_h5.py --dump "E:/data/20260814.082513_imaging_fxm_results/sample_01_CELLGROUPED.hdf5"
```

> A CELLGROUPED HDF5 is also one click away from its sibling crop cache: `browse_pt.py`'s
> **Open HDF5** button launches this tool on it directly (see below).

> Opens files read-only with HDF5 file locking disabled, so a file that is open
> elsewhere or living on a network / cloud-synced volume can still be inspected.

---

### `browse_parquet.py`  · _GUI_

Tabular browser for any `.parquet` / `.pq` file. The top pane reports the file-level
metadata — row and column counts, row groups and their sizes, compression codec,
stored vs uncompressed bytes, and any key-value metadata — alongside the full column
schema, giving each column's arrow type, the parquet physical type it was stored as, and
whether it is nullable. The bottom pane is the data itself.

Rows are shown a page at a time (100 by default, `--rows` to change it) with **Prev** /
**Next** and a **Go to row** box for jumping straight to an absolute row number. Each row
is labelled with its absolute index, so a paged view still tells you where you are. Only
the row groups spanning the current page are read, and they are streamed in small batches
rather than loaded whole — so a 2,000,000-row file pages in tens of milliseconds and
memory stays flat regardless of file size or how the writer chose its row groups.

`Copy column` puts the selected column's name on the clipboard; `Copy row` copies the
selected row as tab-separated text, ready to paste into a spreadsheet.

**Usage**

```
python browse_parquet.py [<parquet_path>] [--rows N] [--dump]
```

| Argument | Description |
|---|---|
| `parquet_path` | Path to a `.parquet` / `.pq` file. If omitted, a file picker opens. |
| `--rows N` | Rows shown per page in the data view (default 100, or 10 with `--dump`) |
| `--dump` | Print the metadata, schema and first rows to stdout and exit; no window is opened. Requires `parquet_path` |

**Examples**

```bash
# Browse interactively
python browse_parquet.py "E:/data/20260814.082513_imaging_fxm_results/SAMPLE_A_CELLGROUPED_metadata.parquet"

# Print the schema and first 20 rows to the terminal (no display needed)
python browse_parquet.py --dump --rows 20 "E:/data/20260814.082513_imaging_fxm_results/SAMPLE_A_CELLGROUPED_metadata.parquet"
```

> Reads through `pyarrow` rather than `pandas.read_parquet`, so the schema and row counts
> come from the file footer without loading any data.

---

### `browse_pt.py`  · _GUI_

Structure browser for PyTorch `.pt` / `.pth` files, written for the VQ-VAE crop caches
that stage 2 of the ImageFXMAnalysis pipeline emits. Reports the dimensions, dtype, device,
strides and contiguity of every tensor in the file, and reads 4-D and 3-D shapes as image
stacks — spelling out frames / channels / height / width rather than leaving you to
interpret a bare tuple. An **Images** tab renders the crops themselves, one row per transit.

A crop cache holds **only image tensors**: `bf_u8` always, and `fl_u8` when fluorescence
export is enabled, both `uint8` of shape `(N, 1, S, S)`. All per-crop metadata deliberately
lives in a sibling `<stem>_metadata.parquet` with one row per crop, aligned with axis 0 of
the tensors. This tool therefore finds that sibling and reports its row count, its
constant-down-file columns (`crop_size`, `center_pixel`, `source_file`, …), and **whether
its row count still matches N** — the two files are joined by position alone, so a
mismatch is flagged loudly because it means the export is broken. `Open metadata parquet`
launches `browse_parquet.py` on it.

The sibling CELLGROUPED HDF5 that SMRFXMAnalysis writes alongside the crop cache — same
stem, `.hdf5` instead of `.pt` — is one click away too: `Open HDF5` launches `browse_h5.py`
on it, where `meta/frames` and the rest of the per-frame record show up in the same paged,
tabular Data view as a metadata parquet. Disabled when no such file sits beside the `.pt`.

**No `torch` install is required.** A `.pt` is a zip archive holding one pickle plus raw
storage blobs, and every shape and dtype lives in the pickle — so unpickling with stubbed
classes recovers the full structure without loading a single byte of tensor data. This
also means nothing in the file is ever resolved to real code, so opening an untrusted
checkpoint cannot execute anything.

#### Images tab

An **Images** tab beside the details pane shows the crops themselves, one row per transit,
in the style of the now-removed `browse_images.py`: each row is a horizontally scrollable
strip of that transit's frames, five transits per page, with each crop captioned by its
tensor row and `classification`. `View images` jumps straight there on the selected tensor.

Where `browse_images.py` used to read a transit's frames from its own HDF5 group, a crop cache is
a **flat** `(N, 1, S, S)` stack with no such structure — the grouping comes from the sibling
parquet's `cell_group` column (or `transit_index`), and a transit's rows are **not
contiguous**: transits overlap in time and the exporter writes in frame order, so two cells
sharing frames interleave their rows. Rows are therefore gathered by key and sorted by
`frame_idx`, never sliced from a range. A cache merged by
[`concat_vqvae_caches.py`](concat_vqvae_caches.py) is additionally grouped within
`experiment` / `sample_name`, since transit labels repeat across samples.

Pixels come out of the storage blob by **seeking to the rows a page needs** — `torch.save`
stores each tensor's buffer as one uncompressed zip entry, so row *i* sits at a known
offset. A page costs one seek per crop shown rather than a load of the whole tensor, which
is what keeps paging a multi-gigabyte cache instant and flat in memory, still without
`torch`. Non-`uint8` tensors are min-max normalised per crop; a multi-channel stack gets a
channel selector.

When there is no usable transit grouping — no sibling, `--no-sibling`, a sibling whose row
count disagrees with `N`, or one with no transit column — the tab **falls back to
paginating raw tensor rows** and says which of those it was, so the crops stay viewable
without transit labels. Tensors that are not image stacks (a model checkpoint's rank-2
weights, say) are reported per tensor with the reason each cannot be displayed.

**Usage**

```
python browse_pt.py [<pt_path>] [--no-sibling] [--dump]
```

| Argument | Description |
|---|---|
| `pt_path` | Path to a `.pt` / `.pth` file. If omitted, a file picker opens. |
| `--no-sibling` | Skip the sibling metadata-parquet lookup. Also disables transit grouping in the Images tab, which comes from it |
| `--dump` | Print the structure to stdout and exit; no window is opened. Requires `pt_path` |

**Examples**

```bash
# Browse a crop cache interactively (finds the sibling metadata parquet)
python browse_pt.py "E:/data/20260814.082513_imaging_fxm_results/SAMPLE_A_CELLGROUPED.pt"

# Check a cache from the terminal — dimensions, and whether the sibling row count matches
python browse_pt.py --dump "E:/data/20260814.082513_imaging_fxm_results/SAMPLE_A_CELLGROUPED.pt"

# Any .pt works, not just crop caches
python browse_pt.py --dump models/20241217_NewModelOldCrop.pt
```

> A missing `fl_u8` is part of the format, not a problem: fluorescence export is off by
> default. Only zip-format files (torch ≥ 1.6, the default since 2020) are supported.

---

## Housekeeping

### `prune_timestamped_subdirs.py`  · _batch_

For each sample subdir inside an experiment superdir, finds all directories whose names
begin with a timestamp prefix (`YYYYMMDD.HHMMSS` or `YYYYMMDD_HHMMSS`), groups them by
suffix (everything after the timestamp), and deletes all but the **most recent** in each
group. Useful for clearing out repeated analysis runs.

**Usage**

```
python prune_timestamped_subdirs.py <superdir> [--dry-run]
```

| Argument | Description |
|---|---|
| `superdir` | Path to the experiment superdir containing sample subdirs |
| `--dry-run` | Print what would be kept/deleted without deleting anything |

**Examples**

```bash
# Preview what would be deleted (recommended first)
python prune_timestamped_subdirs.py "E:/data/2026-05-22_tcell_act" --dry-run

# Actually delete older runs
python prune_timestamped_subdirs.py "E:/data/2026-05-22_tcell_act"
```

---

## Deprecated

### `deprecated/pair_smr_volumes.py`, `deprecated/batch_pair_smr_volumes.py`  · _batch_

Standalone SMR mass ↔ FXM volume pairing by cross-correlating the two instruments'
mass-vs-time and volume-vs-time signals, reading a legacy `*_ProcessedVolumes.csv` and
writing `*_pairing_results/*_PairedSMRVolumes.csv` (the batch driver discovers experiment
folders under a root, with date filters). **Superseded:** SMRFXMAnalysis now pairs each
cell itself and stores the result in the `*_CELLGROUPED.hdf5`'s `analysis/density/cells`
table, which `compile_experiment.py` reads; neither script's output is read by anything
in this repo any more. Kept for re-pairing old data only. They import
`pipeline.stage2.pairing_utils`, so run them as modules from the repo root:

```bash
python -m deprecated.pair_smr_volumes <analysis_dir> [--timebase S] [--peak-tolerance N] [--gaussian-width N]
python -m deprecated.batch_pair_smr_volumes <root_dir> [--from/--to YYYY-MM-DD] [--last N] [--dry-run]
```

(`batch_pair_smr_volumes.py`'s own help text still calls it `bulk_pair_smr_volumes.py`.)
See each script's module docstring for the full options.

---

## Supporting modules

These are imported by the scripts above and are not run directly.

| Module | Role |
|---|---|
| [`CoulterFile.py`](CoulterFile.py) | `CoulterFile` class that parses a single Coulter counter `.#m4` file — selection statistics, histogram bin edges/counts, single-cell diameters/volumes, and start time. Used by `extract_coulter_data.py`. |
| [`gating/common.py`](gating/common.py) | Shared GUI components and output utilities for the gating tools: `CutoffWindow` (click-to-set histogram with X-axis view control), `MainWindow` (scrollable sample list), `ask_data_type_dialog`, `save_group_histograms`, `write_stats_csv`, `write_log`. Used by `gate_bm_coulter.py` and `gate_experiments_inplace.py`. |
| [`gating/gates.py`](gating/gates.py) | The per-sample gate file format (`<sample>/<timestamp>_gating/<sample>_gate.yaml`) and the GUI-free gate math shared by its writer (`gate_experiments_inplace.py`) and readers (`compile_experiment.py`, `pair_bm_runs.py`). |
| [`density_categories.py`](density_categories.py) | Density categories for `calculate_baseline_density.py` and the analysis wizard: the category model (saved as `<superdir>/density_categories.json`), the category sidebar and review page, the clipboard payload SMRFXMAnalysis' batch window takes via *Paste category*, the on-disk analysis-status check (h5py), and the launcher for that batch window. |
| [`experiment_status.py`](experiment_status.py) | Where an experiment is in the pipeline, read from disk (mass, baseline & categories, imaging per category, gating, compile incl. staleness, new analysis dir) — the analysis wizard's Overview and step sidebar. |
| [`run_pairing.py`](run_pairing.py) | The compile step's optional run-pairing table (the wizard's D2O-paired analysis type): run-type detection, auto-pairing from annotations, the checks that gate Compile, `<superdir>/run_pairing.json`, and the workbook's `pairing` sheet. |
| [`sample_qc.py`](sample_qc.py) | The wizard's per-sample QC table and flags, and `RecordsCache`, which keeps `compile_experiment()`'s loaded samples while nothing on disk changes. |
| [`sample_name_parser.py`](sample_name_parser.py) | GUI-free parser that proposes per-sample metadata from sample directory names (time, drug/dose, osmolarity, flags, word lists, replicate), with the user rules file `~/.biophys_helpers/sample_name_rules.json`; `check_names()` is the wizard's up-front name check (unrecognised tokens, likely typos). |
| [`auto_metadata_dialog.py`](auto_metadata_dialog.py) | `compile_experiment.py`'s *Auto-detect from names* review dialog (and its rules editor), built on `sample_name_parser.py`; also opened review-only from the wizard's Overview. |
| [`analysis_log.py`](analysis_log.py) | Appends the wizard's checkpoints to `<experiment>/analysis_log.md`. |
| [`user_state.py`](user_state.py) | The per-user settings file `~/.biophys_helpers/wizard_state.json` (recent experiments, window layout, last calibration, …). |
| [`desktop_notify.py`](desktop_notify.py) | Stdlib-only notification sound, taskbar flash and on-screen check for the Tk GUIs (Windows; no-ops elsewhere). |
| [`tk_gc.py`](tk_gc.py) | Keeps garbage collection on Tk's thread while a worker thread runs (compile write, sample QC load, analysis-dir copy), so leftover Tk objects aren't finalized off-thread ("main thread is not in main loop" console errors). |
| [`pipeline/stage2/pairing_utils.py`](pipeline/stage2/pairing_utils.py) | Cross-correlation pairing primitives (SciPy-based signal building, lag estimation, peak matching) used only by the [deprecated](#deprecated) pairing scripts. |
| [`fsutil.py`](fsutil.py) | Stdlib-only filesystem helpers shared across scripts. `is_appledouble()` detects macOS AppleDouble sidecars (`._*`) so scans of exFAT/FAT external drives skip them. |
