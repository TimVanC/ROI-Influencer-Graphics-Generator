"""Match messy headshot filenames to people (PRD stage 1).

normalize -> score every (person, file) pair with rapidfuzz -> solve the
assignment with the Hungarian algorithm -> classify matched / review / missing.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from rapidfuzz import fuzz
from scipy.optimize import linear_sum_assignment

from .data import Person

NOISE_WORDS = {
    "headshot", "headshots", "photo", "pic", "picture", "image", "img", "dsc", "final",
    "copy", "edited", "edit", "new", "hi", "res", "hires", "lowres", "web", "print",
    "cropped", "crop", "small", "large", "official", "portrait", "profile", "bio",
    "v1", "v2", "v3", "jpg", "jpeg", "png", "tif", "tiff", "heic", "webp", "roi", "nj",
    "influencer", "influencers", "list", "2024", "2025", "2026", "2027",
}
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "esq", "phd", "md", "cpa", "aia", "pe"}

MATCHED_MIN = 85   # best score needed for `matched`
REVIEW_MIN = 60    # below this a person is `missing`
MARGIN = 10        # runner-up must be this far behind


def fold(text: str) -> str:
    """Lowercase, strip accents and anything that isn't a letter or digit."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", text.lower())


def normalize_filename(name: str) -> list[str]:
    """FR-1.1: tokens worth matching on, from a messy filename."""
    stem = Path(name).stem
    stem = unicodedata.normalize("NFKD", stem)
    stem = "".join(ch for ch in stem if not unicodedata.combining(ch)).lower()
    tokens = []
    for t in re.split(r"[\s_\-.,()\[\]+&'\"]+", stem):
        t = re.sub(r"[^a-z0-9]", "", t)
        if not t or t.isdigit() or t in NOISE_WORDS or re.fullmatch(r"v\d+", t):
            continue
        if len(t) >= 8 and re.fullmatch(r"[0-9a-f]+", t) and any(c.isdigit() for c in t):
            continue  # hash-like: 3f9a2c1e
        # russo2026 -> russo, 2026 ; img4421 -> img, 4421
        for part in re.findall(r"[a-z]+|[0-9]+", t):
            if not part.isdigit() and part not in NOISE_WORDS:
                tokens.append(part)
    return tokens


def name_parts(person: Person) -> tuple[list[str], list[str]]:
    """(last-name tokens, first-name tokens), folded, suffixes dropped.
    'van der Berg' -> ['van', 'der', 'berg', 'vanderberg']; 'Smith-Jones' -> ['smith', 'jones', 'smithjones']."""
    def split(s: str) -> list[str]:
        parts = [fold(p) for p in re.split(r"[\s\-]+", s)]
        parts = [p for p in parts if p and p not in SUFFIXES]
        if len(parts) > 1:
            parts.append("".join(parts))
        return parts

    # Nicknames in parentheses or quotes: Robert "Bob" -> robert, bob
    nick_re = r'["(]([^")]+)[")]'
    first = split(re.sub(nick_re, " ", person.first_name))
    first += [fold(n) for n in re.findall(nick_re, person.first_name)]
    return split(person.last_name), first


def _best(tokens: list[str], targets: list[str]) -> float:
    return max((fuzz.ratio(a, b) for a in targets for b in tokens), default=0.0)


def score(person: Person, tokens: list[str], unique_last: bool) -> float:
    """FR-1.2: 60% last name, 30% first name, 10% whole name."""
    if not tokens:
        return 0.0
    last, first = name_parts(person)
    joined = "".join(tokens)
    initial = first[0][0] if first and first[0] else ""

    last_score = _best(tokens, last)
    for ln in last:
        if len(ln) >= 4 and any(t.endswith(ln) and len(t) <= len(ln) + 2 for t in tokens):
            last_score = max(last_score, 95)  # jsmith, msmith
        if len(ln) >= 5 and ln in joined and last_score < 90:
            last_score = max(last_score, 90)  # smithjohn2026

    first_score = _best(tokens, first)
    if initial:
        if any(t == initial for t in tokens):
            first_score = max(first_score, 70)  # smith_j
        if any(t == initial + ln for ln in last for t in tokens):
            first_score = max(first_score, 70)  # jsmith
    if unique_last and last_score >= 95 and first_score < 50:
        first_score = 100  # "smith.jpg" and only one Smith on the list

    full_score = max(
        fuzz.token_set_ratio(" ".join(first[:1] + last[:1]), " ".join(tokens)),
        fuzz.partial_ratio("".join(first[:1] + last[:1]), joined),
        fuzz.partial_ratio("".join(last[:1] + first[:1]), joined),
    )
    return round(0.6 * last_score + 0.3 * first_score + 0.1 * full_score, 1)


