"""Runs the stages for one list: match -> crop -> render -> report."""

import logging
import shutil
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn

from .config import ListConfig
from .crop import cached_crop, list_headshots, low_res
from .data import Person, load_people
from .match import load_overrides, match_people
from .render import find_slug_collisions, output_filename, render_card
from .report import Row, print_summary, write_csv, write_html

log = logging.getLogger(__name__)


def frame_pixels(cfg: ListConfig, scale: int | None = None) -> tuple[int, int]:
    s, f = (cfg.canvas.scale if scale is None else scale), cfg.photo_frame
    return round((f.x + f.w) * s) - round(f.x * s), round((f.y + f.h) * s) - round(f.y * s)


def select(rows: list[Row], only: list[str], sample: int | None) -> list[Row]:
    if only:
        wanted = {o.strip().lower() for o in only}
        picked = [r for r in rows if r.person.key.lower() in wanted or r.person.last_name.lower() in wanted]
        missing = wanted - {r.person.key.lower() for r in picked} - {r.person.last_name.lower() for r in picked}
        for m in missing:
            log.warning("--only %r matches nobody in people.csv", m)
        rows = picked
    if sample:
        rows = [r for r in rows if r.match.file][:sample]
    return rows


def run(
    cfg: ListConfig,
    console: Console,
    render: bool = True,
    only: list[str] | None = None,
    sample: int | None = None,
    rename: bool = False,
    force: bool = False,
) -> tuple[list[Row], list[Path]]:
    d = cfg.list_dir
    people = load_people(d / "people.csv")
    files = list_headshots(d / "headshots")
    overrides = load_overrides(d / "overrides.csv")
    console.print(f"{len(people)} people, {len(files)} headshot files"
                  f"{f', {len(overrides)} overrides' if overrides else ''}")

    result = match_people(people, files, d / "headshots", overrides)
    rows = [Row(m) for m in result.matches]

    # Filenames, and the importer's substring trap (smith-john inside goldsmith-john)
    for r in rows:
        r.output_file = output_filename(r.person, cfg.image_label)
    for a, _ in find_slug_collisions([r.output_file for r in rows]):
        for r in rows:
            if r.output_file == a and "slug_collision" not in r.flags:
                r.flags.append("slug_collision")

    if rename:
        clean = d / "headshots_clean"
        clean.mkdir(exist_ok=True)
        n = 0
        for r in rows:
            if r.match.file and r.match.status == "matched":
                shutil.copy2(r.match.file, clean / f"{r.person.key}{r.match.file.suffix.lower()}")
                n += 1
        console.print(f"Copied {n} matched headshots to {clean}")

    if render:
        _render_rows(cfg, console, select(rows, only or [], sample), force)
        if not only and not sample:
            _remove_stale(cfg, {r.output_file for r in rows}, console)

    write_csv(rows, result.orphans, d / "report.csv")
    write_html(rows, result.orphans, cfg.list_name, cfg.output.dir, d / "report.html")
    print_summary(console, rows, result.orphans)
    console.print(f"Report: {d / 'report.html'}")
    return rows, result.orphans


def _render_rows(cfg: ListConfig, console: Console, rows: list[Row], force: bool) -> None:
    cfg.output.dir.mkdir(parents=True, exist_ok=True)
    cache = cfg.list_dir / ".cache" / "crops"
    size = frame_pixels(cfg)
    export = frame_pixels(cfg, cfg.output.scale)
    todo = [r for r in rows if r.match.file]
    skipped = [r for r in rows if not r.match.file]
    for r in skipped:
        log.debug("Skipping %s: no headshot", r.person.key)

    progress = Progress(TextColumn("{task.description}"), BarColumn(), MofNCompleteColumn(), TimeElapsedColumn(),
                        console=console)
    with progress:
        task = progress.add_task("Rendering", total=len(todo))
        for r in todo:
            progress.update(task, description=f"Rendering {r.person.key[:28]:<28}")
            out = cfg.output.dir / r.output_file
            candidates = [r.match.file] + [f for f, _ in r.match.alternatives]
            for n, headshot in enumerate(candidates):
                try:
                    crop = cached_crop(headshot, size, cfg.crop, cache)
                except Exception as e:
                    log.warning("%s: can't read %s (%s)", r.person.key, headshot.name, e)
                    continue
                # Low-res pick with spare photos: use the sharpest one instead
                if low_res(crop, export) and candidates[n + 1:]:
                    best = max(_readable_crops(candidates[n:], size, cfg, cache), key=lambda hc: hc[1].source_size[0] * hc[1].source_size[1])
                    if best[0] != headshot:
                        headshot, crop, n = best[0], best[1], candidates.index(best[0])
                rendered = render_card(cfg, r.person, crop.image)
                rendered.image.save(out)
                r.flags += crop.flags + rendered.flags
                if low_res(crop, export):
                    r.flags.append("low_res")
                r.rendered = True
                if n:
                    r.flags.append("used_alternative")
                    r.match.file, r.match.alternatives = headshot, [a for a in r.match.alternatives if a[0] != headshot]
                    if r.match.runner_up == headshot:
                        r.match.runner_up, r.match.runner_up_score = None, 0.0
                break
            else:
                r.flags.append("render_error")
            progress.advance(task)
    if skipped:
        console.print(f"[yellow]{len(skipped)} people skipped (no headshot)[/yellow]")


def _remove_stale(cfg: ListConfig, current: set[str], console: Console) -> None:
    """After a full render, drop cards whose person is no longer in people.csv
    (renamed rows, deletions), so output/ is exactly what gets uploaded."""
    stale = [f for f in cfg.output.dir.glob("*.png")
             if f.name not in current and not f.name.startswith("preview")]
    for f in stale:
        f.unlink()
    if stale:
        console.print(f"Removed {len(stale)} stale card(s) from output/: " + ", ".join(f.name[:40] for f in stale[:5])
                      + (" ..." if len(stale) > 5 else ""))


def _readable_crops(files, size, cfg, cache):
    out = []
    for f in files:
        try:
            out.append((f, cached_crop(f, size, cfg.crop, cache)))
        except Exception:
            continue
    return out


def render_one(cfg: ListConfig, person: Person, headshot: Path):
    """One card, crop cache included. Used by `preview`."""
    crop = cached_crop(headshot, frame_pixels(cfg), cfg.crop, cfg.list_dir / ".cache" / "crops")
    result = render_card(cfg, person, crop.image)
    extra = ["low_res"] if low_res(crop, frame_pixels(cfg, cfg.output.scale)) else []
    result.flags = sorted(set(result.flags + crop.flags + extra))
    return result, crop
