"""
add_vit_cache.py

Adds the vision transformer cache (vit_cache.py: the smr_vision-ready bundle)
to an experiment that was already compiled, without going through the
analysis wizard again. The bundle is written into the experiment's newest
*_compiled dir, beside the workbook it matches; the workbook is not touched.

It reuses what that compile used:
    cells        compile_experiment() over the sample dirs, so the same
                 gate files and the newest CELLGROUPED hdf5s
    annotations  the compile's own workbook (experiment_data.xlsx metadata
                 sheet, meta_ columns and row order), or, if that can't be
                 read, <experiment>/compile_annotations.json
    categories   <experiment>/density_categories.json (samples.tsv's
                 density_category column)

So the bundle holds the cells the workbook holds, it refuses when the compile
is stale (gate files, imaging results, annotations or categories changed
after it; experiment_status's check) unless --force. It also refuses when the
compile already has its <experiment>_vit_cache/, unless --force (which
replaces it).

Stain samples (the FL channel held a cell stain instead of dextran) need an
fl_stain annotation; an older compile has none, so name them with --stain
SAMPLE=STAIN (repeatable). Their FL strips are cut from the raw
*_VolumeImages_NNN.bin files, which must still be in the sample dirs.

Usage:
    python add_vit_cache.py <experiment> [<experiment> ...]
    python add_vit_cache.py "D:\\raw_data\\2026-11-*" --dry-run
    python add_vit_cache.py <experiment> --stain 2p00h_calcein_rep1=calcein
    python add_vit_cache.py <experiment> --force

    --dry-run   plan only: per sample, the frames kept (or why it is left
                out), the stain samples and the size; nothing is written
    --stain     SAMPLE=STAIN, marks a stain sample (repeatable)
    --force     write even if the compile is stale, replacing any existing cache

The analysis wizard's Summary page offers the same as a button (add()).
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path

import analysis_log
import compile_experiment as ce
import density_categories
import experiment_status as es
import vit_cache

FRAME_BYTES = 88 * 88 + 176 * 88                 # images/bf + images/fl per frame
STRIP_BYTES = 88 * (vit_cache.STRIP_RIGHT - vit_cache.STRIP_LEFT + 1)


class CannotAdd(Exception):
    """Why an experiment's cache is not written (refused, not a crash)."""


def _annotations(superdir: Path, compiled: Path) -> tuple[dict, str]:
    """(annotation state, where it came from): the compile's workbook, else
    compile_annotations.json, else none."""
    xlsx = compiled / 'experiment_data.xlsx'
    if xlsx.is_file():
        state = ce._annotations_from_workbook(xlsx)
        if state is not None:
            return state, f'{compiled.name}/{xlsx.name}'
    path = superdir / ce.ANNOTATIONS_FILENAME
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding='utf-8')), path.name
        except (OSError, ValueError):
            pass
    return {'custom_cols': [], 'checkbox_cols': [], 'values': {}, 'order': []}, 'none'


def parse_stains(items) -> dict:
    """['SAMPLE=STAIN', ...] -> {sample: stain}."""
    out = {}
    for item in items or []:
        name, sep, stain = item.partition('=')
        if not sep or not name.strip() or not stain.strip():
            raise CannotAdd(f'--stain takes SAMPLE=STAIN, got {item!r}')
        out[name.strip()] = stain.strip()
    return out


