"""roicards command line."""

import logging
import shutil
from pathlib import Path

import typer
from PIL import Image
from rich.console import Console
from rich.logging import RichHandler

from . import pipeline
from .config import load_config
from .crop import list_headshots
from .data import Person
from .render import compare_sheet, draw_debug, output_filename

app = typer.Typer(no_args_is_help=True, add_completion=False, help="ROI-NJ influencer card generator.")
console = Console()

SAMPLE_PERSON = Person(first_name="Angela", last_name="Kim", title="Executive Vice President",
                       company="Kim Realty Partners")


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_time=False, show_path=False)],
    )
    for noisy in ("PIL", "absl", "mediapipe"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _load(list_dir: Path):
    try:
        return load_config(list_dir)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2)


def _exit_code(rows) -> int:
    return 1 if any(r.status != "matched" for r in rows) else 0


@app.command()
def match(
    list_dir: Path = typer.Argument(..., help="List folder, e.g. lists/real-estate-2026"),
    rename: bool = typer.Option(False, "--rename", help="Copy matched files to headshots_clean/ as 'Last, First.ext'"),
) -> None:
    """Stage 1 only: match headshots to people and write the report. No renders."""
    cfg = _load(list_dir)
    try:
        rows, _ = pipeline.run(cfg, console, render=False, rename=rename)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2)
    raise typer.Exit(_exit_code(rows))


@app.command()
def render(
    list_dir: Path = typer.Argument(..., help="List folder, e.g. lists/real-estate-2026"),
    only: list[str] = typer.Option(None, "--only", help='Render one person: --only "Russo, Michael" (repeatable)'),
    sample: int = typer.Option(None, "--sample", help="Render only the first N people with a headshot"),
    rename: bool = typer.Option(False, "--rename", help="Also copy matched files to headshots_clean/"),
) -> None:
    """All stages: match, crop, render every card, write the report."""
    cfg = _load(list_dir)
    try:
        rows, _ = pipeline.run(cfg, console, render=True, only=only, sample=sample, rename=rename)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2)
    raise typer.Exit(_exit_code(rows))


@app.command()
def preview(
    list_dir: Path = typer.Argument(..., help="List folder, e.g. lists/real-estate-2026"),
    person: str = typer.Option(None, "--person", help='Someone from people.csv: "Kim, Angela"'),
    headshot: Path = typer.Option(None, help="Headshot to use. Default: the person's match, or the first file in headshots/"),
    first: str = typer.Option(None, help="FirstName (for the filename) when not using --person"),
    last: str = typer.Option(None, help="LastName (for the filename) when not using --person"),
    name: str = typer.Option(None, help="Name line on the card. Default: first + last"),
    title: str = typer.Option(None, help="Position line"),
    company: str = typer.Option(None, help="Company line"),
    debug: bool = typer.Option(False, "--debug", help="Draw the frame, text boxes, baselines and a 50 px grid"),
    compare: Path = typer.Option(None, help="Canva card PNG to compare against (writes preview_compare.png)"),
) -> None:
    """Render one card for layout tuning (output/preview.png)."""
    cfg = _load(list_dir)

    if person:
        from .data import load_people
        from .match import load_overrides, match_people

        people = load_people(cfg.list_dir / "people.csv")
        hit = next((p for p in people if p.key.lower() == person.strip().lower()), None)
        if hit is None:
            console.print(f"[red]{person!r} is not in people.csv. Use the form \"Last, First\".[/red]")
            raise typer.Exit(2)
        if headshot is None:
            files = list_headshots(cfg.list_dir / "headshots")
            m = match_people([hit], files, cfg.list_dir / "headshots",
                             load_overrides(cfg.list_dir / "overrides.csv")).matches[0]
            headshot = m.file
            if headshot:
                console.print(f"Matched {m.file.name} (score {m.score:g}, {m.status})")
        p = hit
    else:
        p = Person(first_name=first or SAMPLE_PERSON.first_name, last_name=last or SAMPLE_PERSON.last_name,
                   title=SAMPLE_PERSON.title, company=SAMPLE_PERSON.company)
    if name:
        p.full_name = name
    if title:
        p.title = title
    if company:
        p.company = company

    if headshot is None:
        files = list_headshots(cfg.list_dir / "headshots")
        if not files:
            console.print(f"[red]No headshot given and none found in {cfg.list_dir / 'headshots'}[/red]")
            raise typer.Exit(2)
        headshot = files[0]

    result, crop = pipeline.render_one(cfg, p, headshot)
    image = draw_debug(result.image, cfg, result) if debug else result.image

    cfg.output.dir.mkdir(parents=True, exist_ok=True)
    out_path = cfg.output.dir / "preview.png"
    image.save(out_path)

    console.print(f"Headshot:  {headshot}  (face: {crop.detector}{', ' + str(crop.face) if crop.face else ''})")
    console.print(f"Wrote:     [bold]{out_path}[/bold] ({image.width}x{image.height})")
    console.print(f"Filename:  {output_filename(p, cfg.image_label)}")
    for tb in result.text_boxes:
        l, t, r, b = tb.bbox
        console.print(f"  {tb.label:<9} {tb.size:g}px  box x {l:.1f}..{r:.1f}  y {t:.1f}..{b:.1f}  baseline {tb.baseline:g}")
    if result.flags:
        console.print(f"[yellow]Flags: {', '.join(result.flags)}[/yellow]")

    if compare:
        sheet = compare_sheet(result.image, Image.open(compare))
        sheet_path = cfg.output.dir / "preview_compare.png"
        sheet.save(sheet_path)
        console.print(f"Compare:   [bold]{sheet_path}[/bold]")


