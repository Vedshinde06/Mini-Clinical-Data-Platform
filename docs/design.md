# Mini Clinical Data Platform: design

Dumroo Hackathon 2026, Problem 3. Status: waiting for approval, no code written yet.

## 1. Purpose

Turn four raw patient files into one clean, private dataset that researchers can query for counts, without anyone learning who a patient is.

**Why we are building it:** to finish in the top 10. Judging is data correctness 25, privacy and safety 25, code quality 20, original thinking 15, demo and explanation 15. Finalists explain and change the code live, so simple code beats clever code.

### Goals
- One command runs the whole pipeline on any folder with the same four files.
- The research question is answered correctly: **66** on the supplied data.
- Every input row is accounted for: kept, repaired, removed or rejected, with a reason.
- No identifying detail appears in any output, including logs and error messages.
- Date shifting works and does not change the answer.
- At least three bad inputs are demonstrated. We plan ten.

### Not goals
- User accounts, cloud hosting, live data feeds or a large web app.
- An AI model inside the pipeline. Cleaning must give the same result every time, and this avoids API keys.
- Judging whether a medical value is healthy. We only check that it is usable.

### What would make this a failure
- An answer or patient ID written into the code, or a secret key pushed to GitHub.
- A real identity value appearing in the reject log.
- A row disappearing without a record.

## 2. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| **Python + DuckDB + FastAPI** | Fast on large CSVs, no server, rules are readable SQL. Needs basic SQL. | **Chosen** |
| Python + pandas + SQLite | Familiar, but slower, heavier on memory and more code per question. | Rejected |
| PostgreSQL + Docker + Airflow | Closest to a large company setup, but hard to run with one command. | Rejected |

## 3. How it fits together

```
data folder (4 CSVs)
   |
1. INGEST      load every column as text, keep file name + row number
2. VALIDATE    check dates, required fields, known patient, repeats --> reject log
3. NORMALIZE   one date format, generic drug names, one unit per test
4. PRIVACY     fake IDs, shifted dates, only approved columns kept
5. CHECK       row accounting, leak scan, answer unchanged by date shift
   |
   |  published only if every check passes
   v
research.duckdb  -->  query engine + query guard  -->  counts of 10 or more
```

Steps 1 to 4 use a temporary database, `work.duckdb`, which holds all four files. It is deleted when the run ends, even if the run fails. The API opens only `research.duckdb`, and read-only.

### Commands
```
pip install -r requirements.txt
python -m clinic run --data <folder>      # the whole pipeline + research answer
python -m clinic serve                    # the query API
python -m clinic break                    # the bad input demo, on made-up data
python -m clinic verify --data <folder>   # independent check of the answer
```

`verify` recomputes the answer from the raw CSVs in plain Python, sharing no code with the pipeline, and compares the two. This proves correctness on any folder without writing the expected number into the code.

## 4. Cleaning rules

Row counts are from the supplied raw files. The pipeline measures its own counts on every run and writes them to the report.

### Dates
| Case | Rule | Rows |
|---|---|---|
| Full timestamps in medications and observations | Keep the calendar date as written. No timezone conversion. | all |
| Not a real date, unknown format, or in the future | Reject the row | 0 |
| Event before the patient's birth | Reject the row | 0 |
| Impossible birth date | Blank it and keep the patient. They never count in age questions. | 0 |
| Prescription stops before it starts | Blank the stop date, keep the row. The start date is still useful. | 70 |
| Event after death | Keep and flag. Most are death certificates, recorded later. | 2,222 |

### Repeats
| Case | Rule | Rows |
|---|---|---|
| Every column identical | Keep one, log the others as removed | 1,249 |
| Same patient, test and time but different value | Keep all. They are separate results. | kept |
| Prescriptions alike except for cost, payer or visit | Keep all. They are separate billing records. | kept |
| Same patient ID, different details | Keep the first, reject the others | 0 |

### Blanks
| Case | Rule |
|---|---|
| Patient ID, code, start date or numeric result is blank | Reject the row |
| Row has the wrong number of columns | Reject the row |
| Stop date is blank | Means "ongoing" |
| Death date is blank | Means "no death recorded" |
| Visit ID is blank (69,531 rows) | Keep. These are yearly summary scores with no visit. |
| Unit is blank (51,831 rows) | Keep. These are text results. |

### Unknown patients
Any record whose patient is not in `patients.csv` is rejected. The supplied data has none.

### Units
`config/units.csv` lists each numeric test with its one correct unit and a wide possible range. The range exists to catch wrong units, not to judge health.

1. Treat different spellings of a unit as the same, such as `[iU]/L` and `U/L`.
2. If the unit has a known conversion, convert it. HbA1c in mmol/mol becomes % using `0.09148 x value + 2.152`, rounded to one decimal place like the source data.
3. Repair a wrong label **only** for tests where we have evidence, listed below. Never guess for any other test, including HbA1c.
4. After that, reject the row if its unit is unknown or its value is outside the possible range. For HbA1c the range is 2 to 20%.

