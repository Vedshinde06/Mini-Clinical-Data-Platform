"""Tests for the drug name rules. All data is made up."""

from datetime import date
from pathlib import Path

import pytest

from clinic.drugs import clean_drug_name, normalize_drugs, read_brands, read_ingredients
from clinic.ingest import load
from clinic.sample_data import medication
from clinic.validate import validate

CONFIG = Path(__file__).parent.parent / "config"


@pytest.fixture(scope="module")
def brands():
    """The brand list from config/."""
    return read_brands(CONFIG)


@pytest.fixture
def prepared(con, make_sample):
    """A function that runs every step up to the drug names on the sample plus extra rows."""

    def run(extra):
        load(con, make_sample(extra))
        validate(con, date(2026, 12, 27))
        normalize_drugs(con, CONFIG)

    return run


@pytest.mark.parametrize("raw, expected", [
    ("24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet", ["metformin"]),
    ("Glipizide 2.5 MG / metFORMIN hydrochloride 500 MG Oral Tablet", ["glipizide", "metformin"]),
    ("amLODIPine 2.5 MG Oral Tablet", ["amlodipine"]),
    ("Amlodipine 5 MG Oral Tablet", ["amlodipine"]),
    ("PACLitaxel 100 MG Injection", ["paclitaxel"]),
    ("Yaz 28 Day Pack", ["drospirenone", "ethinyl estradiol"]),
    ("Mirena 52 MG Intrauterine System", ["levonorgestrel"]),
    ("Carbamazepine[Tegretol]", ["carbamazepine"]),
    ("Acetaminophen/Hydrocodone", ["acetaminophen", "hydrocodone"]),
    ("Vitamin B 12 5 MG/ML Injectable Solution", ["vitamin b12"]),
    ("Penicillin V Potassium 500 MG Oral Tablet", ["penicillin v"]),
    ("NDA020503 200 ACTUAT Albuterol 0.09 MG/ACTUAT Metered Dose Inhaler", ["albuterol"]),
    ("60 ACTUAT Fluticasone propionate 0.25 MG/ACTUAT / salmeterol 0.05 MG/ACTUAT Dry Powder Inhaler",
     ["fluticasone", "salmeterol"]),
    ("insulin human  isophane 70 UNT/ML / Regular Insulin  Human 30 UNT/ML Injectable Suspension [Humulin]",
     ["insulin isophane", "insulin regular"]),
    # Added to the plan's cases
    ("24hr nicotine transdermal patch", ["nicotine"]),
    ("NDA020800 0.3 ML Epinephrine 1 MG/ML Auto-Injector", ["epinephrine"]),
    ("Estrostep Fe 28 Day Pack", ["norethindrone", "ethinyl estradiol", "ferrous fumarate"]),
    ("Yazmin 28 Day Pack", ["yazmin"]),                             # not the brand Yaz: whole words only
    ("Metformin 500 MG / Metformin 850 MG Oral Tablet", ["metformin"]),
    ("500 MG Oral Tablet", []),
])
def test_clean_drug_name(brands, raw, expected):
    assert clean_drug_name(raw, brands) == expected


def test_unknown_name_is_kept_and_flagged(con, prepared):
    prepared({"medications": [medication(1, DESCRIPTION="Newdrugol 5 MG Oral Tablet")]})
    assert con.execute("SELECT rule, action FROM row_log").fetchall() == [("drug_not_recognised", "flagged")]
    assert con.execute("SELECT count(*) FROM med_ingredients WHERE ingredient = 'newdrugol'").fetchall() == [(1,)]


@pytest.mark.parametrize("raw, stored, flagged", [
    ("Metformin HCl 500 MG Oral Tablet", ["metformin"], False),
    ("metformin hydrochloride 500 MG Film Coated Tablet", ["metformin"], False),
    ("Osmotic 24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet", ["metformin"], False),
    ("Glucophage 500 MG Oral Tablet", ["metformin"], False),
    ("Metformin/Glipizide 500 MG Oral Tablet", ["glipizide", "metformin"], True),               # glipizide is not listed
    ("Metformin/ 500 MG Oral Tablet", ["metformin"], True),
    ("Compounded metformin blend 500 MG", ["metformin"], True),                                 # unknown words
    ("Compounded ethinyl estradiol blend", ["ethinyl estradiol"], True),                        # not estradiol as well
    ("Metforminol 500 MG Oral Tablet", ["metforminol"], True),                                  # another word
])
def test_known_ingredient_in_an_unknown_name_counts(con, prepared, raw, stored, flagged):
    prepared({"medications": [medication(1, DESCRIPTION=raw, REASONCODE="new name")]})
    rows = con.execute("""
        SELECT ingredient FROM norm_medications JOIN med_ingredients USING (row_no)
        WHERE REASONCODE = 'new name' ORDER BY ingredient
    """).fetchall()
    assert [ingredient for (ingredient,) in rows] == stored
    assert con.execute("SELECT count(*) > 0 FROM row_log").fetchall() == [(flagged,)]


def test_row_without_a_drug_name_is_kept_and_flagged(con, prepared):
    prepared({"medications": [medication(1, DESCRIPTION="", REASONCODE="blank name")]})
    names = con.execute("SELECT drug_name FROM norm_medications WHERE REASONCODE = 'blank name'").fetchall()
    assert names == [(None,)]
    assert con.execute("SELECT rule, action FROM row_log").fetchall() == [("drug_not_recognised", "flagged")]


def test_combination_is_stored_once_per_ingredient(con, prepared):
    prepared({"medications": [medication(1, REASONCODE="combination",
                                         DESCRIPTION="Glipizide 2.5 MG / metFORMIN hydrochloride 500 MG Oral Tablet")]})
    rows = con.execute("""
        SELECT drug_name, ingredient FROM norm_medications JOIN med_ingredients USING (row_no)
        WHERE REASONCODE = 'combination' ORDER BY ingredient
    """).fetchall()
    assert rows == [("glipizide + metformin", "glipizide"), ("glipizide + metformin", "metformin")]


def test_cleaned_names_are_counted(con, prepared):
    prepared({"medications": [medication(1, DESCRIPTION="metformin")]})        # this one is already clean
    counts = con.execute("SELECT action, rows FROM bulk_counts WHERE rule = 'drug_name_cleaned'").fetchall()
    assert counts == [("repaired", 43)]


def test_file_without_prescriptions(con, make_sample):
    folder = make_sample()
    path = folder / "medications.csv"
    path.write_text(path.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
    load(con, folder)
    validate(con, date(2026, 12, 27))
    normalize_drugs(con, CONFIG)
    assert con.execute("SELECT count(*) FROM norm_medications").fetchall() == [(0,)]


def test_every_brand_leads_to_a_listed_ingredient(brands):
    assert {name for _, names in brands for name in names} <= read_ingredients(CONFIG)