@app.command()
def group(
    list_dir: Path = typer.Argument(..., help="List folder, e.g. lists/real-estate-2026"),
    ranges: list[str] = typer.Argument(..., help="Alphabetical ranges by last name, e.g. A-D F-L M-R S-Z"),
) -> None:
    """Copy rendered cards into output/groups/<range>/ by last-name initial. output/ stays the master."""
    from .data import load_people
    from .match import fold
    from .render import output_filename

    cfg = _load(list_dir)
    people = load_people(cfg.list_dir / "people.csv")
    spans = []
    for r in ranges:
        a, _, b = r.upper().partition("-")
        spans.append((r.upper(), a, b or a))

    groups_dir = cfg.output.dir / "groups"
    counts = {name: 0 for name, _, _ in spans}
    unplaced, missing = [], []
    wanted: set[Path] = set()
    for person in people:
        initial = fold(person.last_name)[:1].upper()
        target = next((name for name, a, b in spans if a <= initial <= b), None)
        if target is None:
            unplaced.append(person.key)
            continue
        src = cfg.output.dir / output_filename(person, cfg.image_label)
        if not src.exists():
            missing.append(person.key)
            continue
        dst = groups_dir / target / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        wanted.add(dst)
        counts[target] += 1

    # Refresh in place rather than deleting the folders: Explorer/OneDrive on
    # Windows often holds an open folder and makes rmtree fail.
    stale = [p for p in groups_dir.rglob("*.png") if p not in wanted] if groups_dir.exists() else []
    for p in stale:
        p.unlink()
    for d in sorted((d for d in groups_dir.glob("*") if d.is_dir()), reverse=True) if groups_dir.exists() else []:
        if d.name not in counts and not any(d.iterdir()):
            d.rmdir()

    for name, n in counts.items():
        console.print(f"  {name:<6} {n:>4} cards  -> {groups_dir / name}")
    console.print(f"{sum(counts.values())} of {len(people)} cards copied; master copy untouched in {cfg.output.dir}")
    if stale:
        console.print(f"Removed {len(stale)} stale card(s) from groups/")

    # Split the importer CSV the same way, so each group can be imported on its own.
    master = cfg.list_dir / "master.csv"
    if master.exists():
        import csv

        raw = master.read_bytes()
        enc = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "cp1252"
        rows = list(csv.DictReader(raw.decode(enc).splitlines()))
        header = list(rows[0]) if rows else []
        last_col = next((h for h in header if h.strip().lower().replace(" ", "") == "lastname"), None)
        if last_col is None:
            console.print(f"[yellow]{master.name}: no Last Name column, not split[/yellow]")
            return
        split = {name: [] for name, _, _ in spans}
        for row in rows:
            initial = fold(row[last_col])[:1].upper()
            target = next((name for name, a, b in spans if a <= initial <= b), None)
            if target:
                split[target].append(row)
        for name, group_rows in split.items():
            out = cfg.list_dir / f"master-{name}.csv"
            with open(out, "w", encoding=enc, newline="") as f:
                w = csv.DictWriter(f, fieldnames=header)
                w.writeheader()
                w.writerows(group_rows)
            console.print(f"  {name:<6} {len(group_rows):>4} rows   -> {out}")
    if unplaced:
        console.print(f"[yellow]Not in any range: {', '.join(unplaced)}[/yellow]")
    if missing:
        console.print(f"[yellow]No rendered card yet: {', '.join(missing)}[/yellow]")


TEMPLATE_LIST = Path(__file__).resolve().parents[2] / "lists" / "real-estate-2026"


@app.command()
def init(
    list_dir: Path = typer.Argument(..., help="New list folder, e.g. lists/energy-2026"),
    name: str = typer.Option(None, "--name", help='List name, e.g. "Energy 2026"'),
    label: str = typer.Option(None, "--label", help='Importer Image Label, e.g. "ROI Influencers Energy 2026"'),
) -> None:
    """Scaffold config.yaml and the folders for a new list."""
    if (list_dir / "config.yaml").exists():
        console.print(f"[red]{list_dir / 'config.yaml'} already exists[/red]")
        raise typer.Exit(2)
    list_name = name or list_dir.name.replace("-", " ").title()
    image_label = label or f"ROI Influencers {list_name}"

    (list_dir / "headshots").mkdir(parents=True, exist_ok=True)
    src = TEMPLATE_LIST / "config.yaml"
    text = src.read_text(encoding="utf-8") if src.exists() else ""
    import re
    text = re.sub(r'^list_name:.*$', f'list_name: "{list_name}"', text, flags=re.M)
    text = re.sub(r'^image_label:.*$', f'image_label: "{image_label}"   # must match the importer\'s Image Label exactly',
                  text, flags=re.M)
    (list_dir / "config.yaml").write_text(text, encoding="utf-8")
    (list_dir / "people.csv").write_text("FirstName,LastName,FullName,Title,Company,ImageFileName,Headshot\n",
                                         encoding="utf-8")
    (list_dir / "overrides.csv").write_text("LastName,FirstName,Headshot\n", encoding="utf-8")
    console.print(f"Created {list_dir}/ with config.yaml, people.csv, overrides.csv, headshots/")
    console.print("Next: export background.png from Canva into it, fill people.csv, drop headshots in headshots/,")
    console.print(f"then tune with:  roicards preview {list_dir} --debug")


if __name__ == "__main__":
    app()