| Test | What we found | Repair | Rows |
|---|---|---|---|
| Globulin | Labelled g/L, but every value fits g/dL | Change the label only | 12,773 |
| Total protein | Labelled g/dL, but values split cleanly into about 6-9 and 60-85 | Divide the higher group by 10 | 12,773 |
| eGFR | Two labels, although the test name says "per 1.73 sq M" | Use one label | 14,640 |

A numeric test missing from `units.csv` is kept and flagged, but the API will not filter on it.

### Drug names
1. Lowercase the name, then remove strength, form, salt and bracketed brand. The `amLODIPine` and `Amlodipine` names both become `amlodipine`.
2. Use `config/drug_brands.csv` for brand-only names such as Yaz, Mirena and Verzenio, and for the few names the rules clean badly. A trial of simple rules handled most of the 164 names; 16 are brand-only.
3. Store combination drugs once per ingredient, so a metformin combination still counts as metformin.
4. Report any name we could not map. Do not guess.

As a safety check, rows whose raw name contains "metformin" must match rows with the metformin ingredient.

## 5. Privacy

**Fake IDs.** Each ID is an HMAC (a hash that needs a secret key), shortened to 16 characters with a prefix such as `PT-`. Plain hashing is not enough, because someone could hash every possible SSN and compare.
- Patient, visit and payer IDs are made from the original ID, so records still link across files.
- Name, address, SSN, licence and passport IDs are made from the patient ID plus the field name. 14 patients share an SSN with someone else, and this avoids linking them by mistake.
- The key is created on the first run in `secrets/`, which Git ignores. The same key always gives the same IDs.

**Date shifting.** Each patient gets a fixed shift of 1 to 365 days, forwards or backwards, made from the secret key. All their dates in all four files move by it. Order and gaps are unchanged, so "on a later day" still works. Age is worked out **before** shifting and stored with each event, because shifting can change an age near a birthday.

**Approved columns only.** The clean database is built from a list of allowed columns, so a new or unexpected column can never slip through.

| Removed | Why |
|---|---|
| Birthplace, city, county, ZIP, coordinates | Location can identify someone |
| Time of day | An exact time can match an outside record |
| All costs | Exact amounts can act like a fingerprint |
| Heart trace (ECG) signal values | A signal can be unique to a person. The row is kept, the signal is withheld. |
| Prefix, suffix, maiden name, marital status | Not needed for research |

Ages of 90 and over are stored as 90, and those patients' birth dates are blanked (521 patients). Race groups with fewer than 10 patients are merged into "other". If "other" is still under 10, it is blanked.

**Reject log.** It stores the file, row number, rule, field and action. It never stores the raw row or a real ID. Error messages follow the same rule, because database errors can quote raw data.

**Leak scan.** Before publishing, we search every output for real names, addresses and ID numbers from the input. One match stops the run and nothing is published.

## 6. Clean database

| Table | Holds |
|---|---|
| `patients` | Fake IDs, sex, race group, ethnicity, shifted birth and death dates |
| `diagnoses` | Patient, visit, SNOMED code, name, dates, age at start |
| `medications` | Patient, visit, payer, RxNorm code, clean name, dates, reason |
| `drug_ingredients` | One row per medication and ingredient |
| `first_drug_use` | Patient, ingredient, first date, age at first date |
| `labs` | Patient, visit, LOINC code, name, date, value, unit, flags |
| `rejects` | The reject log |
| `rule_counts` | Rows affected by each rule |

## 7. Query API

| Endpoint | Returns |
|---|---|
| `POST /count` | A patient count, or a refusal |
| `GET /catalog` | Diagnoses, drugs and tests with at least 10 patients |
| `GET /health` | Whether the service is running |

Researchers send filters, never SQL. The research question is a file, `questions/metformin_hba1c.json`:

```json
{
  "diagnosis": "44054006",
  "drug": "metformin",
  "age_at_first_drug": {"min": 18},
  "lab": {"code": "4548-4", "op": ">", "value": 5.7, "when": "after_first_drug"}
}
```

`run` answers this file through the same engine as the API. A new research question is a new file, or one new filter function, which suits the live final.

**Refusals.** Counts under 10, including zero, all get the same reply: "Refused: this answer could reveal a small group." An unknown code gets that reply too. The exact rule is written only to the operator's private log.

If the research answer itself is under 10 on another folder, `run` withholds it as well. The person running the pipeline already holds the raw data, so `--show-exact` can print it in their terminal. It is never written to a file.

## 8. Our own feature: the query guard

**The problem.** Two allowed answers can be subtracted. A made-up example: one question returns 50 and a slightly narrower one returns 46. Together they expose a group of 4.

**The rule.** The guard remembers which fake patient IDs were behind each answer. It refuses a question if its group differs from the group behind any earlier answer by 1 to 9 patients. "Differs" counts the patients who are in one group but not in both, so two groups of the same size can be too close as well.
- "All patients" counts as already answered, so "everyone except a few" is refused too.
- The answer printed by `run` is the first one in the history.
- The same question again is answered, and so is a different question with exactly the same patients.
- A refused question gave nothing away, so later questions are not compared with it.
- The reply is the same as for a group under 10. Only the operator's private log says `too_close`.

