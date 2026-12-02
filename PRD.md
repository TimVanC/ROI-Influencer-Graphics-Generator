# ROI Influencer Card Generator: PRD

Dec 1, 2026 · @Tim Van Cauwenberge

## Overview

A local Python CLI that turns one CSV and one folder of raw headshots into a finished influencer card per person, named exactly as the ROI Influencer Importer plugin expects. It replaces the Canva Bulk Create step, where every headshot is still placed and cropped by hand.

**Problem.** ROI-NJ's influencer lists run 100 to 230+ people. Canva fills name, position and company automatically, but each headshot is dragged in and cropped manually. Headshot files arrive with inconsistent names (a last name plus random characters), so matching them to people is also manual.

**Relationship to the importer plugin.** Separate project, separate repo. The two share only a contract:

- The same CSV (FirstName, LastName, Title, Company, optional ImageFileName).
- The output filename. The plugin attaches featured images named `Last, First - {Image Label}.png` (or the value of `ImageFileName`). This tool writes files with exactly that name.

Workflow after this ships: run the generator, bulk upload the output folder to the WordPress Media Library, run the importer as today.

## Goals and non-goals

Success = a 230-person list goes from CSV + raw headshots to upload-ready cards in under 15 minutes, with a human reviewing only the flagged rows.

**Goals**

- Match messy headshot filenames to CSV rows automatically, with a review report for anything uncertain.
- Crop every headshot around the face so all cards look consistently framed.
- Render cards that match the Canva design: background, photo frame, name, position, company.
- Name outputs so the importer plugin picks them up with no extra mapping.
- Reuse across every list (Real Estate, Energy, Power List) by swapping one config file and one background PNG.
- Re-render a single person or the whole list in one command after a correction.

**Non-goals (v1)**

- No WordPress upload. Media Library bulk upload stays manual.
- No GUI or web app. CLI only.
- No background removal or photo retouching.
- No changes to the importer plugin.
- No AI-generated layouts. The design comes from the exported Canva background.

## Inputs

Each list lives in its own folder with five inputs. Only the CSV and headshots change per person; the rest is set once per list.

```
lists/real-estate-2026/
  config.yaml
  people.csv
  background.png
  headshots/          # raw files, any names, any format
  overrides.csv       # optional, manual headshot fixes
```

**1. people.csv** (same file the importer uses)

| Column | Required | Used for |
| --- | --- | --- |
| FirstName | Yes | Matching, output filename |
| LastName | Yes | Matching, output filename |
| FullName | No | Name line on the card (falls back to First + Last) |
| Title | Yes | Position line |
| Company | Yes | Company line |
| ImageFileName | No | Overrides the output filename when set |
| Headshot | No | Exact headshot filename, skips fuzzy matching for that row |

Other columns (WriteUp, Rank, Category) are ignored.

