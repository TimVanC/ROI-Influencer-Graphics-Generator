"""roicards command line."""

import logging
from pathlib import Path

import typer
from PIL import Image
from rich.console import Console
from rich.logging import RichHandler

from .config import load_config
from .crop import IMAGE_EXTENSIONS, load_image
from .data import Person
from .render import compare_sheet, draw_debug, output_filename, render_card

app = typer.Typer(no_args_is_help=True, add_completion=False, help="ROI-NJ influencer card generator.")
console = Console()

# Milestone 1: one hardcoded person for tuning the layout against Canva.
# Override any field with --name / --title / --company to match the text
# on the Canva card you're comparing against.
SAMPLE_PERSON = Person(
    first_name="Angela",
    last_name="Kim",
    full_name="Angela Kim",
    title="Executive Vice President",
    company="Kim Realty Partners",
)


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v")) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_time=False, show_path=False)],
    )


def _first_headshot(folder: Path) -> Path | None:
    files = sorted(p for p in folder.rglob("*") if p.suffix.lower() in IMAGE_EXTENSIONS)
    return files[0] if files else None


@app.command()
def preview(
    list_dir: Path = typer.Argument(..., help="List folder, e.g. lists/real-estate-2026"),
    headshot: Path | None = typer.Option(None, help="Headshot to use. Default: first image in <list>/headshots/"),
    first: str = typer.Option(SAMPLE_PERSON.first_name, help="FirstName (used in the filename)"),
    last: str = typer.Option(SAMPLE_PERSON.last_name, help="LastName (used in the filename)"),
    name: str | None = typer.Option(None, help="Name line on the card. Default: first + last"),
    title: str = typer.Option(SAMPLE_PERSON.title, help="Position line"),
    company: str = typer.Option(SAMPLE_PERSON.company, help="Company line"),
    debug: bool = typer.Option(False, "--debug", help="Draw the frame, text boxes, baselines and a 50 px grid"),
    compare: Path | None = typer.Option(None, help="Canva card PNG to compare against (writes preview_compare.png)"),
) -> None:
    """Render one card for layout tuning."""
    cfg = load_config(list_dir)

    if headshot is None:
        headshot = _first_headshot(cfg.list_dir / "headshots")
        if headshot is None:
            console.print(f"[red]No headshot given and none found in {cfg.list_dir / 'headshots'}[/red]")
            raise typer.Exit(1)

    person = Person(
        first_name=first,
        last_name=last,
        full_name=name or "",
        title=title,
        company=company,
    )
    result = render_card(cfg, person, load_image(headshot))
    image = draw_debug(result.image, cfg, result) if debug else result.image

    cfg.output.dir.mkdir(parents=True, exist_ok=True)
    out_path = cfg.output.dir / "preview.png"
    image.save(out_path)

    console.print(f"Headshot:  {headshot}")
    console.print(f"Wrote:     [bold]{out_path}[/bold] ({image.width}x{image.height})")
    console.print(f"Filename:  {output_filename(person, cfg.image_label)}  (name a full run will use)")
    for tb in result.text_boxes:
        l, t, r, b = tb.bbox
        console.print(f"  {tb.label:<9} {tb.size:g}px  box x {l:.1f}..{r:.1f}  y {t:.1f}..{b:.1f}  baseline {tb.baseline:g}")
    if result.flags:
        console.print(f"[yellow]Flags: {', '.join(result.flags)}[/yellow]")

    if compare:
        # Compare the clean render, not the debug overlay
        sheet = compare_sheet(result.image, Image.open(compare))
        sheet_path = cfg.output.dir / "preview_compare.png"
        sheet.save(sheet_path)
        console.print(f"Compare:   [bold]{sheet_path}[/bold]")


if __name__ == "__main__":
    app()
