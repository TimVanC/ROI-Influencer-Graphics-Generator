import pytest

from roicards.data import load_people


def write(tmp_path, text):
    p = tmp_path / "people.csv"
    p.write_text(text, encoding="utf-8")
    return p


def test_loads_importer_style_csv(tmp_path):
    p = write(tmp_path, 'FirstName,LastName,FullName,Title,Company,WriteUp,ImageFileName\n'
                        'Michael,Russo,Michael Russo,CEO,TechNova,"long, text","Russo, Michael - X.png"\n')
    people = load_people(p)
    assert len(people) == 1
    m = people[0]
    assert (m.first_name, m.last_name, m.title, m.company) == ("Michael", "Russo", "CEO", "TechNova")
    assert m.image_file_name == "Russo, Michael - X.png"
    assert m.key == "Russo, Michael" and m.display_name == "Michael Russo"


def test_lowercase_headers_and_position_alias(tmp_path):
    p = write(tmp_path, "firstname,lastname,fullname,position,company,writeup\nBill,Mullen,Bill Mullen,CEO,AFG,x\n")
    assert load_people(p)[0].title == "CEO"


def test_trims_whitespace_and_smart_quotes_and_bom(tmp_path):
    p = write(tmp_path, "﻿FirstName,LastName,Title,Company\n  Sean ,O’Brien,  CEO  ,“Acme” Inc\n")
    s = load_people(p)[0]
    assert (s.first_name, s.last_name, s.title, s.company) == ("Sean", "O'Brien", "CEO", '"Acme" Inc')


def test_names_are_not_title_cased(tmp_path):
    p = write(tmp_path, "FirstName,LastName,Title,Company\nHendrik,van der Berg,CEO,VDB\nRon,McDonald,CEO,M\n")
    assert [x.last_name for x in load_people(p)] == ["van der Berg", "McDonald"]


def test_blank_lines_skipped(tmp_path):
    p = write(tmp_path, "FirstName,LastName,Title,Company\nA,B,C,D\n,,,\n\n")
    assert len(load_people(p)) == 1


def test_missing_required_column(tmp_path):
    p = write(tmp_path, "FirstName,LastName,Company\nA,B,C\n")
    with pytest.raises(ValueError, match="Title"):
        load_people(p)


def test_empty_name_is_an_error(tmp_path):
    p = write(tmp_path, "FirstName,LastName,Title,Company\n,B,C,D\n")
    with pytest.raises(ValueError, match="row 2: empty first or last name"):
        load_people(p)


def test_duplicate_people_error(tmp_path):
    p = write(tmp_path, "FirstName,LastName,Title,Company\nA,B,C,D\nE,F,G,H\na,b,X,Y\n")
    with pytest.raises(ValueError, match="duplicate people: B, A \\(rows 2 and 4\\)"):
        load_people(p)


def test_windows_1252_csv_with_real_headers(tmp_path):
    p = tmp_path / "people.csv"
    p.write_bytes("Last Name,First Name,Position,Company,,,,\nO’Toole,Kevin,Chairman,Port Authority,,,,\n,,,,,,,\n".encode("cp1252"))
    k = load_people(p)[0]
    assert (k.last_name, k.first_name, k.title, k.company) == ("O'Toole", "Kevin", "Chairman", "Port Authority")


def test_missing_title_is_flagged_not_fatal(tmp_path):
    p = write(tmp_path, "FirstName,LastName,Title,Company\nA,B,,D\n")
    assert load_people(p)[0].flags == ["missing_title"]
