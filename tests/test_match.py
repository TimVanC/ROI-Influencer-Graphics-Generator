from pathlib import Path

import pytest

from roicards.data import Person
from roicards.match import (
    MATCHED_MIN, REVIEW_MIN, load_overrides, match_people, name_parts, normalize_filename, score,
)


def P(first, last, **kw):
    return Person(first_name=first, last_name=last, title="T", company="C", **kw)


# --- FR-1.1 normalization: 40+ realistic messy filenames --------------------

@pytest.mark.parametrize("filename, tokens", [
    ("Russo, Michael.jpg", ["russo", "michael"]),
    ("russo_michael.JPG", ["russo", "michael"]),
    ("Michael Russo Headshot.png", ["michael", "russo"]),
    ("MRusso.jpg", ["mrusso"]),
    ("russo-m.jpeg", ["russo", "m"]),
    ("russo_headshot_FINAL (2).jpg", ["russo"]),
    ("Russo_Michael_2026.heic", ["russo", "michael"]),
    ("Russo2026.jpg", ["russo"]),
    ("IMG_4421.jpg", []),
    ("DSC_0001.jpg", []),
    ("DSC0001 copy.jpg", []),
    ("3f9a2c1e-russo.jpg", ["russo"]),
    ("vanderberg_h_3f9a2c1e.jpg", ["vanderberg", "h"]),
    ("russo-michael-8a7b6c5d4e3f.png", ["russo", "michael"]),
    ("Peña José headshot.jpg", ["pena", "jose"]),
    ("O'Brien_Sean.jpg", ["o", "brien", "sean"]),
    ("Smith-Jones Alexandra.jpg", ["smith", "jones", "alexandra"]),
    ("van der Berg, Hendrik.png", ["van", "der", "berg", "hendrik"]),
    ("Kim.jpg", ["kim"]),
    ("kim_angela_edited_v2.jpg", ["kim", "angela"]),
    ("Angela Kim - photo (1).jpg", ["angela", "kim"]),
    ("Kim Angela HiRes.tif", ["kim", "angela"]),
    ("KIM_ANGELA_PRINT.tiff", ["kim", "angela"]),
    ("angela.kim.jpg", ["angela", "kim"]),
    ("a.kim.jpg", ["a", "kim"]),
    ("Donovan Sarah official portrait.jpg", ["donovan", "sarah"]),
    ("donovan+sarah.jpg", ["donovan", "sarah"]),
    ("Sarah_Donovan_ROI_NJ_2026.jpg", ["sarah", "donovan"]),
    ("sdonovan.jpg", ["sdonovan"]),
    ("Donovan_S.jpg", ["donovan", "s"]),
    ("Bill Mullen.webp", ["bill", "mullen"]),
    ("Mullen, Bill - ROI Influencers Real Estate 2026.png", ["mullen", "bill", "real", "estate"]),
    ("mullen_bill_cropped_small.jpg", ["mullen", "bill"]),
    ("William_Mullen.jpg", ["william", "mullen"]),
    ("Patel James [final].jpg", ["patel", "james"]),
    ("patel.james.v3.jpg", ["patel", "james"]),
    ("JPatel_LinkedIn.jpg", ["jpatel", "linkedin"]),
    ("st_john_mary.jpg", ["st", "john", "mary"]),
    ("StJohn-Mary.jpg", ["stjohn", "mary"]),
    ("Goldsmith John.jpg", ["goldsmith", "john"]),
    ("Abouzied_Sherif.tif", ["abouzied", "sherif"]),
    ("company-logo.png", ["company", "logo"]),
    ("headshot.jpg", []),
    ("photo (3).jpg", []),
    ("2026-11-20 14.02.33.jpg", []),
])
def test_normalize_filename(filename, tokens):
    assert normalize_filename(filename) == tokens


def test_name_parts_compound_and_suffix():
    assert name_parts(P("Hendrik", "van der Berg")) == (["van", "der", "berg", "vanderberg"], ["hendrik"])
    assert name_parts(P("Alexandra", "Smith-Jones")) == (["smith", "jones", "smithjones"], ["alexandra"])
    assert name_parts(P("Robert E.", "Smith Jr."))[0] == ["smith"]
    assert name_parts(P("Robert E.", "Smith Jr."))[1][:2] == ["robert", "bob"]      # no middle initial, nicknames added
    assert "hanson" not in name_parts(P("James E. Hanson", "Hanson II"))[1]         # first name repeating the last
    assert name_parts(P('Robert "Bob"', "Smith"))[1][:2] == ["robert", "bob"]