@dataclass
class Match:
    person: Person
    status: str                  # matched | review | missing
    file: Path | None = None
    score: float = 0.0
    runner_up: Path | None = None
    runner_up_score: float = 0.0
    source: str = "fuzzy"        # fuzzy | headshot-column | overrides | none
    flags: list[str] = field(default_factory=list)


@dataclass
class MatchResult:
    matches: list[Match]
    orphans: list[Path]


def _find_file(files: list[Path], folder: Path, name: str) -> Path | None:
    """Resolve an override filename: exact path, basename, or stem (any extension)."""
    cand = folder / name
    if cand.exists():
        return cand
    name_l = name.lower()
    for f in files:
        if f.name.lower() == name_l or f.stem.lower() == Path(name_l).stem:
            return f
    return None


def match_people(
    people: list[Person], files: list[Path], folder: Path, overrides: dict[str, str] | None = None
) -> MatchResult:
    """Assign at most one file per person and one person per file (FR-1.3).
    `overrides` maps 'Last, First' (lower-case) to a filename and wins over fuzzy matching (FR-1.5)."""
    overrides = overrides or {}
    matches: dict[int, Match] = {}
    taken: set[Path] = set()

    # Manual assignments first
    for i, p in enumerate(people):
        forced = overrides.get(p.key.lower()) or p.headshot
        if not forced:
            continue
        source = "overrides" if p.key.lower() in overrides else "headshot-column"
        f = _find_file(files, folder, forced)
        if f is None:
            matches[i] = Match(p, "missing", source=source, flags=["override_not_found"])
        elif f in taken:
            matches[i] = Match(p, "review", f, 100, source=source, flags=["override_duplicate"])
        else:
            matches[i] = Match(p, "matched", f, 100, source=source)
            taken.add(f)

    # Fuzzy for everyone else
    free_people = [i for i in range(len(people)) if i not in matches]
    free_files = [f for f in files if f not in taken]
    last_counts: dict[str, int] = {}
    for p in people:
        last_counts[fold(p.last_name)] = last_counts.get(fold(p.last_name), 0) + 1

    if free_people and free_files:
        tokens = [normalize_filename(f.name) for f in free_files]
        S = np.zeros((len(free_people), len(free_files)))
        for r, i in enumerate(free_people):
            unique = last_counts[fold(people[i].last_name)] == 1
            for c, toks in enumerate(tokens):
                S[r, c] = score(people[i], toks, unique)

        rows, cols = linear_sum_assignment(S, maximize=True)
        assigned = dict(zip(rows, cols))
        for r, i in enumerate(free_people):
            p = people[i]
            order = np.argsort(-S[r])
            best_c, best = int(order[0]), float(S[r, order[0]])
            c = assigned.get(r)
            if c is None or S[r, c] < REVIEW_MIN:
                m = Match(p, "missing")
                if best >= REVIEW_MIN:  # wanted a file that went to someone else
                    m.runner_up, m.runner_up_score = free_files[best_c], best
                    m.flags.append("file_taken")
                matches[i] = m
                continue
            s = float(S[r, c])
            others = [(float(S[r, k]), k) for k in order if k != c]
            ru_score, ru_c = others[0] if others else (0.0, None)
            # Another person who wants the same file nearly as much (two Smiths)
            rivals = [S[r2, c] for r2 in range(len(free_people)) if r2 != r]
            rival = max(rivals) if rivals else 0.0
            status = "matched"
            flags = []
            if s < MATCHED_MIN:
                status = "review"
            if s - ru_score < MARGIN and ru_score >= REVIEW_MIN:
                status, flags = "review", ["close_runner_up"]
            if s - rival < MARGIN and rival >= REVIEW_MIN:
                status, flags = "review", flags + ["ambiguous_file"]
            matches[i] = Match(
                p, status, free_files[c], s,
                runner_up=free_files[ru_c] if ru_c is not None and ru_score > 0 else None,
                runner_up_score=ru_score, flags=flags,
            )
            taken.add(free_files[c])
    else:
        for i in free_people:
            matches[i] = Match(people[i], "missing")

    ordered = [matches[i] for i in range(len(people))]
    orphans = [f for f in files if f not in taken]
    return MatchResult(ordered, orphans)


def load_overrides(path: Path) -> dict[str, str]:
    """overrides.csv: LastName,FirstName,Headshot -> {'last, first': headshot}."""
    if not path.exists():
        return {}
    import pandas as pd

    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    cols = {c.strip().lower(): c for c in df.columns}
    need = ["lastname", "firstname", "headshot"]
    if any(c not in cols for c in need):
        raise ValueError(f"{path.name} needs columns LastName, FirstName, Headshot")
    out = {}
    for _, row in df.iterrows():
        key = f"{row[cols['lastname']].strip()}, {row[cols['firstname']].strip()}".lower()
        if row[cols["headshot"]].strip():
            out[key] = row[cols["headshot"]].strip()
    return out
