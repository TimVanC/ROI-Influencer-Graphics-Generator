"""People data: load and validate people.csv."""

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

# Accepted header spellings (case-insensitive). The importer's own CSV uses
# the first spelling; the Power List test file uses "position".
COLUMN_ALIASES = {
    "FirstName": ["firstname", "first name", "first"],
    "LastName": ["lastname", "last name", "last"],
    "FullName": ["fullname", "full name", "name"],
    "Title": ["title", "position"],
    "Company": ["company", "organization", "organisation"],
    "ImageFileName": ["imagefilename", "image file name", "image filename"],
    "Headshot": ["headshot", "headshot file", "photo"],
}
REQUIRED = ["FirstName", "LastName", "Title", "Company"]

SMART_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', " ": " "})


@dataclass
class Person:
    first_name: str
    last_name: str
    title: str
    company: str
    full_name: str = ""
    image_file_name: str = ""
    headshot: str = ""
    row: int = 0  # 1-based CSV data row, for messages
    flags: list[str] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        """Name line on the card. Rendered exactly as given, never title-cased."""
        return self.full_name or f"{self.first_name} {self.last_name}"

    @property
    def key(self) -> str:
        """'Last, First': how people are referred to in reports and --only."""
        return f"{self.last_name}, {self.first_name}"


def _clean(value) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return " ".join(str(value).translate(SMART_QUOTES).split())


def _map_columns(columns: list[str]) -> dict[str, str]:
    """Map canonical names to the CSV's actual header names."""
    lookup = {c.strip().lower(): c for c in columns}
    found = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in lookup:
                found[canonical] = lookup[alias]
                break
    return found


def load_people(csv_path: Path) -> list[Person]:
    if not csv_path.exists():
        raise FileNotFoundError(f"No people.csv at {csv_path}")
    df = _read_csv(csv_path)
    cols = _map_columns(list(df.columns))

    missing = [c for c in REQUIRED if c not in cols]
    if missing:
        raise ValueError(
            f"{csv_path.name} is missing required column(s): {', '.join(missing)}. "
            f"Found: {', '.join(df.columns)}"
        )

    people: list[Person] = []
    for i, row in df.iterrows():
        get = lambda c: _clean(row[cols[c]]) if c in cols else ""  # noqa: E731
        if not any(get(c) for c in REQUIRED):
            continue  # blank line
        p = Person(
            first_name=get("FirstName"),
            last_name=get("LastName"),
            title=get("Title"),
            company=get("Company"),
            full_name=get("FullName"),
            image_file_name=get("ImageFileName"),
            headshot=get("Headshot"),
            row=int(i) + 2,  # header is line 1
        )
        if not p.first_name or not p.last_name:
            raise ValueError(f"{csv_path.name} row {p.row}: empty first or last name")
        for c in ("Title", "Company"):
            if not getattr(p, _attr(c)):
                p.flags.append(f"missing_{c.lower()}")  # rendered with a blank line, flagged for review
        people.append(p)

    seen: dict[str, Person] = {}
    dupes = []
    for p in people:
        k = p.key.lower()
        if k in seen:
            dupes.append(f"{seen[k].key} (rows {seen[k].row} and {p.row})")
        seen.setdefault(k, p)
    if dupes:
        raise ValueError(f"{csv_path.name} has duplicate people: {'; '.join(dupes)}")
    if not people:
        raise ValueError(f"{csv_path.name} has no people in it")
    return people


def _read_csv(csv_path: Path) -> pd.DataFrame:
    """UTF-8 (with or without BOM) first; Excel on Windows often saves cp1252."""
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return pd.read_csv(csv_path, dtype=str, keep_default_na=False, encoding=enc)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"{csv_path.name}: can't decode as UTF-8 or Windows-1252")


def _attr(column: str) -> str:
    return {"FirstName": "first_name", "LastName": "last_name", "Title": "title", "Company": "company"}[column]