**2. headshots/**: JPG, JPEG, PNG, WEBP, HEIC. Any filename. Subfolders scanned.

**3. background.png**: the card exported from Canva at final size with the photo frame and all per-person text removed. The list title, logo, sector bar and colors stay baked in.

**4. Fonts**: TTF/OTF files in `fonts/`. The current card appears to use Montserrat (Bold for the name, Medium or Regular for position and company). Confirm against the Canva template.

**5. config.yaml**: everything list-specific.

```yaml
list_name: "Real Estate 2026"
image_label: "Power List 2026 Real Estate"   # must match the importer's Image Label
canvas: { width: 768, height: 500, scale: 2 }  # render at 2x, export at 1x or 2x
background: background.png
photo_frame: { x: 481, y: 100, w: 232, h: 349, radius: 14, border: { width: 2, color: "#8FA9B8" } }
text:
  anchor_right_x: 474
  name:     { font: fonts/Montserrat-Bold.ttf,   size: 34, min_size: 22, color: "#FFFFFF", y: 268 }
  position: { font: fonts/Montserrat-Medium.ttf, size: 15, min_size: 11, color: "#E6DDF0", y: 306 }
  company:  { font: fonts/Montserrat-Medium.ttf, size: 15, min_size: 11, color: "#D9CCE8", y: 334 }
  max_width: 300
crop: { face_height_ratio: 0.42, face_center_y: 0.38 }
output: { format: png, dir: output/ }
```

Coordinates above are estimated from the 768 x 500 sample and get finalized in milestone 1.

## Pipeline and functional requirements

Four stages, each runnable on its own: match, crop, render, report. Matching never blocks rendering; rows without a confirmed headshot are skipped and listed.

&#91;embedded content: card pipeline · 4 stages, 1 review loop\]

Clean rows go straight from match to upload-ready files. Unmatched rows and crop or text flags land in the report, get fixed in overrides.csv, and re-run.

### Stage 1: Match headshots to people

- **FR-1.1** Normalize every headshot filename: strip extension, lowercase, remove accents, replace `_ - . ,` with spaces, drop tokens that are pure digits, hashes (8+ hex chars) or noise words (`headshot`, `photo`, `final`, `copy`, `img`, `dsc`, `edited`, `v1`, `v2`, `2026`, etc.).
- **FR-1.2** Score every file against every person with rapidfuzz. Score = weighted mix of last-name token match (60%), first-name token match (30%) and full-name partial ratio (10%). A first initial (`jsmith`, `smith_j`) counts as a partial first-name match.
- **FR-1.3** Resolve as an assignment problem, not greedily: each person gets at most one file and each file at most one person (Hungarian algorithm via scipy `linear_sum_assignment`).
- **FR-1.4** Classify each person:
  - `matched`: best score ≥ 85 and ≥ 10 points ahead of the runner-up.
  - `review`: best score 60 to 85, or two candidates within 10 points (e.g. two people named Smith).
  - `missing`: no score ≥ 60.
- **FR-1.5** The `Headshot` CSV column and `overrides.csv` (`LastName,FirstName,Headshot`) win over fuzzy matching.
- **FR-1.6** `--rename` copies matched files into `headshots_clean/` as `Last, First.ext`. Originals are never modified or deleted.
- **FR-1.7** Unused headshot files are listed in the report as `orphans`.

### Stage 2: Face-aware crop

- **FR-2.1** Load the image, apply EXIF orientation, convert to RGB (HEIC via pillow-heif).
- **FR-2.2** Detect faces with MediaPipe Face Detection (fallback: OpenCV Haar cascade). Use the largest face if several are found.
- **FR-2.3** Crop to the frame's aspect ratio so the face height = `face_height_ratio` of the crop height and the face center sits at `face_center_y` from the top. Clamp to image bounds; if clamping would cut the face, shrink the crop instead.
- **FR-2.4** No face detected: center-weighted crop biased to the upper third, and flag the row `crop_fallback` for review.
- **FR-2.5** Upscale warning: flag `low_res` when the crop is smaller than the frame's pixel size at render scale.
- **FR-2.6** Cache crops in `.cache/crops/` keyed by file hash + crop settings so re-renders are instant.

### Stage 3: Render the card

- **FR-3.1** Draw at `scale` x canvas size (default 2x) for crisp text, then downsample with LANCZOS if exporting at 1x.
- **FR-3.2** Layer order: background → photo masked to a rounded rectangle → frame border → text.
- **FR-3.3** Text is right-aligned to `anchor_right_x` on three lines: name, position, company.
- **FR-3.4** Text fitting (see Card layout spec).
- **FR-3.5** Output filename: `ImageFileName` if present, else `{LastName}, {FirstName} - {image_label}.png`. Must match the importer's construction byte for byte, including the comma, the spaces and the `-` separator.
- **FR-3.6** Sanitize only characters illegal on Windows (`\ / : * ? " < > |`); keep apostrophes and accents (O'Brien, Peña) and log any change.

### Stage 4: Report

- **FR-4.1** Write `report.csv` (one row per person: status, matched file, score, runner-up, flags, output file) and `report.html`.
- **FR-4.2** `report.html` shows a thumbnail grid of every rendered card with flagged rows pinned to the top, so the whole list can be eyeballed in one scroll.
- **FR-4.3** Print a terminal summary: matched / review / missing / orphans / rendered / flagged.

## Card layout spec

The photo frame and text block sit at fixed positions; only the text size flexes to fit. Coordinates are in 1x units of the 768 x 500 card and live in `config.yaml`.

| Element | Position (1x) | Style |
| --- | --- | --- |
| Photo frame | x 481, y 100, 232 x 349, radius 14 | 2 px border in the frame color, overlaps the bottom bar |
| Name | right edge at x 474, baseline y 268 | Montserrat Bold 34, white |
| Position | right edge at x 474, baseline y 306 | Montserrat Medium 15, light lavender |
| Company | right edge at x 474, baseline y 334 | Montserrat Medium 15, lighter lavender |

**Text fitting rules**, applied per line, in order:

1. Render at the configured size. If the line fits within `max_width` (300), done.
2. Shrink 1 pt at a time down to `min_size`.
3. Still too wide: wrap onto two lines at the best word break, keep the shrunk size, and push the lines below it down by one line height.
4. Still too wide: render at `min_size`, wrap, and flag `text_overflow` for review.

The name, position and company blocks stay right-aligned to the same edge. When a line wraps, the name stays where it is and the lines below it move down by one line height (decided 2026-12-02; an earlier draft re-centered the block).

Names are rendered as given in the CSV. No automatic title-casing, because names like McDonald, DeAngelis and van der Berg break it.

## CLI, project structure and stack

Python 3.11+, run locally on Windows, packaged with `uv` (or pip + venv). One entry point, `roicards`.

**Commands**

```
roicards match   lists/real-estate-2026            # stage 1 only, writes report, no renders
roicards match   lists/real-estate-2026 --rename   # also writes headshots_clean/
roicards render  lists/real-estate-2026            # all stages
roicards render  lists/real-estate-2026 --only "Russo, Michael"
roicards render  lists/real-estate-2026 --sample 10   # quick visual check
roicards preview lists/real-estate-2026 --person "Kim, Angela" --debug   # draws frame + text boxes
roicards init    lists/energy-2026                 # scaffolds config.yaml + folders
```

Exit code is non-zero when any row is `missing` or `review`, so it's obvious when a list isn't clean.

**Repo layout**

```
roi-card-generator/
  pyproject.toml
  fonts/
  lists/
    real-estate-2026/
  src/roicards/
    cli.py          # typer commands
    config.py       # pydantic models for config.yaml
    data.py         # CSV load + validation
    match.py        # normalize, score, assign
    crop.py         # face detect + crop + cache
    render.py       # Pillow compositing + text fitting
    report.py       # report.csv + report.html
  tests/
    fixtures/       # sample CSV, messy filenames, test faces
```

**Dependencies**

| Package | Purpose |
| --- | --- |
| Pillow | Compositing, masks, text rendering |
| pillow-heif | HEIC headshots from iPhones |
| mediapipe | Face detection |
| opencv-python-headless | Fallback face detection, image ops |
| rapidfuzz | Fuzzy name matching |
| scipy | Optimal file-to-person assignment |
| pandas | CSV handling |
| pydantic + PyYAML | Config validation |
| typer + rich | CLI and progress output |
| jinja2 | report.html |
| pytest | Tests |

## Edge cases, QA and acceptance criteria

**Edge cases to handle**

| Case | Behavior |
| --- | --- |
| Two people share a last name | Both go to `review` unless first name or initial separates them |
| Hyphenated or compound names (Smith-Jones, van der Berg) | Match on each token and on the joined form |
| Nicknames (Bob vs Robert) | Last name carries it; lands in `review`, fixed via overrides.csv |
| Accents (Peña vs pena) | Normalized for matching, kept as typed on the card |
| Suffixes (Jr., III) | Ignored for matching, kept on the card |
| One file shows two people, or a group photo | Largest face used, flagged `multi_face` |
| Logo or non-photo submitted | No face found, flagged `crop_fallback` |
| Tiny or low-res image | Rendered, flagged `low_res` |
| CSV has trailing spaces or smart quotes | Trimmed and normalized on load |
| Duplicate rows in CSV | Error before any render |

**Test plan**

- Unit tests for filename normalization and scoring against a fixture set of 40+ realistic messy filenames.
- Golden-image test: render 3 fixture people and diff against approved PNGs (tolerance for anti-aliasing).
- Text fitting tests with long names and titles (e.g. "Executive Vice President of Commercial Real Estate Development").
- Run the Accounting / Power List mock CSVs already in the importer folder through end to end.

**Acceptance criteria**

- [ ] Side by side with the Canva card, a rendered card is indistinguishable at normal viewing size.
- [ ] On a real list, ≥ 90% of people land in `matched` with zero wrong matches.
- [ ] Every face in a 20-photo sample is fully inside the frame and consistently sized.
- [ ] 230 cards render in under 2 minutes on Tim's laptop (cached crops: under 30 seconds).
- [ ] Output files upload to the Media Library and the importer auto-assigns 100% of them with no manual mapping.
- [ ] A new list is set up with `roicards init`, one background export and a config edit, in under 15 minutes.

## Milestones

Build in this order. Each milestone ends with something usable, so the Real Estate list can go out even if later ones slip.

1. **Pixel match (half a day).** Export the blank background from Canva, install the fonts, hardcode one person, tune frame and text coordinates until the render matches the Canva card side by side. Lock the values into `config.yaml`.
2. **Render from CSV (half a day).** Load people.csv, use headshots that are already named `Last, First`, simple center crop, correct output filenames. Upload 5 to a staging Media Library and confirm the importer auto-assigns them.
3. **Face crop (half a day).** MediaPipe detection, crop rules, cache, fallback flags.
4. **Fuzzy matching (1 day).** Normalization, scoring, assignment, overrides.csv, `--rename`, report.csv.
5. **Review report and polish (half a day).** report.html thumbnail grid, text fitting edge cases, `init` and `--only` commands, tests.
6. **Real Estate run.** Full 230-person list, fix flagged rows, upload, import.

**Future work**

- Port rendering into the importer plugin (PHP Imagick) so one upload makes articles and graphics together.
- Social size variants (1080 x 1080, 1080 x 1350) from the same data.
- A ZIP of headshots straight from ROI-NJ's nomination form or email instead of a folder.
- A small web UI for ROI-NJ staff to run lists without Tim.