# --- FR-1.2 scoring ----------------------------------------------------------

def s(first, last, filename, unique=True):
    return score(P(first, last), normalize_filename(filename), unique)


def test_full_name_files_score_high():
    for fn in ["Russo, Michael.jpg", "michael_russo.jpg", "Michael Russo Headshot (1).png", "russo-michael-2026.jpg"]:
        assert s("Michael", "Russo", fn) >= MATCHED_MIN


def test_first_initial_counts_as_partial_first_name():
    assert s("Michael", "Russo", "MRusso.jpg", unique=False) >= MATCHED_MIN
    assert s("Michael", "Russo", "russo_m.jpg", unique=False) >= MATCHED_MIN
    assert s("Angela", "Russo", "MRusso.jpg", unique=False) < MATCHED_MIN


def test_last_name_only_matches_when_unique_reviews_when_shared():
    assert s("Angela", "Kim", "kim.jpg", unique=True) >= MATCHED_MIN
    shared = s("Michael", "Russo", "russo.jpg", unique=False)
    assert REVIEW_MIN <= shared < MATCHED_MIN


def test_accents_and_compound_names():
    assert s("José", "Peña", "pena jose headshot.jpg") >= MATCHED_MIN
    assert s("Hendrik", "van der Berg", "vanderberg_h_3f9a2c1e.jpg", unique=True) >= MATCHED_MIN
    assert s("Hendrik", "van der Berg", "van der berg hendrik.jpg") >= MATCHED_MIN
    assert s("Alexandra", "Smith-Jones", "smithjones_a.jpg", unique=True) >= MATCHED_MIN


def test_unrelated_files_score_low():
    assert s("Michael", "Russo", "company-logo.png") < REVIEW_MIN
    assert s("Michael", "Russo", "IMG_4421.jpg") == 0
    assert s("Michael", "Russo", "Donovan Sarah.jpg") < REVIEW_MIN


# --- FR-1.3 / FR-1.4 assignment and classification --------------------------

def files(tmp_path, names):
    for n in names:
        (tmp_path / n).write_bytes(b"x")
    return [tmp_path / n for n in names], tmp_path


def test_assignment_is_optimal_not_greedy(tmp_path):
    # Greedy would give "russo.jpg" to whichever Russo comes first; Hungarian
    # gives Angela the file that mentions her and leaves the bare one for review.
    fs, folder = files(tmp_path, ["russo.jpg", "ARusso.jpg"])
    people = [P("Michael", "Russo"), P("Angela", "Russo")]
    r = match_people(people, fs, folder)
    assert r.matches[1].file.name == "ARusso.jpg" and r.matches[1].status == "matched"
    assert r.matches[0].file.name == "russo.jpg" and r.matches[0].status == "review"
    assert r.orphans == []


def test_two_smiths_go_to_review(tmp_path):
    fs, folder = files(tmp_path, ["smith.jpg", "smith (1).jpg"])
    r = match_people([P("John", "Smith"), P("Jane", "Smith")], fs, folder)
    assert {m.status for m in r.matches} == {"review"}


def test_missing_and_orphans(tmp_path):
    fs, folder = files(tmp_path, ["kim_angela.jpg", "IMG_1.jpg", "logo.png"])
    r = match_people([P("Angela", "Kim"), P("Sarah", "Donovan")], fs, folder)
    assert r.matches[0].status == "matched"
    assert r.matches[1].status == "missing" and r.matches[1].file is None
    assert [o.name for o in r.orphans] == ["IMG_1.jpg", "logo.png"]


def test_headshot_column_and_overrides_win(tmp_path):
    fs, folder = files(tmp_path, ["a.jpg", "b.jpg", "kim_angela.jpg"])
    people = [P("Angela", "Kim", headshot="a.jpg"), P("Bill", "Mullen")]
    r = match_people(people, fs, folder, overrides={"mullen, bill": "b"})  # stem only is fine
    assert r.matches[0].file.name == "a.jpg" and r.matches[0].source == "headshot-column"
    assert r.matches[1].file.name == "b.jpg" and r.matches[1].source == "overrides"
    assert [o.name for o in r.orphans] == ["kim_angela.jpg"]


