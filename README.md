# roi-card-generator

Turns one `people.csv` and a folder of raw headshots into a finished ROI-NJ
influencer card per person, named exactly the way the ROI Influencer Importer
plugin expects (`{LastName}, {FirstName} - {Image Label}.png`, or
`ImageFileName` when set). Replaces the manual Canva Bulk Create step.
Full spec: [PRD.md](PRD.md).

**Status:** milestones 1–5 built. Milestone 6 (the real Real Estate run) is next.

## Setup (Windows)

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync
uv run roicards --help
```

If `uv` isn't on your PATH, `py -m uv sync` / `py -m uv run roicards ...` works too.

## A list folder

```
lists/real-estate-2026/
  config.yaml        # everything list-specific (committed)
  background.png     # Canva export with the frame and per-person text removed (git-ignored)
  people.csv         # FirstName, LastName, FullName, Title, Company, [ImageFileName], [Headshot]
  headshots/         # raw files, any names, subfolders fine: jpg png webp heic tif
  overrides.csv      # optional: LastName,FirstName,Headshot
  output/            # rendered cards, report thumbnails
  report.csv / report.html
```

Column headers are case-insensitive; `position` works for `Title`. Names are
rendered exactly as typed (no title-casing). Duplicate people are an error.

## Commands

```powershell
uv run roicards render  lists/real-estate-2026                # everything: match, crop, render, report
uv run roicards render  lists/real-estate-2026 --sample 10    # first 10 people with a headshot
uv run roicards render  lists/real-estate-2026 --only "Russo, Michael"
uv run roicards match   lists/real-estate-2026                # matching + report only, no renders
uv run roicards match   lists/real-estate-2026 --rename       # also copies matches to headshots_clean/
uv run roicards preview lists/real-estate-2026 --person "Kim, Angela" --debug
uv run roicards init    lists/energy-2026 --name "Energy 2026" --label "ROI Influencers Energy 2026"
uv run roicards group   lists/real-estate-2026 A-D F-L M-R S-Z   # copies cards into output/groups/<range>/ and,
                                                                 # if master.csv exists, writes master-<range>.csv
```

Exit code is 1 when anyone is `review` or `missing`, 0 when the list is clean.

## Workflow for a list

1. `roicards init lists/<name>`; export the blank card from Canva to `background.png`
   (2x, 1536 x 1000, is best); fill `people.csv`; drop headshots in `headshots/`.
2. `roicards match` and read the summary. Fix `review` / `missing` rows by adding
   lines to `overrides.csv` (`LastName,FirstName,Headshot`) or filling the
   `Headshot` column, then re-run. Unused files are listed as orphans.
3. `roicards render`. Open `report.html`: flagged cards are pinned to the top.
   Flags: `crop_fallback` (no face found), `multi_face`, `face_cut`, `low_res`,
   `text_wrapped`, `text_overflow`, `slug_collision` (one person's filename is
   inside another's, the importer may attach the wrong image), and matching
   flags `close_runner_up` / `ambiguous_file`.
4. Fix, re-run (crops are cached in `.cache/crops/`, so re-renders are fast),
   bulk-upload `output/` to the Media Library, run the importer.

## Matching

Filenames are normalized (accents, separators, digits, hashes and noise words
like `headshot`, `final`, `v2` dropped) and scored against every person:
60% last name, 30% first name (an initial or a nickname counts: Bob/Robert,
Chick/Charles, Zygi/Zygmunt), 10% whole name. Confident pairs are assigned
first by optimal assignment (Hungarian), then whoever is left gets a `review`
match from the remaining files. A bare last name (`kim.jpg`) is a confident
match only when nobody else on the list shares it; two Smiths both land in
`review`. When several files look like the same person, the bigger one is
used and the rest are listed under `multiple_files`; if the chosen file can't
be read, the next one is used (`used_alternative`). Files that match nobody
are listed as orphans.

## Filenames

Built like the plugin: `Last, First - <image_label>.png`, or `ImageFileName`.
The plugin matches by WordPress `sanitize_title` substring, so filenames drop
accents (card keeps them), `:` `&` `.` and Windows-illegal characters.
Apostrophes stay.

## Tuning a layout (milestone 1)

```powershell
uv run roicards preview lists/real-estate-2026 --debug
uv run roicards preview lists/real-estate-2026 --first Tim --last "Van Cauwenberge" --title Founder --company "Vanhaus Solutions" --compare "lists\real-estate-2026\reference\canva-sample.png"
```

- `--debug` draws a 50 px grid, the frame (red), text boxes (yellow),
  baselines (magenta), the right-edge anchor and max-width bound (cyan), all
  labelled in the 1x coordinates used by `config.yaml`.
- `--compare` writes `output/preview_compare.png`: Canva | render | 50% blend |
  difference x4. Ghosting in the blend means misalignment.
- Text `y` values are baselines. Long lines shrink 1 pt at a time to `min_size`,
  then wrap onto two lines, pushing the lines below down; the name never moves.
  Raise `min_size` to make lines wrap sooner. Real Estate 2026 uses 22 for the
  name (shrink only, never wraps in practice) and 14 for position/company
  (shrink a little, then wrap).

Fonts in `fonts/`: `MontserratClassic-Bold.ttf` is Montserrat v6.002 Bold
(Canva's "Montserrat Classic"); `Montserrat-Medium.ttf` is v7.222. SIL OFL.
Face detection uses `models/blaze_face_short_range.tflite` (MediaPipe), with
OpenCV's Haar cascade as fallback.

## Layout

```
fonts/  models/  lists/<list>/
src/roicards/
  cli.py        # typer commands: match, render, preview, init
  pipeline.py   # runs the stages for one list
  config.py     # pydantic models for config.yaml
  data.py       # people.csv loading + validation
  match.py      # normalize, score, assign, overrides
  crop.py       # image loading, face detection, crop, cache
  render.py     # Pillow compositing, text fitting, output filename
  report.py     # report.csv / report.html / terminal summary
  templates/report.html
tests/
```
