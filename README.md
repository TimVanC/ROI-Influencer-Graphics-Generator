# roi-card-generator

Renders ROI-NJ influencer cards from one CSV and a folder of headshots, named
exactly the way the ROI Influencer Importer plugin expects
(`{LastName}, {FirstName} - {Image Label}.png`, or `ImageFileName` when set).
Replaces the manual Canva Bulk Create step. Full spec: [PRD.md](PRD.md).

**Status: milestone 1 (pixel match).** Only `roicards preview` exists so far.

## Setup (Windows)

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync
uv run roicards --help
```

If `uv` isn't on your PATH, `py -m uv sync` / `py -m uv run roicards ...` works too.

## Inputs for milestone 1

| File | Where | Notes |
| --- | --- | --- |
| Fonts | `fonts/` (committed) | `MontserratClassic-Bold.ttf` = Montserrat v6.002 Bold, which matches Canva's "Montserrat Classic"; `Montserrat-Medium.ttf` = v7.222. Both SIL OFL, see `fonts/OFL.txt`. |
| Background | `lists/real-estate-2026/background.png` | Canva card with the photo frame and per-person text deleted. Export at **2x** (1536 x 1000) so it matches the render scale. |
| Headshot | `lists/real-estate-2026/headshots/` | Any one photo. Headshots are git-ignored. |
| Canva card | `lists/real-estate-2026/reference/` | Finished Canva card for `--compare`. Background and reference art are git-ignored (public repo). |

## Tuning the layout

```powershell
uv run roicards preview lists/real-estate-2026 --debug
uv run roicards preview lists/real-estate-2026 --name "Angela Kim" --title "Executive Vice President" --company "Kim Realty Partners" --compare "path\to\canva card.png"
```

- `output/preview.png` is the render. With `--debug` it gets a 50 px grid, the
  photo frame (red), text boxes (yellow), baselines (magenta), the right-edge
  anchor and the max-width bound (cyan). Labels are in 1x card coordinates,
  the same numbers as `config.yaml`.
- `--compare` writes `output/preview_compare.png`: Canva | render | 50% blend |
  difference x4. Use the same name/title/company text as the Canva card. In
  the blend, ghosting means misalignment; in the difference, black means match.
- Edit `config.yaml`, re-run, repeat. Text `y` values are **baselines**.

## Layout

```
fonts/                      # TTF/OTF files
lists/<list>/config.yaml    # everything list-specific
src/roicards/
  cli.py      # typer commands
  config.py   # pydantic models for config.yaml
  data.py     # people data (CSV loading: milestone 2)
  crop.py     # image loading + crop (face detection: milestone 3)
  match.py    # fuzzy matching (milestone 4)
  render.py   # Pillow compositing, text fitting, output filename
  report.py   # report.csv / report.html (milestones 4-5)
tests/
```