def add(superdir, *, stains: dict | None = None, force: bool = False,
        dry_run: bool = False, log=print, progress=None) -> Path | None:
    """Write <newest *_compiled>/<experiment>_vit_cache/ for `superdir` (see the module
    docstring). Returns the bundle dir, or None for a dry run. Raises
    CannotAdd when refused."""
    superdir = Path(superdir)
    compiled = es.latest_compiled(superdir)
    if compiled is None:
        raise CannotAdd('not compiled yet: compile it in the analysis wizard first')
    target = compiled / vit_cache.bundle_dirname(superdir.name)
    if target.exists() and not force and not dry_run:
        raise CannotAdd(f'{compiled.name} already has {target.name}/ (--force replaces it)')
    status = es.scan(superdir).get('compile')
    stale = status is not None and status.state == es.STALE
    if stale and not force:
        raise CannotAdd(f'the compile is stale ({status.detail}); the cache would not match '
                        f'its workbook. Recompile, or --force to write it anyway')

    state, source = _annotations(superdir, compiled)
    custom_cols = [c for c in state.get('custom_cols', []) if isinstance(c, str)]
    checkbox_cols = set(state.get('checkbox_cols', []))
    values = {s: dict(v) for s, v in (state.get('values') or {}).items()}

    records = ce.compile_experiment(superdir)
    if not records:
        raise CannotAdd('no sample data found')
    names = [r['name'] for r in records]
    order = {n: i for i, n in enumerate(state.get('order') or [])}
    records.sort(key=lambda r: order.get(r['name'], len(order)))

    stains = dict(stains or {})
    unknown = sorted(set(stains) - set(names))
    if unknown:
        raise CannotAdd(f'--stain names samples not in the experiment: {unknown}')
    if stains:
        if vit_cache.FL_STAIN_COL not in custom_cols:
            custom_cols.append(vit_cache.FL_STAIN_COL)
        for name, stain in stains.items():
            values.setdefault(name, {})[vit_cache.FL_STAIN_COL] = stain

    log(f'{superdir.name}: {compiled.name}, annotations from {source}'
        + ('  [STALE compile, --force]' if stale else ''))
    plan = vit_cache.plan(superdir.name, records, values, custom_cols, checkbox_cols,
                          density_categories.sample_categories(superdir), log=log)
    if plan is None:
        raise CannotAdd('no sample can go in the cache (none has paired cells, or a '
                        'stain sample with matched mass)')

    for s in plan.samples:
        n0, n1 = plan.counts[s.name]
        log(f'  {s.name:<40} {n1:>8,} of {n0:>8,} frames'
            + (f'  stain: {s.stain}' if s.is_stain else ''))
    for name, why in plan.skipped:
        log(f'  {name:<40} left out: {why}')
    for note in plan.notes:
        log(f'  [note] {note}')
    size = plan.n_frames * FRAME_BYTES + sum(len(s.rows) for s in plan.stain_samples) \
        * STRIP_BYTES
    log(f'  {len(plan.samples)} sample(s), {plan.n_frames:,} frames, about '
        f'{size / 1e9:.1f} GB (strips less, compressed)')
    if dry_run:
        return None

    bundle = vit_cache.write(plan, compiled, records, log=log, progress=progress)
    log(f'  wrote {bundle}: {vit_cache.summary_text(bundle)}')
    analysis_log.append(
        superdir, 'Vision transformer cache added',
        f'{compiled.name}/{bundle.name} ({len(plan.samples)} samples, '
        f'{plan.n_frames:,} frames)',
        [f'annotations from {source}']
        + ([f'stain samples: {", ".join(f"{k} ({v})" for k, v in stains.items())}']
           if stains else [])
        + (['written over a stale compile (--force)'] if stale else [])
        + [f'left out: {n} ({why})' for n, why in plan.skipped])
    return bundle


def _expand(patterns) -> list[Path]:
    out = []
    for p in patterns:
        hits = sorted(glob.glob(p)) if any(ch in p for ch in '*?[') else [p]
        out += [Path(h) for h in hits if Path(h).is_dir()]
        if not hits:
            print(f'[warn] no directory matches {p}')
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description='Add the vision transformer cache (smr_vision bundle) to already '
                    'compiled experiments.')
    ap.add_argument('experiments', nargs='+', help='experiment dirs (globs allowed)')
    ap.add_argument('--stain', action='append', metavar='SAMPLE=STAIN',
                    help='mark a stain sample (repeatable)')
    ap.add_argument('--force', action='store_true',
                    help='write even if the compile is stale; replace an existing cache')
    ap.add_argument('--dry-run', action='store_true', help='plan only; write nothing')
    args = ap.parse_args(argv)

    dirs = _expand(args.experiments)
    if not dirs:
        print('no experiment directories')
        return 1
    try:
        stains = parse_stains(args.stain)
    except CannotAdd as exc:
        print(exc)
        return 1
    if stains and len(dirs) > 1:
        print('--stain applies to one experiment at a time')
        return 1

    failed = []
    for d in dirs:
        print(f'\n=== {d}')
        try:
            add(d, stains=stains, force=args.force, dry_run=args.dry_run)
        except CannotAdd as exc:
            print(f'  not written: {exc}')
            failed.append(d.name)
        except Exception as exc:     # one experiment's failure doesn't stop the rest
            import traceback
            traceback.print_exc()
            print(f'  FAILED: {type(exc).__name__}: {exc}')
            failed.append(d.name)
    print(f'\n{len(dirs) - len(failed)} of {len(dirs)} experiment(s) '
          + ('planned' if args.dry_run else 'written')
          + (f'; not: {", ".join(failed)}' if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
