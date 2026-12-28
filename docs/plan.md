# Mini Clinical Data Platform Implementation Plan

**Goal:** One command turns four raw patient CSVs into a clean, private database that answers count-only research questions safely.

**Architecture:** The four files are loaded into a temporary DuckDB database, checked, cleaned and stripped of identity. A release folder is published only if every check passes. All questions, from the command line or the API, go through one `Gate` that refuses unsafe answers.

**Tech Stack:** Python 3.11+, DuckDB 2.0.1, FastAPI, pydantic, SQLite (built in), pytest.

**Spec:** `docs/design.md`

## Global Constraints

- No patient ID and no expected answer may appear in code, config or tests that touch the supplied data. Numbers in tests refer only to made-up sample data.
- Never print, log or store a raw row, a real ID or a raw database error message. DuckDB errors and its `csv_line` column both quote raw data.
- Counts under 10, including zero, get exactly: `Refused: this answer could reveal a small group.`
- Dates are the calendar dates as written. No timezone conversion.
- No CSV is committed except those in `config/`. Tests generate their data.
- The test suite uses only sample data and finishes in under a minute. Run it with `python -m pytest -q`.
- Default paths for `config/`, `questions/` and `secrets/` come from the project folder, not the current folder.
- Each task ends with a commit. Push only when the repo owner says so. Only code pushed by 28 Dec, 7:00 PM IST counts.

## Review Focus

1. `--data` points at the outer unzipped folder, which holds a second folder with the same name: say which subfolder to use. (Task 1)
2. The files were re-saved in Excel (byte-order mark, Windows line endings): they load normally. Dates turned into `07-04-1957` are rejected, never guessed. (Tasks 1 and 2)
3. The data folder path contains a space or an apostrophe: it works. (Task 1)
4. A lab value is `NaN`, `inf` or `>14`: it is rejected. DuckDB treats NaN as larger than every number, so it would otherwise count as above 5.7. (Task 3)
5. `run` is repeated while the API is still open on Windows: a clear message appears and the old release stays intact. (Task 8)

## File Map

