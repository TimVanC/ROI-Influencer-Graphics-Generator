"""report.csv, report.html and the terminal summary (PRD stage 4)."""

import csv
from dataclasses import dataclass, field
from pathlib import Path

from jinja2 import Environment, PackageLoader, select_autoescape
from rich.console import Console
from rich.table import Table

from .match import Match

FLAG_HELP = {
    "crop_fallback": "no face found; centered crop",
    "multi_face": "several faces; used the largest",
    "face_cut": "face doesn't fit the frame at this zoom",
    "low_res": "photo smaller than the frame; upscaled",
    "text_overflow": "text too long even at min size, wrapped",
    "text_wrapped": "a line wrapped onto two",
    "close_runner_up": "another file scores nearly as high",
    "ambiguous_file": "another person wants this file nearly as much",
    "file_taken": "best file went to someone else",
    "override_not_found": "overrides.csv / Headshot file not found",
    "override_duplicate": "two people point at the same file",
    "missing_title": "no Title in people.csv",
    "missing_company": "no Company in people.csv",
    "multiple_files": "other unused files also look like this person; check the right one was picked",
    "used_alternative": "rendered from one of the other files (the first was unreadable or lower-res)",
    "render_error": "no readable headshot; see the log",
    "slug_collision": "filename is a substring of another person's (importer may mix them up)",
}


@dataclass
class Row:
    match: Match
    output_file: str = ""      # filename in output/
    flags: list[str] = field(default_factory=list)
    rendered: bool = False

    @property
    def person(self):
        return self.match.person

    @property
    def status(self) -> str:
        return self.match.status

    @property
    def all_flags(self) -> list[str]:
        return sorted(set(self.person.flags + self.match.flags + self.flags))

    @property
    def needs_review(self) -> bool:
        return self.status != "matched" or bool(self.all_flags)


def write_csv(rows: list[Row], orphans: list[Path], path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["LastName", "FirstName", "Status", "Headshot", "Score", "RunnerUp", "RunnerUpScore",
                    "Source", "Flags", "Alternatives", "OutputFile"])
        for r in rows:
            m = r.match
            w.writerow([
                r.person.last_name, r.person.first_name, m.status,
                m.file.name if m.file else "", m.score or "",
                m.runner_up.name if m.runner_up else "", m.runner_up_score or "",
                m.source, " ".join(r.all_flags),
                "; ".join(f"{f.name} ({s:g})" for f, s in m.alternatives), r.output_file,
            ])
        for o in orphans:
            w.writerow(["", "", "orphan", o.name, "", "", "", "", "", "", ""])


def write_html(rows: list[Row], orphans: list[Path], list_name: str, output_dir: Path, path: Path) -> None:
    env = Environment(loader=PackageLoader("roicards", "templates"), autoescape=select_autoescape(["html"]))
    tpl = env.get_template("report.html")
    flagged = [r for r in rows if r.needs_review]
    clean = [r for r in rows if not r.needs_review]
    try:
        rel = output_dir.relative_to(path.parent).as_posix()
    except ValueError:
        rel = output_dir.as_posix()
    html = tpl.render(
        list_name=list_name, flagged=flagged, clean=clean, orphans=orphans,
        output_rel=rel, flag_help=FLAG_HELP, counts=summary_counts(rows, orphans),
    )
    path.write_text(html, encoding="utf-8")


def summary_counts(rows: list[Row], orphans: list[Path]) -> dict[str, int]:
    return {
        "people": len(rows),
        "matched": sum(r.status == "matched" for r in rows),
        "review": sum(r.status == "review" for r in rows),
        "missing": sum(r.status == "missing" for r in rows),
        "orphans": len(orphans),
        "rendered": sum(r.rendered for r in rows),
        "flagged": sum(bool(r.all_flags) for r in rows),
    }


def print_summary(console: Console, rows: list[Row], orphans: list[Path], show_rows: bool = True) -> None:
    c = summary_counts(rows, orphans)
    console.print(
        f"[bold]{c['people']} people[/bold]: [green]{c['matched']} matched[/green], "
        f"[yellow]{c['review']} review[/yellow], [red]{c['missing']} missing[/red], "
        f"{c['orphans']} orphan files, {c['rendered']} rendered, {c['flagged']} flagged"
    )
    if not show_rows:
        return
    todo = [r for r in rows if r.needs_review]
    if todo:
        table = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
        for col in ("Person", "Status", "Headshot", "Score", "Runner-up", "Flags"):
            table.add_column(col)
        for r in todo:
            m = r.match
            color = {"matched": "green", "review": "yellow", "missing": "red"}[m.status]
            table.add_row(
                r.person.key, f"[{color}]{m.status}[/{color}]",
                m.file.name if m.file else "-", f"{m.score:g}" if m.score else "-",
                f"{m.runner_up.name} ({m.runner_up_score:g})" if m.runner_up else "-",
                " ".join(r.all_flags),
            )
        console.print(table)
    if orphans:
        console.print(f"[dim]Unused files: {', '.join(o.name for o in orphans[:15])}"
                      f"{' ...' if len(orphans) > 15 else ''}[/dim]")
