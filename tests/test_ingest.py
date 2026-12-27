"""Tests for loading the four files. All data is made up."""

import pytest

from clinic.errors import InputError
from clinic.ingest import load
from clinic.sample_data import write_sample


def test_loads_every_row(con, make_sample):
    assert load(con, make_sample())["patients"] == 44


def test_row_numbers_match_file_lines(con, make_sample):
    load(con, make_sample())
    assert con.sql("SELECT min(row_no), max(row_no) FROM raw_patients").fetchall()[0] == (2, 45)


def test_short_row_is_logged_and_later_rows_keep_their_line(con, make_sample):
    folder = make_sample()
    path = folder / "conditions.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines.insert(2, "2010-01-01,,SECRET")               # becomes line 3
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    load(con, folder)
    assert con.sql("SELECT row_no, rule, action FROM row_log").fetchall() == [(3, "wrong_column_count", "rejected")]
    assert con.sql("SELECT max(row_no) FROM raw_conditions").fetchall()[0][0] == len(lines)
    assert "SECRET" not in str(con.sql("SELECT * FROM row_log").fetchall())


def test_several_broken_rows_are_each_logged_once(con, make_sample):
    folder = make_sample()
    path = folder / "conditions.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines.insert(1, "2010-01-01,,SECRET")               # becomes line 2
    lines.insert(2, "a,b,c,d,e,f,g,h,i")                # becomes line 3, with several extra columns
    lines.insert(9, "SECRET")                           # becomes line 10
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    load(con, folder)
    logged = [row[0] for row in con.sql("SELECT row_no FROM row_log ORDER BY row_no").fetchall()]
    loaded = [row[0] for row in con.sql("SELECT row_no FROM raw_conditions ORDER BY row_no").fetchall()]
    assert logged == [2, 3, 10]
    assert loaded == [4, 5, 6, 7, 8, 9, *range(11, len(lines) + 1)]
    assert con.sql("SELECT rows_in FROM file_counts WHERE file = 'conditions'").fetchall()[0][0] == len(lines) - 1


def test_text_of_broken_rows_is_not_kept(con, make_sample):
    folder = make_sample()
    path = folder / "conditions.csv"
    path.write_bytes(path.read_bytes() + b"2010-01-01,,SECRET\n")
    load(con, folder)
    tables = [row[0] for row in con.sql("SELECT table_name FROM duckdb_tables()").fetchall()]
    assert not [name for name in tables if "reject" in name]


def test_row_with_unreadable_characters_is_rejected(con, make_sample):
    folder = make_sample()
    path = folder / "patients.csv"
    path.write_bytes(path.read_bytes().replace(b"Testfirst1,", b"Testfirst\xe9,", 1))
    assert load(con, folder)["patients"] == 43
    assert con.sql("SELECT row_no, rule, action FROM row_log").fetchall() == [(2, "unreadable_row", "rejected")]


def edit_line(path, line_no, old, new):
    """Replace some text on one line of a file."""
    lines = path.read_text(encoding="utf-8").splitlines()
    assert old in lines[line_no - 1]
    lines[line_no - 1] = lines[line_no - 1].replace(old, new)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_unclosed_quote_stops_the_load(con, make_sample):
    folder = make_sample()
    edit_line(folder / "conditions.csv", 10, "Diabetes", '"Diabetes')
    with pytest.raises(InputError, match="conditions.csv"):
        load(con, folder)


def test_quote_closed_on_a_later_line_stops_the_load(con, make_sample):
    folder = make_sample()
    edit_line(folder / "conditions.csv", 10, "Diabetes", '"Diabetes')
    edit_line(folder / "conditions.csv", 15, "Diabetes", 'Diabetes"')
    with pytest.raises(InputError, match="conditions.csv.* 5 rows"):       # lines 11 to 15 were swallowed
        load(con, folder)


def test_blank_line_is_skipped_and_later_rows_keep_their_line(con, make_sample):
    folder = make_sample()
    path = folder / "conditions.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines.insert(4, "")                                 # becomes line 5
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert load(con, folder)["conditions"] == 43
    loaded = [row[0] for row in con.sql("SELECT row_no FROM raw_conditions ORDER BY row_no").fetchall()]
    assert loaded == [2, 3, 4, *range(6, 46)]
    assert con.sql("SELECT rows_in FROM file_counts WHERE file = 'conditions'").fetchall() == [(43,)]
    assert con.sql("SELECT * FROM row_log").fetchall() == []


def test_mixed_line_endings_stop_the_load(con, make_sample):
    folder = make_sample()
    path = folder / "conditions.csv"
    lines = path.read_bytes().split(b"\n")
    lines[9] += b"\r"
    path.write_bytes(b"\n".join(lines))
    with pytest.raises(InputError, match="conditions.csv.*line ending"):
        load(con, folder)


def test_last_line_needs_no_ending(con, make_sample):
    folder = make_sample()
    path = folder / "conditions.csv"
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    assert load(con, folder)["conditions"] == 43


def test_missing_file_is_named(con, make_sample):
    folder = make_sample()
    (folder / "medications.csv").unlink()
    with pytest.raises(InputError, match="medications.csv"):
        load(con, folder)


def test_nested_folder_is_named(con, make_sample):
    folder = make_sample()
    with pytest.raises(InputError, match="data"):       # tells the user to use .../data
        load(con, folder.parent)


def test_missing_column(con, make_sample):
    folder = make_sample()
    path = folder / "patients.csv"
    path.write_text(path.read_text(encoding="utf-8").replace("BIRTHDATE", "DOB", 1), encoding="utf-8")
    with pytest.raises(InputError, match="patients.csv.*BIRTHDATE"):
        load(con, folder)


def test_excel_style_file(con, make_sample):
    folder = make_sample()
    path = folder / "patients.csv"
    text = path.read_text(encoding="utf-8")
    path.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode())
    assert load(con, folder)["patients"] == 44


def test_folder_with_space_and_apostrophe(con, tmp_path):
    folder = tmp_path / "Ved's data"
    write_sample(folder)
    assert load(con, folder)["patients"] == 44
