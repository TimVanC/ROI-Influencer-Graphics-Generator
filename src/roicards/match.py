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
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "esq", "phd", "md", "cpa", "aia", "pe", "sior", "do", "mba"}

# Common short forms. Both directions are checked, so "Robert" on the list
# matches "Bob" in a filename and vice versa.
NICKNAMES = {
    "robert": ["bob", "rob", "bobby", "robbie"], "richard": ["rich", "rick", "dick", "richie"],
    "william": ["bill", "will", "billy", "willie"], "michael": ["mike", "mikey"],
    "christopher": ["chris"], "nicholas": ["nick", "nicky"], "anthony": ["tony"],
    "edward": ["ed", "eddie", "ted"], "edwin": ["ed"], "james": ["jim", "jimmy", "jamie"],
    "joseph": ["joe", "joey"], "thomas": ["tom", "tommy"], "steven": ["steve"], "stephen": ["steve"],
    "andrew": ["andy", "drew"], "jeffrey": ["jeff"], "david": ["dave"], "daniel": ["dan", "danny"],
    "matthew": ["matt"], "timothy": ["tim"], "jonathan": ["jon"], "nathaniel": ["nate", "nat"],
    "eugene": ["gene"], "debra": ["deb", "debbie"], "deborah": ["deb", "debbie"],
    "elizabeth": ["liz", "beth", "betsy"], "jennifer": ["jen", "jenny"], "rebecca": ["becky"],
    "patrick": ["pat"], "peter": ["pete"], "samuel": ["sam"], "benjamin": ["ben"],
    "zygmunt": ["zygi"], "charles": ["charlie", "chuck", "chick"], "lawrence": ["larry"],
    "gerard": ["gerry", "jerry"], "gerald": ["gerry", "jerry"], "frederick": ["fred"],
    "ronald": ["ron"], "donald": ["don"], "raymond": ["ray"], "kenneth": ["ken"],
    "gregory": ["greg"], "douglas": ["doug"], "katherine": ["kate", "kathy", "katie"],
    "margaret": ["peggy", "meg"], "victor": ["vic"], "vincent": ["vince"], "allen": ["al"],
    "alexander": ["alex"], "mitchell": ["mitch"], "walter": ["walt"], "harvey": ["harv"],
    "joshua": ["josh"], "zachary": ["zach"], "abraham": ["abe"], "melissa": ["mel"],
}
_NICK_TO_FULL: dict[str, set[str]] = {}
for _full, _nicks in NICKNAMES.items():
    for _n in _nicks:
        _NICK_TO_FULL.setdefault(_n, set()).add(_full)