**How it works.** The history is part of the private log next to the release, and the API never shows it. The size of a difference is the size of the old group + the size of the new group - 2 x the patients in both, and one SQL query works it out for every earlier answer. With 1,000 stored answers this took about 0.14 seconds.

Comparing and saving is one SQLite transaction, and the answer goes out only after it is saved. So a restart does not clear the history, two people cannot team up, and two servers on the same release cannot each answer one half of a pair. If the log cannot be written, there is no answer.

**Where the idea came from.** While exploring the data, small changes to the research question gave totals only a few patients apart. The brief asks only for a written explanation, and we chose to build it.

**Limits.**
- **It compares pairs.** Three or more questions together can still reveal a small group. For example, "aged 45 or younger", "aged 45 or older" and "any age" are far apart, so all three are answered. But the first two added together, minus the third, is the number of patients aged exactly 45. We tried this on made-up data and it works.
- **The same count twice can say something.** If "patients on this drug" and "patients on this drug with this diagnosis" give the same count, everyone on the drug has the diagnosis.
- **A refusal is itself a small hint.** The catalog lists only groups of at least 10. So if a listed code is refused, its group must be close to an earlier one. The time a reply takes can also hint at the size of a group.
- **It blocks some honest questions.** On the supplied data we asked the research question, and then for every diagnosis, drug and test in the catalog in a random order. About 1 in 8 was refused as too close, and between 11% and 13% in five different orders. Which ones are refused depends on what was asked before.
- **The history is shared.** One person's questions can block another's.
- **Each `run` starts a new history**, so only the operator can reset it. Answers from before and after a new `run` are not compared with each other.
- **`verify` does not use the guard.** It prints a count of 10 or more for any question file, because it needs the raw files, and whoever has those can count for themselves.

A production system would add a query budget per researcher, noise in the answers and human review.

## 9. Bad inputs

`python -m clinic break` creates a small made-up dataset, adds these and prints what happened.

| # | Bad input | Expected response |
|---|---|---|
| 1 | HbA1c of 53 mmol/mol | Converted to 7.0% and logged |
| 2 | HbA1c of 48 labelled % | Rejected. We do not guess the unit. |
| 3 | Lab dated 30 February | Rejected |
| 4 | Birth date in 2090 | Blanked. Patient left out of age questions. |
| 5 | Medication for an unknown patient | Rejected |
| 6 | The same row twice | One kept, one logged as removed |
| 7 | Query aimed at one patient | Refused |
| 8 | Two queries that differ by a few patients | First answered, second refused |
| 9 | A required file or column is missing | Clear message, nothing published |
| 10 | A quotation mark that is never closed | Clear message, nothing published |

## 10. Testing

- One test per cleaning rule, on made-up data generated during the test. No CSV files are committed.
- Cases the supplied data does not cover: a child starting metformin, a metformin patient without diabetes, a result of exactly 5.7, and a test on the same day as the first metformin. On the supplied data the age and diabetes filters change nothing, so a broken filter would go unnoticed.
- Privacy tests: planting a real name in an output must make the leak scan fail.
- Date shifting: the same answer before and after.
- A full run on the supplied data, then `verify`.

## 11. Project layout

```
clinic/      cli, ingest, validate, normalize, privacy, check,
             query, guard, api, report, verify
config/      units.csv, drug_brands.csv
questions/   metformin_hba1c.json
tests/
docs/        design.md, proposal
README.md    requirements.txt    .gitignore
```

`.gitignore` covers the data folder, all CSVs except `config/`, outputs, `secrets/`, the resume and the problem PDF.

## 12. Build order

1. Setup, ingestion, reject log
2. Cleaning rules and rule counts
3. Fake IDs, date shifting, leak scan
4. Query engine and research question, checked with `verify`
5. API with the under-10 rule. **Core done: aim for 28 Dec, 7:00 AM IST**
6. Bad input demo and remaining tests
7. Query guard
8. README, proposal, video. **Submit before 28 Dec, 3:00 PM IST**
9. Only if time is left: a simple web page for the demo

If we run late, we drop step 9 first and simplify step 7 second. Steps 1 to 6 are required.

## 13. Known limits

- Anyone holding both the secret key and the raw data can link fake IDs back to patients.
- Shifted dates still give hints, for example for a patient whose records end close to the last date in the data.
- 9,908 HbA1c rows are below 4%, which is unusually low. We keep them because they are valid numbers in the source, and they are below the 5.7% cut-off anyway.
- The brand name list is made by hand. New brands in another folder are reported, not mapped.
- If a patient's earliest metformin row is rejected, their first date comes from the next valid row.

## 14. AI log so far

To be moved into the proposal and kept up to date.

| AI was used for | What it got wrong | What we changed |
|---|---|---|
| Exploring the data and computing the answer two ways | Its step-by-step patient table showed two totals fewer than 10 apart, which reveals a small group | The report shows only the final answer, never the steps |
| Suggesting bad input rules | It first proposed rejecting an impossible birth date outright | We blank the date and keep the patient, so other counts stay correct |
| Comparing technologies | Nothing found wrong | Rejected pandas and PostgreSQL |