| File | Responsibility |
|---|---|
| `clinic/errors.py` | `InputError`, whose message is always safe to print |
| `clinic/rowlog.py` | Records rejected, removed, repaired and flagged rows |
| `clinic/sample_data.py` | Writes the made-up dataset used by tests and the demo |
| `clinic/ingest.py` | CSV files to raw tables |
| `clinic/validate.py` | Dates, blanks, repeats, unknown patients |
| `clinic/units.py`, `clinic/drugs.py` | Normalization (the design's `normalize`, split in two) |
| `clinic/privacy.py` | Fake IDs, date shift, release tables |
| `clinic/query.py` | Question model and matching patients |
| `clinic/guard.py` | `Gate`: the only way to get an answer |
| `clinic/check.py` | Checks and leak scan |
| `clinic/pipeline.py`, `clinic/report.py` | Runs the steps, publishes, writes the report |
| `clinic/verify.py` | Independent recalculation in plain Python |
| `clinic/api.py`, `clinic/cli.py`, `clinic/__main__.py` | Entry points |
| `clinic/break_demo.py` | The bad input demo |

---

### Task 1: Setup, sample data and ingestion

**Files:**
- Create: `.gitignore`, `requirements.txt`, `clinic/__init__.py`, `clinic/errors.py`, `clinic/rowlog.py`, `clinic/sample_data.py`, `clinic/ingest.py`
- Test: `tests/conftest.py`, `tests/test_ingest.py`

**Interfaces:**
- Produces:
  - `class InputError(Exception)`
  - `rowlog.create(con) -> None` makes `row_log(file, row_no, rule, field, action, detail)`, `bulk_counts(file, rule, action, rows)` and `file_counts(file, rows_in)`
  - `rowlog.record(con, file: str, rule: str, field: str, action: str, rows_sql: str, detail: str = "") -> int`, where `rows_sql` selects `row_no`. `action` is `rejected`, `removed`, `repaired` or `flagged`
  - `ingest.load(con, data_dir: Path) -> dict[str, int]` makes `raw_patients`, `raw_conditions`, `raw_medications`, `raw_observations`: the original column names, all text, trimmed, blank stored as NULL, plus `row_no` (line in the file, header is line 1)
  - `sample_data.write_sample(folder: Path, extra: dict[str, list[dict]] | None = None, counted: int = 20) -> None`
  - `sample_data.patient_id(n: int) -> str` and row builders `patient(n, **cols)`, `condition(n, **cols)`, `medication(n, **cols)`, `lab(n, **cols)`, each returning a dict with every column of its file

**Sample data.** Fixed and made up, with names like `Testname17`. All patients are adults unless stated. "Later" means HbA1c 7.0 five months after the first metformin.

| Patients | Group | Counts towards the answer |
|---|---|---|
| 1-20 (`counted`) | Diabetes, metformin, later HbA1c | yes |
| 21 | Same, and turned 18 on the day metformin started | yes |
| 22 | Same, but aged 10 at the start | no |
| 23 | Metformin and later HbA1c, no diabetes | no |
| 24-26 | Diabetes, metformin, later HbA1c of exactly 5.7 | no |
| 27 | HbA1c 8.0 later on the same day only | no |
| 28 | HbA1c 8.0 before metformin only | no |
| 29-43 | Diagnosis `Hypertension` (59621000), blood pressure labs, amlodipine in two spellings. Patient 29 was born in 1915. | no |
| 44 | One rare diagnosis, code `999999` | no |

If `counted` is below 20, the rest of patients 1-20 have diabetes only. So the sample has 44 patients and its answer is **21**. Two patients have race `native` and two have `other`; the rest are `white`.

- [ ] **Step 1: Create `.gitignore` and `requirements.txt`**

`.gitignore`:
```
coherent-clinical-data-csv/
*.csv
!config/*.csv
*.zip
*.pdf
*.docx
out/
secrets/
*.duckdb
*.sqlite
.venv/
__pycache__/
.pytest_cache/
```
`requirements.txt`: `duckdb==2.0.1`, `numpy` (DuckDB needs it for Python functions), `fastapi==0.136.1`, `uvicorn==0.46.0`, `pydantic==2.11.9`, `httpx==0.28.1`, `pytest==8.3.5`.

Then run `git status --short` and confirm that no data file, PDF or resume is listed.

- [ ] **Step 2: Create the environment**

Run: `python -m venv .venv`, then `.venv\Scripts\python -m pip install -r requirements.txt`
Expected: finishes without errors. Use this Python for every later command.

- [ ] **Step 3: Write `clinic/sample_data.py` and the fixtures**

`tests/conftest.py` provides `con` (in-memory DuckDB) and `make_sample(extra=None, counted=20) -> Path`, which writes to `tmp_path / "data"`.

- [ ] **Step 4: Write the failing tests**

```python
def test_loads_every_row(con, make_sample):
    assert load(con, make_sample())["patients"] == 44

def test_row_numbers_match_file_lines(con, make_sample):
    load(con, make_sample())
    assert con.sql("SELECT min(row_no), max(row_no) FROM raw_patients").fetchone() == (2, 45)

def test_short_row_is_logged_and_later_rows_keep_their_line(con, make_sample):
    folder = make_sample()
    path = folder / "conditions.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines.insert(2, "2010-01-01,,SECRET")               # becomes line 3
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    load(con, folder)
    assert con.sql("SELECT row_no, rule, action FROM row_log").fetchall() == [(3, "wrong_column_count", "rejected")]
    assert con.sql("SELECT max(row_no) FROM raw_conditions").fetchone()[0] == len(lines)
    assert "SECRET" not in str(con.sql("SELECT * FROM row_log").fetchall())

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
```

- [ ] **Step 5: Run them and see them fail**

Run: `python -m pytest tests/test_ingest.py -q`. Expected: import errors.

- [ ] **Step 6: Implement `rowlog.py` and `ingest.py`**

Read the header with Python's `csv` first, then call `read_csv` with explicit `columns` (all VARCHAR), `delim`, `quote`, `header=true`, `auto_detect=false` and `store_rejects=true`, so a broken row cannot change how the file is understood. From `reject_errors`, use only distinct `line` values, since one row can have several errors. Load only the expected columns; ignore extras. A missing file raises `InputError` naming the file.

DuckDB skips broken rows, so plain numbering drifts after one. Correct it:
```
bad lines b1 < b2 < ...  (header is line 1)
good row number g (1, 2, 3 ...) sits at line  g + 1 + count(i where b_i - 1 - i < g)
```
`load` also fills `file_counts` with good plus broken rows.

- [ ] **Step 7: Run the tests.** Expected: 7 passed.

- [ ] **Step 8: Commit** with `feat: load the four files with exact line numbers`

---

### Task 2: Validation

**Files:** Create `clinic/validate.py`. Test: `tests/test_validate.py`

**Interfaces:**
- Consumes: the raw tables, `rowlog.record`
- Produces: `validate(con, today: date) -> None` makes `valid_patients`, `valid_conditions`, `valid_medications`, `valid_observations`. They have the raw columns, with date columns as `DATE`. The three event tables also have `after_death BOOLEAN`.

**Rules, in this order.** A row is logged under the first rule it breaks.

| Rule | Applies to | Action |
|---|---|---|
| `exact_repeat` | Every column identical; keep the lowest `row_no` | removed |
| `blank_required` | `Id`; `PATIENT`, `CODE`, `START` or `DATE` | rejected |
| `conflicting_patient` | Same `Id`, different details; keep the first | rejected |
| `bad_date` | `START` or `DATE` is not a real date in `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM:SSZ` | rejected |
| `future_date` | `START` or `DATE` is after `today` | rejected |
| `unknown_patient` | `PATIENT` is not in `valid_patients` | rejected |
| `before_birth` | Event is before the birth date | rejected |
| `bad_birth_date` | Not a real date, before 1900, or after `today`; blank it | repaired |
| `bad_death_date` | Not a real date, or after `today`; blank it | repaired |
| `death_before_birth` | Blank both dates | repaired |
| `bad_stop_date`, `stop_before_start` | Blank `STOP` | repaired |
| `after_death` | Event is later than the death date | flagged |

- [ ] **Step 1: Write the failing tests**

`outcome(extra)` loads a sample with the extra rows, runs `validate(con, date(2026, 12, 27))`, and returns the `(rule, action)` pairs from `row_log`.

```python
@pytest.mark.parametrize("file, row, expected", [
    ("observations", lab(1, DATE="2021-02-30T10:00:00Z"), ("bad_date", "rejected")),
    ("observations", lab(1, DATE="07-04-2015"),           ("bad_date", "rejected")),
    ("observations", lab(1, DATE="2090-01-01T10:00:00Z"), ("future_date", "rejected")),
    ("observations", lab(1, DATE="1901-01-01T10:00:00Z"), ("before_birth", "rejected")),
    ("medications",  medication(1, PATIENT="nobody"),     ("unknown_patient", "rejected")),
    ("medications",  medication(1, START=""),             ("blank_required", "rejected")),
    ("medications",  medication(1, START="2010-05-02T09:00:00Z", STOP="2010-05-01T09:00:00Z"),
                                                          ("stop_before_start", "repaired")),
    ("patients",     patient(1, LAST="Other9"),           ("conflicting_patient", "rejected")),
    ("patients",     patient(99, BIRTHDATE="2090-01-01"), ("bad_birth_date", "repaired")),
])
def test_rule(outcome, file, row, expected):
    assert outcome({file: [row]}) == [expected]

def test_clean_sample_logs_nothing(outcome):
    assert outcome(None) == []

def test_repeat_keeps_one(con, outcome):
    row = lab(1, DATE="2012-03-04T10:00:00Z", VALUE="6.1")
    assert outcome({"observations": [row, row]}) == [("exact_repeat", "removed")]

def test_same_time_different_value_keeps_both(outcome):
    a = lab(1, DATE="2012-03-04T10:00:00Z", VALUE="6.1")
    assert outcome({"observations": [a, {**a, "VALUE": "6.2"}]}) == []

def test_event_after_death_is_kept(con, outcome):
    extra = {"patients": [patient(99, DEATHDATE="2015-01-01")],
             "observations": [lab(99, DATE="2015-01-08T10:00:00Z")]}
    assert outcome(extra) == [("after_death", "flagged")]
    assert con.sql("SELECT count(*) FROM valid_observations WHERE after_death").fetchone()[0] == 1
```

- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement `validate`.** Compute one `CASE` per file that returns the first broken rejection rule, then split rows on it. Add the number of timestamps turned into dates to `bulk_counts` as `timestamp_to_date`, repaired.
- [ ] **Step 4: Run the tests.** Expected: all pass.
- [ ] **Step 5: Commit** with `feat: validate dates, repeats, blanks and unknown patients`

---

### Task 3: Units

**Files:** Create `clinic/units.py`, `config/units.csv`, `config/unit_conversions.csv`. Test: `tests/test_units.py`

**Interfaces:**
- Consumes: `valid_observations`
- Produces: `normalize_labs(con, config_dir: Path) -> None` makes `norm_labs(row_no, patient_id, encounter_id, loinc, test_name, test_date, value_num, value_text, unit, test_listed, after_death)`

- [ ] **Step 1: Write the config files**

`unit_conversions.csv`:
```
loinc,from_unit,to_unit,factor,offset,decimals,kind
*,[iU]/L,U/L,1,0,,spelling
*,K/uL,10*3/uL,1,0,,spelling
33914-3,mL/min,mL/min/{1.73_m2},1,0,,label
4548-4,mmol/mol,%,0.09148,2.152,1,convert
10834-0,g/L,g/dL,0.1,0,2,convert
2885-2,g/L,g/dL,0.1,0,2,convert
```
`units.csv` has columns `loinc,name,unit,min,max,repair` and one row for each of the 117 numeric tests. Generate it once from the supplied data with a throwaway query, then read it through. Use the corrected unit, so no `K/uL`, `[iU]/L` or plain `mL/min` for eGFR. `min` is 0, or three times the lowest value if that is negative. `max` is three times the highest value, rounded up. Set these three by hand:

| loinc | unit | min | max | repair |
|---|---|---|---|---|
| 4548-4 | % | 2 | 20 | |
| 10834-0 | g/dL | 1 | 8 | relabel |
| 2885-2 | g/dL | 3 | 15 | rescale |

- [ ] **Step 2: Write the failing tests**

`result(**cols)` adds one lab for patient 1, runs load, validate and `normalize_labs`, and returns `(value_num, unit, rule)`, with `None` for the value and unit if the row was rejected and for the rule if nothing was logged.

```python
@pytest.mark.parametrize("code, value, unit, expected", [
    ("4548-4",  "7.0",  "%",        (7.0,  "%", None)),
    ("4548-4",  "53",   "mmol/mol", (7.0,  "%", "unit_converted")),
    ("4548-4",  "48",   "%",        (None, None, "value_out_of_range")),
    ("4548-4",  "7.0",  "",         (None, None, "unit_unknown")),
    ("4548-4",  "7.0",  "stones",   (None, None, "unit_unknown")),
    ("4548-4",  "NaN",  "%",        (None, None, "value_not_numeric")),
    ("4548-4",  "inf",  "%",        (None, None, "value_not_numeric")),
    ("4548-4",  ">14",  "%",        (None, None, "value_not_numeric")),
    ("4548-4",  "",     "%",        (None, None, "blank_required")),
    ("10834-0", "2.7",  "g/L",      (2.7,  "g/dL", "unit_label_fixed")),
    ("10834-0", "27",   "g/L",      (2.7,  "g/dL", "unit_converted")),
    ("2885-2",  "68.6", "g/dL",     (6.86, "g/dL", "unit_value_rescaled")),
    ("2885-2",  "7.1",  "g/dL",     (7.1,  "g/dL", None)),
    ("1742-6",  "120",  "[iU]/L",   (120.0, "U/L", "unit_spelling")),
    ("33914-3", "71",   "mL/min",   (71.0, "mL/min/{1.73_m2}", "unit_label_fixed")),
    ("0000-0",  "5",    "mg",       (5.0,  "mg", "test_not_listed")),
])
def test_unit_rule(result, code, value, unit, expected):
    assert result(CODE=code, VALUE=value, UNITS=unit) == expected

def test_long_text_is_withheld(con, result):
    result(CODE="29303009", TYPE="text", UNITS="", VALUE="0.038 " * 100)
    assert con.sql("SELECT count(*) FROM norm_labs WHERE value_text = '[withheld]'").fetchone()[0] == 1
```

- [ ] **Step 3: Run them and see them fail**
- [ ] **Step 4: Implement `normalize_labs`**

A row is numeric if its test is listed or `TYPE` is `numeric`. The unit rules below apply only to numeric rows. Text values over 200 characters become `[withheld]`, logged as `value_withheld`, repaired. This covers the ECG number lists and the ECG images, which a text leak scan could not read.
```
apply spelling and label conversions first  -> unit_spelling / unit_label_fixed
test not in units.csv     -> keep, test_listed = false      -> test_not_listed (flagged)
label is the correct unit:
    value in range                              -> keep
    repair = rescale and converted value fits   -> converted value -> unit_value_rescaled
    otherwise                                   -> reject          -> value_out_of_range
label has a conversion:
    converted value fits                        -> converted value -> unit_converted
    repair = relabel and raw value fits         -> keep raw value  -> unit_label_fixed
    otherwise                                   -> reject          -> value_out_of_range
anything else                                   -> reject          -> unit_unknown
```

- [ ] **Step 5: Run the tests.** Expected: all pass.
- [ ] **Step 6: Commit** with `feat: one unit per lab test`

---

### Task 4: Drug names

**Files:** Create `clinic/drugs.py`, `config/drug_brands.csv`, `config/ingredients.txt`. Test: `tests/test_drugs.py`

**Interfaces:**
- Consumes: `valid_medications`
- Produces:
  - `clean_drug_name(raw: str, brands: list[tuple[str, list[str]]]) -> list[str]`
  - `normalize_drugs(con, config_dir: Path) -> None` makes `norm_medications` (the columns of `valid_medications` plus `drug_name`, the ingredients joined with ` + `) and `med_ingredients(row_no, ingredient)`

- [ ] **Step 1: Write `config/drug_brands.csv`** (`match,ingredients`)

```
yaz,drospirenone + ethinyl estradiol
levora,levonorgestrel + ethinyl estradiol
seasonique,levonorgestrel + ethinyl estradiol
camila,norethindrone
errin,norethindrone
jolivette,norethindrone
trinessa,norgestimate + ethinyl estradiol
ortho tri-cyclen,norgestimate + ethinyl estradiol
norinyl,norethindrone + mestranol
natazia,estradiol valerate + dienogest
estrostep fe,norethindrone acetate + ethinyl estradiol + ferrous fumarate
mirena,levonorgestrel
kyleena,levonorgestrel
liletta,levonorgestrel
nuvaring,etonogestrel + ethinyl estradiol
verzenio,abemaciclib
pulmozyme,dornase alfa
acetaminophen/hydrocodone,acetaminophen + hydrocodone
sodium chloride,sodium chloride
vitamin b 12,vitamin b12
ferrous sulfate,ferrous sulfate
insulin human isophane,insulin isophane
regular insulin human,insulin regular
heparin sodium porcine,heparin
cyclosporine modified,cyclosporine
nitrofurantoin macrocrystals,nitrofurantoin
hyaluronidase-oysk,hyaluronidase
rocuronium bromide,rocuronium
```

- [ ] **Step 2: Write the failing tests**

```python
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
])
def test_clean_drug_name(brands, raw, expected):
    assert clean_drug_name(raw, brands) == expected

def test_unknown_name_is_kept_and_flagged(con, prepared):
    prepared({"medications": [medication(1, DESCRIPTION="Newdrugol 5 MG Oral Tablet")]})
    assert con.sql("SELECT rule, action FROM row_log").fetchall() == [("drug_not_recognised", "flagged")]
    assert con.sql("SELECT count(*) FROM med_ingredients WHERE ingredient = 'newdrugol'").fetchone()[0] == 1
```
`prepared(extra)` runs load, validate and `normalize_drugs`.

- [ ] **Step 3: Run them and see them fail**
- [ ] **Step 4: Implement `drugs.py`**

Lowercase, join repeated spaces, and split on ` / ` (with spaces). For each part, use a brand entry if its `match` appears as whole words. Otherwise remove bracketed text, `nda` numbers, strengths, then form and salt words. Clean each distinct raw name once, not each row. Add the number of rows whose name changed to `bulk_counts` as `drug_name_cleaned`, repaired.

- [ ] **Step 5: Fill `config/ingredients.txt`** from the cleaned names of the supplied data, one per line. Read every line and correct any that is not a real ingredient through `drug_brands.csv`.
- [ ] **Step 6: Run the tests.** Expected: all pass.
- [ ] **Step 7: Commit** with `feat: generic drug names`

---

### Task 5: Privacy

**Files:** Create `clinic/privacy.py`. Test: `tests/test_privacy.py`

**Interfaces:**
- Consumes: `valid_patients`, `valid_conditions`, `norm_medications`, `med_ingredients`, `norm_labs`, `row_log`, `bulk_counts`
- Produces:
  - `load_key(path: Path) -> bytes` creates 32 random bytes on first use
  - `fake_id(key: bytes, kind: str, value: str) -> str`: prefix, `-`, then the first 16 hex characters of HMAC-SHA256 over `"{kind}:{value}"`
  - `shift_days(key: bytes, patient_id: str) -> int`
  - `build_release(con, key: bytes, schema: str = "release", shift: bool = True) -> None`
  - `RELEASE_COLUMNS: dict[str, list[str]]`

Prefixes: patient `PT`, visit `EN`, payer `PY`, name `NM`, address `AD`, SSN `SS`, licence `DL`, passport `PP`. The last five use the patient ID as `value`. A blank original stays blank.

**Release tables**
```
patients(patient_key, name_key, address_key, ssn_key, drivers_key, passport_key,
         sex, race_group, ethnicity, birth_date, death_date)
diagnoses(patient_key, encounter_key, snomed_code, name, start_date, stop_date, age_at_start, after_death)
medications(medication_id, patient_key, encounter_key, payer_key, rxnorm_code, drug_name,
            start_date, stop_date, age_at_start, reason_code, reason_name, after_death)
drug_ingredients(medication_id, ingredient)
first_drug_use(patient_key, ingredient, first_date, age_at_first)
labs(patient_key, encounter_key, loinc_code, test_name, test_date, age_at_test,
     value_num, value_text, unit, test_listed, after_death)
rejects(file, row_no, rule, field, action, detail)      -- only rejected and removed rows
rule_counts(file, rule, action, rows)                   -- all actions, plus bulk_counts
```

- [ ] **Step 1: Write the failing tests**

The `released` fixture, in `tests/conftest.py` because Tasks 6 and 7 use it too, runs every step up to `build_release` on the sample with a fixed test key, and also builds `schema="unshifted", shift=False`.

```python
def test_fake_ids_are_stable_and_need_the_key():
    assert fake_id(K1, "patient", "a") == fake_id(K1, "patient", "a")
    assert fake_id(K1, "patient", "a") != fake_id(K2, "patient", "a")
    assert re.fullmatch(r"PT-[0-9a-f]{16}", fake_id(K1, "patient", "a"))

def test_shift_is_1_to_365_days_either_way():
    shifts = [shift_days(K1, str(i)) for i in range(2000)]
    assert all(1 <= abs(s) <= 365 for s in shifts) and min(shifts) < 0 < max(shifts)

def test_only_approved_columns(con, released):
    for table, columns in RELEASE_COLUMNS.items():
        assert [c[0] for c in con.sql(f"DESCRIBE release.{table}").fetchall()] == columns

def test_one_shift_per_patient_across_tables(con, released):
    first_lab = "(SELECT patient_key, min(test_date) AS d FROM {}.labs GROUP BY 1)"
    rows = con.sql(f"""
        SELECT patient_key, count(DISTINCT days), min(abs(days)) FROM (
            SELECT patient_key, r.birth_date - u.birth_date AS days
              FROM release.patients r JOIN unshifted.patients u USING (patient_key)
            UNION ALL SELECT patient_key, r.start_date - u.start_date
              FROM release.diagnoses r JOIN unshifted.diagnoses u USING (patient_key, snomed_code)
            UNION ALL SELECT patient_key, r.first_date - u.first_date
              FROM release.first_drug_use r JOIN unshifted.first_drug_use u USING (patient_key, ingredient)
            UNION ALL SELECT patient_key, r.d - u.d
              FROM {first_lab.format("release")} r JOIN {first_lab.format("unshifted")} u USING (patient_key)
        ) WHERE days IS NOT NULL GROUP BY patient_key""").fetchall()
    assert len(rows) == 44 and all(n == 1 and smallest >= 1 for _, n, smallest in rows)

def test_age_uses_real_dates(con, released):
    key = fake_id(K1, "patient", patient_id(21))
    assert con.execute("SELECT age_at_first FROM release.first_drug_use WHERE patient_key = ?", [key]).fetchone()[0] == 18

def test_age_90_and_over_is_hidden(con, released):
    key = fake_id(K1, "patient", patient_id(29))
    assert con.execute("SELECT birth_date FROM release.patients WHERE patient_key = ?", [key]).fetchone()[0] is None
    assert con.sql("SELECT max(age_at_test) FROM release.labs").fetchone()[0] <= 90

def test_no_race_group_under_10(con, released):
    assert con.sql("SELECT count(*) FROM release.patients WHERE race_group IS NOT NULL "
                   "GROUP BY race_group HAVING count(*) < 10").fetchall() == []

def test_key_file_is_created_once(tmp_path):
    assert load_key(tmp_path / "s" / "k") == load_key(tmp_path / "s" / "k")
```
- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement `privacy.py`**

- Shift: `n = int(digest, 16) % 730`, where `digest` is the full HMAC of `"shift:{patient_id}"`. Return `n - 365` if `n < 365`, otherwise `n - 364`. This never gives 0.
- Register `fake_id` as a DuckDB function and call it on distinct values only, joined back through a mapping table.
- Age is whole years on the calendar, from real dates, capped at 90. A patient "reaches 90" by their death date or, if alive, by the newest event date in the data.
- Race: merge groups under 10 into `other`, then blank `other` if it is still under 10. Blank ethnicity groups under 10.
- Write each table sorted by `patient_key`, then date, so the order does not reveal the raw file order. Number `medication_id` after sorting.

- [ ] **Step 4: Run the tests.** Expected: all pass.
- [ ] **Step 5: Commit** with `feat: fake IDs, date shifting and release tables`

---

### Task 6: Questions and the Gate

**Files:** Create `clinic/query.py`, `clinic/guard.py`, `questions/metformin_hba1c.json` (exact content in design section 7). Test: `tests/test_query.py`, `tests/test_guard.py`

**Interfaces:**
- Consumes: release tables
- Produces:
  - pydantic models that forbid unknown fields: `AgeRange(min: int | None, max: int | None)`, each 0 to 90; `LabFilter(code: str, op: ">" | ">=" | "<" | "<=", value: float, when: "any" | "after_first_drug" = "any")`; `Question(diagnosis, drug, age_at_first_drug, lab)`, all optional
  - `load_question(path: Path) -> Question`
  - `matching_patients(con, question: Question, schema: str = "main") -> set[str]`
  - `Answer(status: "ok" | "refused", count: int | None, message: str | None)`
  - `guard.MIN_GROUP = 10`, `guard.REFUSAL`
  - `class Gate: __init__(self, con, log_path: Path)`, `ask(self, question: Question) -> Answer`, `close(self)`

- [ ] **Step 1: Write the failing tests**

```python
RESEARCH = {"diagnosis": "44054006", "drug": "metformin", "age_at_first_drug": {"min": 18},
            "lab": {"code": "4548-4", "op": ">", "value": 5.7, "when": "after_first_drug"}}

@pytest.mark.parametrize("change, expected", [
    ({}, 21),
    ({"diagnosis": None}, 22),
    ({"age_at_first_drug": None}, 22),
    ({"lab": {**RESEARCH["lab"], "op": ">="}}, 24),
    ({"lab": {**RESEARCH["lab"], "when": "any"}}, 23),
])
def test_each_filter_matters(con, released, change, expected):
    assert len(matching_patients(con, Question(**{**RESEARCH, **change}), "release")) == expected

def test_date_shift_keeps_the_same_patients(con, released):
    q = Question(**RESEARCH)
    assert matching_patients(con, q, "release") == matching_patients(con, q, "unshifted")

@pytest.mark.parametrize("bad", [
    {}, {"age_at_first_drug": {"min": 18}}, {"diagnosis": "1", "sql": "DROP TABLE labs"},
    {"lab": {"code": "4548-4", "op": ">", "value": 5.7, "when": "after_first_drug"}},   # no drug
    {"lab": {"code": "4548-4", "op": ">", "value": float("nan")}},
])
def test_invalid_questions(bad):
    with pytest.raises(ValidationError):
        Question(**bad)

def test_gate(gate):                                        # gate: a fresh Gate on the sample
    assert gate.ask(Question(diagnosis="59621000")).count == 15
    for code in ("999999", "no-such-code", "' OR 1=1 --"):
        a = gate.ask(Question(diagnosis=code))
        assert (a.status, a.count, a.message) == ("refused", None, REFUSAL)

def test_limit_is_exactly_10(gate_with):                    # extra: code X9 on 9 patients, X10 on 10
    assert gate_with.ask(Question(diagnosis="X9")).status == "refused"
    assert gate_with.ask(Question(diagnosis="X10")).count == 10
```
Also assert that the operator log holds the rule `under_10` after a refusal.

- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement**

One small function per filter, each returning `(sql, params)` for a set of `patient_key`; join them with `INTERSECT`. Always pass values as parameters. Lab filters require `test_listed`. `schema` is checked against `{"main", "release", "unshifted"}`.
SQLite log: `queries(id, asked_at, question, outcome, rule)` with outcome `answered` or `refused`, and `answered_patients(query_id, patient_key)`. Use one lock around the whole of `ask`.

- [ ] **Step 4: Run the tests.** Expected: all pass.
- [ ] **Step 5: Commit** with `feat: count-only questions with small groups refused`

---

### Task 7: Checks and leak scan

**Files:** Create `clinic/check.py`. Test: `tests/test_check.py`

**Interfaces:**
- Consumes: all work tables, `matching_patients`
- Produces: `CheckResult(name: str, passed: bool, detail: str)`; `run_checks(con, question: Question, output_texts: dict[str, str]) -> list[CheckResult]`

| Check | Passes when |
|---|---|
| `row_accounting` | For each file, rows in = release rows + rejected + removed |
| `known_patients` | Every `patient_key` is in `patients` |
| `one_unit_per_test` | Each listed test has one unit |
| `unique_fake_ids` | Different originals never share a fake ID |
| `drug_match` | Rows whose raw name contains the question's drug all have that ingredient |
| `date_shift_same_answer` | `release` and `unshifted` give the same patients |
| `leak_scan` | No identity value is found in any release column or output text |

- [ ] **Step 1: Write the failing tests**

```python
def test_clean_sample_passes(checks):                       # checks(sql=None, texts={}) runs sql, then run_checks
    assert all(c.passed for c in checks())

@pytest.mark.parametrize("damage, failing", [
    ("UPDATE release.labs SET value_text = 'seen by Testname3' WHERE rowid = 0", "leak_scan"),
    ("UPDATE release.patients SET name_key = 'Testname3' WHERE rowid = 0", "leak_scan"),
    ("DELETE FROM release.labs WHERE rowid = 0", "row_accounting"),
    ("UPDATE release.labs SET unit = 'g/L' WHERE rowid = 0", "one_unit_per_test"),
])
def test_damage_is_caught(checks, damage, failing):
    failed = [c for c in checks(damage) if not c.passed]
    assert failing in [c.name for c in failed]
    assert "Testname3" not in str(failed)                   # never repeat the leaked value

def test_leak_in_report_text(checks, sample_ssn):
    assert not {c.name: c.passed for c in checks(texts={"report.md": f"x {sample_ssn} y"})}["leak_scan"]
```

- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement `check.py`**

Leak scan:
- Every `*_key` column must match `^(PT|EN|PY|NM|AD|SS|DL|PP)-[0-9a-f]{16}$` or be blank.
- For other text columns and output texts, take the distinct values. Look for any raw patient ID, visit ID, SSN, licence, passport, address or `FIRST LAST` pair.
- Single names that contain a digit also fail. A single name without a digit is only a warning in `detail`, because names such as "Long" are ordinary words.
- `detail` names the table and column, never the value.

- [ ] **Step 4: Run the tests.** Expected: all pass.
- [ ] **Step 5: Commit** with `feat: checks and leak scan`

---

### Task 8: `run` and `verify`

**Files:** Create `clinic/pipeline.py`, `clinic/report.py`, `clinic/verify.py`, `clinic/cli.py`, `clinic/__main__.py`. Test: `tests/test_pipeline.py`, `tests/test_verify.py`

**Interfaces:**
- Consumes: everything above
- Produces:
  - `run(data_dir: Path, out_dir: Path, key_file: Path, question_file: Path, today: date | None = None) -> RunResult`
  - `RunResult(answer: Answer, exact: int, checks: list[CheckResult], published: bool, seconds: float)`
  - `report.render(con, answer: Answer) -> str` for the body, and `report.checks_section(checks: list[CheckResult]) -> str`
  - `verify.recompute(data_dir: Path, question: dict, today: date) -> int`
  - `cli.main(argv: list[str] | None = None) -> int`: 0 for success, 1 for a failed check or `InputError`
  - Published files: `out/release/research.duckdb`, `out/release/queries.sqlite`, `out/release/report.md`

- [ ] **Step 1: Write the failing tests**

```python
def test_run_publishes(run_sample, out):
    r = run_sample()
    assert (r.published, r.answer.count) == (True, 21)
    assert sorted(p.name for p in (out / "release").iterdir()) == ["queries.sqlite", "report.md", "research.duckdb"]
    assert [p.name for p in out.iterdir()] == ["release"]            # no temporary files left

def test_small_answer_is_withheld(run_sample, out):
    r = run_sample(counted=5)
    assert (r.answer.status, r.exact) == ("refused", 6)
    assert REFUSAL in (out / "release" / "report.md").read_text(encoding="utf-8")

def test_show_exact_prints_only_to_terminal(cli_run, out, capsys):
    cli_run("--show-exact", counted=5)
    assert "Exact count (terminal only): 6" in capsys.readouterr().out
    assert "Exact count" not in (out / "release" / "report.md").read_text(encoding="utf-8")

def test_failed_check_keeps_old_release(run_sample, out, monkeypatch):
    run_sample()
    before = (out / "release" / "report.md").read_bytes()
    monkeypatch.setattr(pipeline, "run_checks", lambda *a: [CheckResult("leak_scan", False, "")])
    assert run_sample().published is False
    assert (out / "release" / "report.md").read_bytes() == before

@pytest.mark.skipif(os.name != "nt", reason="Windows file locking")
def test_release_in_use(run_sample, out):
    run_sample()
    with duckdb.connect(str(out / "release" / "research.duckdb"), read_only=True) as busy:
        with pytest.raises(InputError, match="Stop the API"):
            run_sample()
        assert busy.sql("SELECT count(*) FROM patients").fetchone()[0] == 44

def test_database_errors_are_hidden(cli_run, monkeypatch, capsys):
    def boom(*a): raise duckdb.Error("row: SECRET")
    monkeypatch.setattr(pipeline, "validate", boom)
    assert cli_run() == 1
    assert "SECRET" not in "".join(capsys.readouterr())

@pytest.mark.parametrize("extra", [None, DIRTY])                     # DIRTY: one bad row per rule in Tasks 2 and 3
def test_verify_agrees_with_pipeline(make_sample, run_on, extra):
    folder = make_sample(extra)
    assert recompute(folder, RESEARCH, TODAY) == run_on(folder).exact
```

- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement `pipeline.py`, `report.py` and `cli.py`**

Order: load, validate, units, drugs, `build_release` twice (`release`, `unshifted`), copy `release` into a new `research.duckdb`, ask the research question through a new `Gate`, render the report body, `run_checks` on the data and that text, append the check results (fixed names and pass or fail only), publish. Work in `out/.tmp-<random>` and always delete it. Close every connection before publishing. To publish, rename the old `release` aside, rename the new one in, then delete the old one. On `PermissionError`, put the old one back and raise `InputError("Stop the API, then run again.")`.

The report shows rows in and kept per file, rows per rule, each check, unrecognised drug names, and the answer or the refusal. It never shows step-by-step patient totals.

- [ ] **Step 4: Implement `verify.py`** with `csv`, `datetime` and `json` only, and no imports from `clinic`. It applies the date, unknown patient, birth date and HbA1c rules itself. It supports HbA1c questions only, and says so for any other test. The CLI compares it with the published database and prints `Match` or `Mismatch`.
- [ ] **Step 5: Run the whole suite.** Expected: all pass.
- [ ] **Step 6: Run on the supplied data**

Run: `python -m clinic run --data coherent-clinical-data-csv/coherent-clinical-data-csv`, then `python -m clinic verify` with the same folder.
Expected: the answer is 66, every check passes, `verify` prints `Match`, no row is rejected, and the counts are:

| Kept rows | | Rule | Rows |
|---|---|---|---|
| patients | 3,539 | `exact_repeat` | 1,249 |
| conditions | 35,874 | `stop_before_start` | 70 |
| medications | 371,210 | `after_death` | 2,222 |
| observations | 1,479,160 | `unit_spelling` | 50 |
| | | `unit_label_fixed` | 27,413 |
| | | `unit_value_rescaled` | 12,773 |
| | | `value_withheld` | 2,144 |

If a number differs, find out why before moving on. Do not adjust a rule just to match. Note the run time for the README.

- [ ] **Step 7: Commit** with `feat: one-command run with independent verification`

---

### Task 9: Query API

**Files:** Create `clinic/api.py`. Modify `clinic/cli.py` (`serve --out --port 8000`, on `127.0.0.1`). Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `Gate`, `Question`, `Answer`, a published release
- Produces: `create_app(out_dir: Path) -> FastAPI` with `POST /count`, `GET /catalog`, `GET /health`

- [ ] **Step 1: Write the failing tests**

```python
def test_count(client):
    assert client.post("/count", json={"diagnosis": "59621000"}).json() == {"status": "ok", "count": 15, "message": None}

def test_refusals_look_identical(client):
    replies = [client.post("/count", json={"diagnosis": c}).json() for c in ("999999", "no-such-code")]
    assert replies == [{"status": "refused", "count": None, "message": REFUSAL}] * 2

def test_unknown_field_is_an_error(client):
    assert client.post("/count", json={"diagnosis": "59621000", "sql": "x"}).status_code == 422

def test_catalog_hides_small_groups_and_counts(client):
    body = client.get("/catalog").json()
    assert set(body) == {"diagnoses", "drugs", "tests"}
    assert {"code": "59621000", "name": "Hypertension"} in body["diagnoses"]
    assert "999999" not in str(body) and "PT-" not in str(body)

def test_no_release(tmp_path):
    with pytest.raises(InputError, match="run"):
        create_app(tmp_path)
```

- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement `api.py`.** Open the database read-only. Use a new cursor for each request.
- [ ] **Step 4: Run the suite, then start `serve` and try the research question at `/docs`.** Expected: 66.
- [ ] **Step 5: Commit** with `feat: count-only query API`

**Core done. Target: 28 Dec, 7:00 AM IST.**

---

### Task 10: Bad input demo

**Files:** Create `clinic/break_demo.py`. Modify `clinic/cli.py` (`break`). Test: `tests/test_break_demo.py`

**Interfaces:**
- Consumes: `write_sample`, `run`, `Gate`
- Produces: `run_demo() -> list[DemoRow]`; `DemoRow(number: int, bad_input: str, expected: str, response: str, passed: bool)`

- [ ] **Step 1: Write the failing test**

```python
def test_demo():
    rows = run_demo()
    assert [r.number for r in rows] == [1, 2, 3, 4, 5, 6, 7, 9]      # 8 arrives in Task 11
    assert all(r.passed for r in rows)
```

- [ ] **Step 2: Run it and see it fail**
- [ ] **Step 3: Implement** the cases in design section 9 in a temporary folder. Put cases 1 to 3 on hypertension patients. For case 4, add patient 99 with diabetes, metformin and a later HbA1c, and show the answer stays 21. `response` is read from the reject log and database, never typed in. The CLI prints a table and returns 1 if any case fails.
- [ ] **Step 4: Run the test and `python -m clinic break`.** Expected: every row passes.
- [ ] **Step 5: Commit** with `feat: bad input demo`

---

### Task 11: Query guard

**Files:** Modify `clinic/guard.py`, `clinic/break_demo.py`. Test: `tests/test_guard.py`, `tests/test_break_demo.py`

**Interfaces:**
- Consumes and produces: `Gate` with the same signatures. A new log rule, `too_close`.

- [ ] **Step 1: Write the failing tests**

Codes are added through `extra`: `X10` on patients 1-10, `X20` on 1-20, `X24` on 1-24, `X30` on 1-30, `X40` on 1-40. `q(code)` is `Question(diagnosis=code)`.

```python
def test_close_groups_are_refused(gate):
    assert gate.ask(q("X20")).count == 20
    assert gate.ask(q("X24")).status == "refused"            # 4 apart
    assert gate.ask(q("X10")).count == 10                    # exactly 10 apart is allowed
    assert gate.ask(q("X20")).count == 20                    # same question again

def test_everyone_counts_as_answered(gate):
    assert gate.ask(q("X40")).status == "refused"            # all but 4 of 44

def test_refused_questions_are_not_remembered(gate):
    gate.ask(q("X20"))
    assert gate.ask(q("X24")).status == "refused"
    assert gate.ask(q("X30")).count == 30                    # 6 from X24, but X24 was never answered

def test_history_survives_restart(reopen):                   # reopen() closes and opens Gate on the same log
    reopen().ask(q("X20"))
    assert reopen().ask(q("X24")).status == "refused"
```
Update the demo test to expect numbers 1 to 9. Case 8 asks the research question with `>=` right after `run` has answered it with `>`.

- [ ] **Step 2: Run them and see them fail**
- [ ] **Step 3: Implement.** When the log is new, store all patients as the first answered group. Load answered groups into memory at start. After the under-10 rule, refuse if `1 <= len(new ^ old) <= 9` for any earlier group. The reply is the same `REFUSAL` text; only the log says `too_close`.
- [ ] **Step 4: Run the whole suite, then repeat Task 8 Step 6.** Expected: all pass, still 66.
- [ ] **Step 5: Commit** with `feat: refuse queries that can be subtracted`

---

### Task 12: README, proposal and video

**Files:** Create `README.md`, `docs/proposal.md`, `docs/demo_script.md`. Modify `docs/design.md`.

- [ ] **Step 1: Write `README.md`:** what it does, setup, the four commands, the answer, measured run time, project layout, data credit (Coherent Data Set, MITRE, CC BY 4.0).
- [ ] **Step 2: Test the README** by cloning the repo to a new folder and following it exactly.
- [ ] **Step 3: Update `docs/design.md`:** mark it approved, list the final modules, and describe the 200-character rule and the ECG images.
- [ ] **Step 4: Write `docs/proposal.md`, one page:** design, limits, what was left out and why, how combined queries are handled, where the guard idea came from, and the AI log. Add to the AI log: AI assumed ECG values were lists of numbers, but half are embedded images that a text scan cannot read, so all long text is withheld.
- [ ] **Step 5: Check the proposal** for totals fewer than 10 apart, such as the step-by-step table. Use made-up numbers to explain subtraction. Export to PDF and confirm it is one page and under 5 MB.
- [ ] **Step 6: Write `docs/demo_script.md`, about 3 minutes:** the problem, `run`, the report, `verify`, one API count, one refusal, `break`, the guard.
- [ ] **Step 7: Final check.** Run the suite, `run`, `verify` and `break` once more. Search the whole Git history for data files, keys and the registration ID.
- [ ] **Step 8: Commit** with `docs: README, proposal and demo script`

**Repo owner:** record the video, export the proposal, and submit with the repo link, video link, proposal and resume **before 28 Dec, 3:00 PM IST**.

---

### Task 13 (only if time is left): Demo page

**Files:** Create `clinic/static/index.html`. Modify `clinic/api.py` (`GET /`). Test: `tests/test_api.py`

- [ ] **Step 1: Add a failing test** that `GET /` returns 200 and contains `<form`.
- [ ] **Step 2: Build one plain page**, with no outside libraries: lists filled from `/catalog`, a lab filter, a button, and the count or refusal.
- [ ] **Step 3: Run the suite, try it in a browser, and commit** with `feat: simple demo page`

## If time runs short

Skip Task 13 first. In Task 11, keep the comparison but drop saving history between restarts. Tasks 1 to 10 are required.

---

## Changes during the build

Where this section and a task above differ, this section wins.

### All tasks
- DuckDB 2.0 has no `con.sql(...).fetchone()`, and `con.execute(...).fetchone()` keeps the connection busy. Use `fetchall()`. The expected values in the tests stay the same.

### Task 1: ingestion
- **We count the lines ourselves.** `scan_lines(path) -> (last line, blank lines)` reads the file without DuckDB. `rows_in` is every line except the header and blank lines.
- **Lost rows stop the run.** If good rows plus broken rows is not `rows_in`, `load` raises `InputError`. Before this, an unclosed quotation mark made rows vanish with little or nothing logged.
- **Mixed line endings stop the run**, with a message that asks for one kind of line ending.
- A blank line is not a row. It is not logged, and the line numbers after it stay correct.
- `reject_errors.line` already counts the header and blank lines, so it equals `row_no`. Broken lines are crossed out with a join instead of the formula in Step 6.
- New rule `unreadable_row`, rejected: a broken row whose errors are not only about too few or too many columns.
- `numpy>=2,<3` in `requirements.txt`, so pip can choose a version that suits the user's Python.

### Task 3: units
- `max` in `units.csv` is the larger of 100 and three times the highest value, rounded up. The first rule gave four all-zero tests a range of 0 to 0.
- Troponin I (`89579-7`) has a `max` of 100000, set by hand. `min` is 0 except for bone density (`38265-5`) and the weight difference around dialysis (`74006-8`, -100), which can be negative.
- `name` is the most common description of the code, and `norm_labs.test_name` uses it for listed tests.
- A rejected row logs only its rejection. A kept row can still be both repaired and flagged.
- All cases of the table test share one load, because each load takes about 0.3 seconds.

### Task 4: drug names
- `drug_brands.csv`: Estrostep Fe gives `norethindrone` and Natazia gives `estradiol`, without `acetate` and `valerate`, because salts are removed everywhere else.
- A row with a blank or unusable name is kept with a blank `drug_name`, no ingredient, and the flag `drug_not_recognised`.
- The log does not repeat an unknown name. The report in Task 8 can find it by joining `row_log.row_no` to `norm_medications`.

### Task 5: privacy
- **Age** is worked out by our own macro `age_on(birth, event)`: the difference in years, minus 1 if the event's month and day come before the birthday's. DuckDB's `date_sub` makes someone born on 29 February a year older on 28 February, a day early.
- **Reaching 90** is checked on every date we know: the death date, the patient's own latest date, and, if no death is recorded, the newest event date in the whole dataset. The first rule missed patients with records after they turned 90.
- A patient's own latest date includes stop dates, because the release shows them too.
- A blank birth date gives a blank age. DuckDB's `least(NULL, 90)` is 90, so the cap is written as a `CASE`.
- **`export_release(con, path)`** copies only the tables and columns in `RELEASE_COLUMNS` into the main schema of a new file and keeps the row order. It raises `InputError` if the file already exists.
- **The key file** holds 64 hexadecimal characters. Anything else raises `InputError`, and the file is never replaced, because a new key would change every fake ID.
- Small groups: `sex` and `ethnicity` groups under 10 are blanked, as well as race.
- `MIN_GROUP` is defined once, in `privacy.py`. `guard.py` imports it.
- The fake ID function is registered once per build, called once per distinct ID and then removed. The tables that link real to fake IDs are dropped at the end of each build.
- Columns are always listed by name. `SELECT *` once let the raw `ETHNICITY` replace the protected `ethnicity`, because SQL names ignore capitals.
- Tests share a session-wide `released` fixture, and `make_released(extra)` builds one with extra rows.

### Task 6: questions and the Gate
- Drug names are compared without capitals or outer spaces. The `Question` model cleans the name, so every filter gets the same one.
- A lab question on an unknown or unlisted test gets the same refusal as any small group.
- `clinic/query.py` lists the steps to add a filter. A field without a filter stops with an error, so it is never ignored.
- `queries.rule` is empty for an answered question. `Gate.close()` closes only the log, because the caller opened the database.
- `Gate.ask` can be called from several threads.
- **Ages** (changed after a review). An age must be a whole number. `true` and `"18"` were accepted before, because pydantic converts them. A range with `min` above `max` is a mistake with its own message. It used to get the small-group refusal, which hid the mistake.
- **Lab values** (changed in the last session). A lab value must be a number too. `true` counted as 1.0 and `"5.7"` as 5.7 before.

### Task 7: checks and leak scan
- **Identity values** come from the raw tables, so those of rejected rows count too: patient, visit and payer IDs, SSN, licence, passport, address and names, including maiden names. Rows that could not be read at all are in no table, so their values are not in the list.
- **Whole words only.** Texts and identity values are both reduced to words of letters, digits, `_` and `-`, in small letters with one space between them. An address or a full name must match as a whole phrase. Capitals are ignored because drug names are stored in small letters.
- Identity values under 6 characters are skipped, because an ID such as `2` would match "type 2 diabetes". A name with a digit always fails.
- **What is certain** (changed after a review). A value with a digit is certain, and so is a value of two or more words, unless it is a single name. Everything else is only a warning, because a passport of `unknown` must not stop a run in which `unknown` is also a race.
- `row_accounting` compares with `file_counts.rows_in`. `unique_fake_ids` compares how many different original and fake IDs there are, for patients, visits and payers.
- `drug_match` (changed after a review): a prescription is missed only if its name contains the drug and none of its ingredients does. So a question about `estradiol` passes, although `ethinyl estradiol` contains that word.
- The damage tests share one database. Each runs in a transaction that is undone.

### Task 8: `run` and `verify`
- `run` prints 7 steps with their times, then the checks, then the answer. Options: `--out`, `--question` and `--show-exact`. The key is in `secrets/key.txt`. All default paths, also `out/`, are in the project folder.
- **Errors.** An unexpected error shows the step and the type of error only. A mistake in the question file names the file and the field, not the value. DuckDB reports Ctrl+C during a query as an error of its own, so `step` recognises it and the command prints `Stopped.`
- **Working folder.** `out/.tmp-<random>` is always deleted. A left-over one is renamed first, because Windows refuses that while a file in it is open. So a second run stops with a message and deletes nothing of the first.
- **Publishing.** Renames are tried for up to 2 seconds. If the swap fails or is stopped, the old release goes back.
- **`verify`** has its own version of every rule that can change an HbA1c answer. Besides the planned ones: a prescription without a code does not count, a death before the birth blanks both dates, and a row with a stray quotation mark is skipped. It finds a drug by its name in the prescription, so brand names that do not contain it are missed.
- On a mismatch, `verify` prints no numbers, because two close totals can be subtracted.
- **Blank extra columns.** DuckDB keeps a row whose only extra columns are blank, such as spare commas at the end of a line. It does no harm, so `verify` does the same.
- `tests/dirty.py` holds the bad rows. Two rules have two patients each, because one lost and one gained patient would leave the same total.

### Task 9: query API
- `create_app(out_dir)` opens the release and one `Gate`, and builds the catalog once. Both files are closed when the app stops. `pipeline.find_release(out_dir)` explains that nothing is published yet, for `verify` and the API.
- **No cursor per request.** Only `Gate.ask` uses the database while the API runs, and it has a lock.
- **422 replies** are a list of `field` and `message`. Only our own field names are used. An unknown field is called `question`, because its name was sent to us too.
- **500 replies.** Any error in `Gate.ask` gives the same fixed text, and the terminal shows only its type. This is wider than DuckDB and SQLite errors, because any error text may quote data.
- **Limits.** Codes and drug names have at most 100 characters. The limit also makes pydantic refuse half a character (`"\ud800"`), which otherwise reached DuckDB and gave an error there.
- **Catalog.** One entry per code with its most common name, or the alphabetically first if they tie. A code without any name is its own name. In the supplied data the code with two names is not a listed test, so it is not in the catalog.
- **`serve`** opens the port before the release, so a port in use gives a clear message. Requests are not printed, because their address may hold anything. `/docs` opens with the research question filled in, and one click on Execute sends it.

### Task 10: bad input demo
- Case 10 is new: a quotation mark that is never closed. It is also in section 9 of the design.
- `CASES` in `clinic/break_demo.py` lists each case with its function. A function gets the temporary folder and returns what happened and whether it is right. An error in a case counts as `FAIL`.
- Cases 1 to 7 share one run. If that run publishes nothing, all seven show `FAIL`. Case 9 does two runs: one without a file and one with a renamed column.
- Case 4 checks that the patient would count without the age filter and does not count with it.
- `query.RESEARCH_FILE` is the path of the research question, for the command line, the API and the demo.

### Task 11: query guard
- **The history is read from SQLite for every question**, not loaded into memory at the start. Otherwise two servers on one release would miss each other's answers, and each could give one half of a pair.
- **One transaction.** `Gate.ask` starts it with `BEGIN IMMEDIATE`, so other Gates on the same log wait. It compares, logs the question and stores the group, and answers only after everything is saved. If any of it fails, nothing is saved and there is no answer.
- **One SQL query compares** (`DIFFERENCES` in `clinic/guard.py`). It gives the size of the difference for every stored group. `answered_patients` now has the primary key `(query_id, patient_key)`.
- `Gate.broken_rule` gets those differences. They are worked out for groups under 10 too, so the work is the same for every question.
- **Everyone** is stored as the group of query 0 when a Gate opens a log without it. The `queries` table has no row 0, because nobody asked that question.
- **Each different group is stored once.** A question with exactly the same patients as an earlier answer is logged and answered, but its patients are not stored again.
- `test_second_gate_waits_until_the_first_answer_is_saved` makes one Gate ask at the worst moment of the other. The test with many threads did not always notice a missing `BEGIN IMMEDIATE`.
- Case 8 of the demo asks both questions itself and reads the reason from the private log. Cases 1 to 8 share one run.

### What later tasks need to know
- Task 7: `row_accounting` can compare against `file_counts.rows_in`, which no longer depends on DuckDB.
- Task 8: `verify` must skip blank lines and leave out broken rows, as `load` does. The supplied data has neither.
- Task 7: no table links real to fake IDs any more. For `unique_fake_ids`, compare the number of distinct original IDs with the number of distinct fake IDs.
- Task 8: export to a path that does not exist yet, and close both the `Gate` and its database connection before publishing. `load_question` raises pydantic's `ValidationError` for a bad question file, so the command line must turn it into a clear message.
- Task 12: section 5 of `docs/design.md` quotes an old number of patients with a blanked birth date. Delete it and do not write a new one, because two totals that are close together show a small group.
- Task 12: copy this limit into `docs/design.md`. Blanking the birth date does not fully hide that a patient is over 90, because an earlier age plus the gap in dates still shows it. Researchers never see rows, so the API does not reveal it.
- Task 12: add `unreadable_row` and the stop on lost rows to the cleaning rules in `docs/design.md`.
- Task 12: `/docs` loads its page scripts from the internet, so the demo computer must be online. The API itself needs no internet.
- Task 12: the tests print one warning, because the installed `starlette` prefers a newer test client than `httpx`. It does no harm.
- Task 12: the whole suite takes about 45 seconds, but over a minute when a laptop on battery slows its processor down. Record the video with the power connected.
- Task 13: the page can use `GET /catalog`, where drugs are plain names, and diagnoses and tests have a `code` and a `name`.
- Task 12: `run` takes about 20 seconds on the supplied data, and `verify` about 5. One first run took 47 seconds, probably because the files were not in memory yet.
- Task 12: `docs/design.md` says a row with the wrong number of columns is rejected. Add that blank extra columns are ignored.
- Task 12: the guard remembers every question, also those asked while practising. Do a new `run` right before recording the video, and ask the questions in the planned order.
- Task 12: section 8 of `docs/design.md` has the full list of limits for the proposal.
- Task 13: the page shows the same refusal for every reason. It must not try to explain which rule it was.