def nickname_forms(first: str) -> set[str]:
    """{'robert', 'bob', 'rob', ...} for either 'Robert' or 'Bob'."""
    forms = {first}
    forms |= set(NICKNAMES.get(first, []))
    for full in _NICK_TO_FULL.get(first, ()):
        forms.add(full)
        forms |= set(NICKNAMES[full])
    return forms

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
    'van der Berg' -> ['van', 'der', 'berg', 'vanderberg']; 'Smith-Jones' -> ['smith', 'jones', 'smithjones'].
    First names: 'Robert E.' -> ['robert', 'bob', 'rob', ...]; initials and joined forms are left out."""
    def split(s: str, joined: bool) -> list[str]:
        parts = [fold(p) for p in re.split(r"[\s\-]+", s)]
        parts = [p for p in parts if p and p not in SUFFIXES]
        if joined and len(parts) > 1:
            parts.append("".join(parts))
        return parts

    last = split(person.last_name, joined=True)
    # Nicknames in parentheses or quotes: Robert "Bob" -> robert, bob
    nick_re = r'["(]([^")]+)[")]'
    first = split(re.sub(nick_re, " ", person.first_name), joined=False)
    first += [fold(n) for n in re.findall(nick_re, person.first_name)]
    first = [f for f in first if len(f) > 1 and f not in last]  # no middle initials, no 'James E. Hanson' / 'Hanson'
    for f in list(first):
        first += sorted(nickname_forms(f) - set(first))
    return last, first


def _best(tokens: list[str], targets: list[str]) -> float:
    return max((fuzz.ratio(a, b) for a in targets for b in tokens), default=0.0)


def score(person: Person, tokens: list[str], unique_last: bool) -> float:
    """FR-1.2: 60% last name, 30% first name, 10% whole name."""
    if not tokens:
        return 0.0
    last, first = name_parts(person)
    joined = "".join(tokens)
    initial = fold(person.first_name)[:1]
    name_like = [t for t in tokens if len(t) > 2 and t not in last]  # tokens that could be a first name

    last_score = _best(tokens, last)
    if any(t == f + ln or t == ln + f for f in first for ln in last for t in tokens):
        return 100.0  # carlgoldberg / goldbergcarl as one token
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
    if unique_last and last_score >= 95 and first_score < 50 and not name_like:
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
    alternatives: list[tuple[Path, float]] = field(default_factory=list)  # unused files that also look like this person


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
    # A last name is "unique" when none of its tokens belongs to anyone else
    # (so 'Kushner Meyer' is not unique while there's a 'Kushner').
    parts = [name_parts(p) for p in people]
    own_tokens = [last[:-1] if len(last) > 1 else last for last, _ in parts]
    token_owners: dict[str, set[int]] = {}
    for i, toks in enumerate(own_tokens):
        for t in toks:
            token_owners.setdefault(t, set()).add(i)
    unique = {i: all(len(token_owners[t]) == 1 for t in toks) for i, toks in enumerate(own_tokens)}

    S = np.zeros((len(free_people), len(free_files)))
    if free_people and free_files:
        tokens = [normalize_filename(f.name) for f in free_files]
        for r, i in enumerate(free_people):
            for c, toks in enumerate(tokens):
                S[r, c] = score(people[i], toks, unique[i])

    # Pass 1: confident pairs only. Pass 2: whoever is left, among files that
    # aren't a confidently matched person's spare photo. This stops a second
    # photo of Ras Baraka going to someone whose name merely resembles it.
    assigned: dict[int, int] = {}
    if free_people and free_files:
        sizes = np.array([f.stat().st_size for f in free_files], dtype=float)
        tiebreak = 0.9 * sizes / max(sizes.max(), 1)  # prefer the bigger (print-res) file on equal scores

        strong = np.where(S >= MATCHED_MIN, S + tiebreak, 0.0)
        for r, c in zip(*linear_sum_assignment(strong, maximize=True)):
            if S[r, c] >= MATCHED_MIN:
                assigned[int(r)] = int(c)
        spare = {c for c in range(len(free_files)) if c not in assigned.values()
                 and any(S[r, c] >= MATCHED_MIN for r in assigned)}
        rows2 = [r for r in range(len(free_people)) if r not in assigned]
        cols2 = [c for c in range(len(free_files)) if c not in assigned.values() and c not in spare]
        if rows2 and cols2:
            weak = np.array([[S[r, c] + tiebreak[c] if S[r, c] >= REVIEW_MIN else 0.0 for c in cols2] for r in rows2])
            for rr, cc in zip(*linear_sum_assignment(weak, maximize=True)):
                r, c = rows2[rr], cols2[cc]
                if S[r, c] >= REVIEW_MIN:
                    assigned[r] = c
    confident = {c: r for r, c in assigned.items() if S[r, c] >= MATCHED_MIN}

    for r, i in enumerate(free_people):
        p = people[i]
        order = [int(k) for k in np.argsort(-S[r])] if free_files else []
        c = assigned.get(r)
        if c is None:
            m = Match(p, "missing")
            if order and S[r, order[0]] >= REVIEW_MIN:  # wanted a file that went to someone else
                m.runner_up, m.runner_up_score = free_files[order[0]], float(S[r, order[0]])
                m.flags.append("file_taken")
            matches[i] = m
            continue
        s = float(S[r, c])
        others = [(float(S[r, k]), k) for k in order if k != c]
        ru_score, ru_c = others[0] if others else (0.0, None)
        rivals = [S[r2, c] for r2 in range(len(free_people)) if r2 != r]
        rival = max(rivals) if rivals else 0.0
        status, flags = ("matched" if s >= MATCHED_MIN else "review"), []
        # Runner-up confidently taken by someone else: this person may have the wrong file.
        # A runner-up nobody took is just a second photo (multiple_files, below).
        if s - ru_score < MARGIN and ru_score >= REVIEW_MIN and ru_c in confident and confident[ru_c] != r:
            status, flags = "review", ["close_runner_up"]
        if s - rival < MARGIN and rival >= REVIEW_MIN:  # someone else wants this file nearly as much
            status, flags = "review", flags + ["ambiguous_file"]
        matches[i] = Match(
            p, status, free_files[c], s,
            runner_up=free_files[ru_c] if ru_c is not None and ru_score > 0 else None,
            runner_up_score=ru_score, flags=flags,
        )
        taken.add(free_files[c])

    ordered = [matches[i] for i in range(len(people))]
    orphans = [f for f in files if f not in taken]

    # Several files for one person (FR: duplicates): the chosen one is the
    # best score; the rest are flagged so a human can pick.
    if free_people and free_files:
        orphan_cols = [c for c, f in enumerate(free_files) if f in orphans]
        for r, i in enumerate(free_people):
            m = matches[i]
            alts = [(free_files[c], float(S[r, c])) for c in orphan_cols if S[r, c] >= MATCHED_MIN]
            if alts and m.file is not None and m.status == "matched":
                m.alternatives = sorted(alts, key=lambda a: -a[1])
                m.flags.append("multiple_files")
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