def test_override_not_found_is_missing(tmp_path):
    fs, folder = files(tmp_path, ["a.jpg"])
    r = match_people([P("Angela", "Kim", headshot="nope.jpg")], fs, folder)
    assert r.matches[0].status == "missing" and "override_not_found" in r.matches[0].flags


def test_load_overrides(tmp_path):
    p = tmp_path / "overrides.csv"
    p.write_text("LastName,FirstName,Headshot\nSt. John,Mary,mary.jpg\nKim,Angela,\n", encoding="utf-8")
    assert load_overrides(p) == {"st. john, mary": "mary.jpg"}
    assert load_overrides(tmp_path / "missing.csv") == {}


# --- Lessons from the real Real Estate folder ---------------------------------

def test_nicknames_both_directions():
    assert s("Robert", "Goldsmith", "Goldsmith_Bob.tif", unique=True) >= MATCHED_MIN
    assert s("Bob", "Klausner", "klausner_robert_bio.jpeg", unique=True) >= MATCHED_MIN
    assert s('Charles "Chick"', "Atkins", "Chick Atkins Final.jpg", unique=False) >= MATCHED_MIN
    assert s("Zygmunt", "Wilf", "Wilf_Zygi.tif", unique=False) >= MATCHED_MIN


def test_middle_initial_does_not_score_as_first_name():
    # 'Peter O.' must not get credit for the 'o' in 'jon'
    assert s("Peter O.", "Hanson", "Jon Hanson.jpg", unique=False) < MATCHED_MIN - 5
    assert s("Jon F.", "Hanson", "Jon Hanson.jpg", unique=False) >= MATCHED_MIN


def test_last_name_that_is_also_a_first_name(tmp_path):
    # Itay Ron must not claim "Ron Ladell.jpeg" even though 'Ron' is a unique last name
    fs, folder = files(tmp_path, ["Ron Ladell.jpeg", "Itay_Ron.tif"])
    r = match_people([P("Ronald", "Ladell"), P("Itay", "Ron")], fs, folder)
    assert [m.file.name for m in r.matches] == ["Ron Ladell.jpeg", "Itay_Ron.tif"]
    assert {m.status for m in r.matches} == {"matched"}


def test_compound_last_name_is_not_unique_when_a_part_is_shared(tmp_path):
    fs, folder = files(tmp_path, ["Tammy_Smith.jpeg", "Jennifer Phillips Smith.jpeg"])
    r = match_people([P("Tammy", "Smith"), P("Jennifer", "Phillips Smith")], fs, folder)
    assert [m.file.name for m in r.matches] == ["Tammy_Smith.jpeg", "Jennifer Phillips Smith.jpeg"]
    assert {m.status for m in r.matches} == {"matched"}


def test_second_photo_is_flagged_not_stolen(tmp_path):
    # Ras Baraka has two files; Rose Farias has none and must not be given the spare.
    fs, folder = files(tmp_path, ["Ras Baraka.webp", "Baraka_Ras_portrait_SM.tif"])
    (tmp_path / "Baraka_Ras_portrait_SM.tif").write_bytes(b"x" * 100)  # bigger: preferred
    r = match_people([P("Ras", "Baraka"), P("Rose", "Farias")], fs, folder)
    baraka, farias = r.matches
    assert baraka.status == "matched" and baraka.file.name == "Baraka_Ras_portrait_SM.tif"
    assert "multiple_files" in baraka.flags and [a[0].name for a in baraka.alternatives] == ["Ras Baraka.webp"]
    assert farias.status == "missing"
    assert [o.name for o in r.orphans] == ["Ras Baraka.webp"]


def test_same_name_twice_on_the_list_is_ambiguous(tmp_path):
    fs, folder = files(tmp_path, ["Peter Cocoziello.jpeg"])
    r = match_people([P("Peter", "Cocoziello"), P("Peter", "Cocoziello, Jr.")], fs, folder)
    statuses = sorted(m.status for m in r.matches)
    assert statuses == ["missing", "review"]
    assert any("ambiguous_file" in m.flags for m in r.matches)


def test_first_and_last_name_run_together():
    assert s("Carl", "Goldberg", "CarlGoldberg_Web-scaled.webp", unique=False) == 100
    assert s("Carl", "Goldberg", "goldbergcarl.jpg", unique=False) == 100
