"""Turns prescription names such as "amLODIPine 2.5 MG Oral Tablet" into generic ingredients."""

import csv
import re
from pathlib import Path

import duckdb

from clinic import rowlog

BRACKETS = re.compile(r"\[.*?\]")                         # [Humulin]
NDA_NUMBER = re.compile(r"\bnda\d+\b")                    # nda020503
STRENGTH = re.compile(r"\b\d+(\.\d+)?\s*(mg|ml|unt|actuat|hr|day)(/(ml|actuat|hr))?\b")      # 0.09 mg/actuat, 24 hr

SALT_WORDS = {
    "acetate", "bitartrate", "hcl", "hydrobromide", "hydrochloride", "maleate", "monohydrate", "potassium",
    "propionate", "sodium", "succinate", "sulfate",
    "hydrocholoride",                                     # spelled this way in the source data
}
FORM_WORDS = {
    "abuse-deterrent", "auto-injector", "capsule", "chewable", "coated", "cream", "delayed", "disintegrating", "dose",
    "drug", "dry", "er", "extended", "film", "implant", "inhalant", "inhalation", "inhaler", "injectable",
    "injection", "injector", "intrauterine", "metered", "modified", "mucosal", "oral", "osmotic", "pack", "patch",
    "pen", "powder", "prefilled", "release", "solution", "spray", "suspension", "syringe", "system", "tablet",
    "topical", "transdermal",
}


def read_brands(config_dir: Path) -> list[tuple[str, list[str]]]:
    """Return each brand or awkward name with its ingredients."""
    with (config_dir / "drug_brands.csv").open(encoding="utf-8", newline="") as handle:
        return [(row["match"], row["ingredients"].split(" + ")) for row in csv.DictReader(handle)]


def read_ingredients(config_dir: Path) -> set[str]:
    """Return the ingredient names we know."""
    return set((config_dir / "ingredients.txt").read_text(encoding="utf-8").splitlines())


def clean_part(part: str, brands: list[tuple[str, list[str]]]) -> list[str]:
    """Return the ingredients of one part of a name: from the brand list, or what is left without strength and form."""
    for match, ingredients in brands:
        if re.search(rf"\b{re.escape(match)}\b", part):
            return ingredients
    for pattern in (BRACKETS, NDA_NUMBER, STRENGTH):
        part = pattern.sub(" ", part)
    words = [word for word in part.split() if word not in SALT_WORDS and word not in FORM_WORDS]
    return [" ".join(words)] if words else []


def clean_drug_name(raw: str, brands: list[tuple[str, list[str]]]) -> list[str]:
    """Return the ingredients of a prescription name, each once and in the order written."""
    name = " ".join(raw.lower().split())
    found = [ingredient for part in name.split(" / ") for ingredient in clean_part(part, brands)]
    return list(dict.fromkeys(found))


def known_inside(name: str, known: set[str]) -> list[str]:
    """Return the known ingredients that stand in an unknown name as whole words. A part without any stays as it is."""
    found = []
    for part in filter(str.strip, name.split("/")):
        inside = [each for each in known if re.search(rf"\b{re.escape(each)}\b", part)]
        longest = [each for each in inside if not any(each != other and each in other for other in inside)]
        found += sorted(longest) or [part.strip()]
    return found


def save_drug_names(con: duckdb.DuckDBPyConnection, config_dir: Path) -> None:
    """Create drug_names: each distinct raw name once, with its ingredients and whether we know them all."""
    brands, known = read_brands(config_dir), read_ingredients(config_dir)
    con.execute("CREATE OR REPLACE TEMP TABLE drug_names (raw_name VARCHAR, ingredients VARCHAR[], recognised BOOLEAN)")
    raw_names = con.execute(
        "SELECT DISTINCT DESCRIPTION FROM valid_medications WHERE DESCRIPTION IS NOT NULL").fetchall()
    rows = []
    for (raw,) in raw_names:
        ingredients = clean_drug_name(raw, brands)
        recognised = bool(ingredients) and known.issuperset(ingredients)
        parts = [part for name in ingredients for part in ([name] if name in known else known_inside(name, known))]
        rows.append((raw, list(dict.fromkeys(parts)), recognised))
    if rows:
        con.executemany("INSERT INTO drug_names VALUES (?, ?, ?)", rows)


def normalize_drugs(con: duckdb.DuckDBPyConnection, config_dir: Path) -> None:
    """Create norm_medications, with a generic drug_name, and med_ingredients, with one row per ingredient."""
    save_drug_names(con, config_dir)
    con.execute("""
        CREATE OR REPLACE TABLE norm_medications AS
        SELECT valid_medications.*, nullif(array_to_string(ingredients, ' + '), '') AS drug_name
        FROM valid_medications LEFT JOIN drug_names ON raw_name = DESCRIPTION
    """)
    con.execute("""
        CREATE OR REPLACE TABLE med_ingredients AS
        SELECT row_no, unnest(ingredients) AS ingredient
        FROM valid_medications JOIN drug_names ON raw_name = DESCRIPTION
    """)
    rowlog.record(con, "medications", "drug_not_recognised", "DESCRIPTION", "flagged", """
        SELECT row_no FROM valid_medications LEFT JOIN drug_names ON raw_name = DESCRIPTION
        WHERE recognised IS NOT TRUE
    """)
    con.execute("""
        INSERT INTO bulk_counts
        SELECT 'medications', 'drug_name_cleaned', 'repaired', count(*)
        FROM norm_medications WHERE drug_name <> DESCRIPTION
        HAVING count(*) > 0
    """)
    con.execute("DROP TABLE drug_names")
