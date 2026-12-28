# Mini Clinical Data Platform

One command turns four raw patient files into a clean, private database. Researchers can ask it how many patients match a question, and they never see a patient's record. Built for the Dumroo Hackathon 2026, Problem 3.

**The research question:** how many patients aged 18 or over when they started metformin, with type 2 diabetes, had at least one HbA1c above 5.7% after their first metformin date? **Answer: 66 patients.** A second program that shares no code with the pipeline gets the same number.

## Setup and run

You need Git and Python 3.11 or newer. It was tested on Windows 11 with Python 3.13 only. In Windows PowerShell:

```powershell
git clone https://github.com/Vedshinde06/Mini-Clinical-Data-Platform.git
cd Mini-Clinical-Data-Platform
python -m venv .venv
Set-ExecutionPolicy -Scope Process RemoteSigned -Force   # allows the next line, in this window only
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

On macOS and Linux, use `python3 -m venv .venv` and `source .venv/bin/activate` in place of the third, fourth and fifth line.

Then:

```
python -m clinic break                     # needs no data: ten bad inputs, and what happens to each
python -m clinic run --data <folder>       # the whole pipeline, and the answer
python -m clinic verify --data <folder>    # the second program checks the answer
python -m clinic serve                     # the query API, until you press Ctrl+C
```

`break` is the quickest way to see it work, because it makes its own data. The other commands need the data, which is not in this repo. `<folder>` is the unzipped folder that directly holds `patients.csv`, `conditions.csv`, `medications.csv` and `observations.csv`. Put quotation marks around a path with spaces.

`run` takes 20 to 50 seconds, or longer on a laptop on battery. It publishes two files in `out/release/`: the clean database `research.duckdb` and the report `report.md`. The log of all questions, `out/private/queries.sqlite`, stands apart, because it lists the fake patient IDs behind each answer. Do not share it. While `serve` runs, open http://127.0.0.1:8000/docs. That page needs the internet, the API itself does not.

## What you get

The last lines of `run`:

```
Checks
  row_accounting          pass
  known_patients          pass
  one_unit_per_test       pass
  unique_fake_ids         pass
  drug_match              pass
  date_shift_same_answer  pass
  leak_scan               pass

Answer: 66 patients
Published in <project>\out\release after 47 s
```

On the `/docs` page, `POST /count` has the research question filled in. Press **Execute** to send it:

```json
{"diagnosis": "44054006", "drug": "metformin", "age_at_first_drug": {"min": 18},
 "lab": {"code": "4548-4", "op": ">", "value": 5.7, "when": "after_first_drug"}}
```

The reply is `{"status": "ok", "count": 66, "message": null}`. A question about a small group gets `{"status": "refused", "count": null, "message": "Refused: this answer could reveal a small group."}`

## How it works

```
1. READ         every column of the four files as text, every line counted
2. CHECK ROWS   dates, blanks, repeats, unknown patients  -->  every row left out is logged
3. CLEAN        one unit per lab test, generic drug names
4. PRIVACY      fake IDs, shifted dates, approved columns only
5. CHECK        seven checks, one of them a leak scan
   |  published only if all seven pass
clean database  -->  query guard  -->  a count, or a refusal
```

- `run` does all of this. It prints seven steps, because answering the question and publishing are shown too.
- `verify` reads the CSV files again in plain Python and compares its count with the release.
- `serve` starts the query API. Without `--host` it can be reached from this computer only.
- `break` shows ten bad inputs on made-up data.

## Cleaning rules

The rows are from the supplied data. Every `run` counts them again and writes them to its own `report.md`.

| Case | Rule | Rows affected |
|---|---|---|
| Prescription or lab result with a time of day | Keep the calendar date as written, no time zone conversion | 371,210 and 1,479,160 |
| Every column is the same as in an earlier row | Keep one, remove the others | 1,249 |
| Prescription stops before it starts | Blank the stop date, keep the row | 70 |
| Event after the death | Keep and flag | 2,222 |
| Date of an event is not real, in the future, or before the birth | Reject the row | 0 |
| Impossible birth or death date | Blank the date, keep the patient | 0 |
| Same patient ID with other details | Keep the first row, reject the others | 0 |
| Patient is not in `patients.csv` | Reject the row | 0 |
| Patient ID, code, date or numeric result is blank | Reject the row | 0 |
| Wrong number of columns, or unreadable characters | Reject the row | 0 |
| Visit ID is blank | Keep. These rows have no visit. | 69,531 |
| Another spelling of the right unit, such as `[iU]/L` | Fix the spelling | 50 |
| Wrong unit label, but the number fits the right unit (globulin, eGFR) | Fix the label | 27,413 |
| Right label, but the number is in g/L (total protein) | Divide by 10 | 12,773 |
| HbA1c in mmol/mol | Convert to % | 0 |
| Unknown unit, or a number that is impossible in its unit | Reject the row. We never guess. | 0 |
| Drug name with strength, form, salt or brand | Reduce to its ingredients | 371,210 |
| Unknown drug name with a known ingredient in it | Count the ingredient, flag the row | 0 |
| Text over 200 characters, such as a heart trace | Withhold the text, keep the row | 2,144 |

Of 3,539 patients, 35,874 diagnoses, 371,210 prescriptions and 1,480,409 lab results, only the 1,249 repeats are left out.

## Privacy

- **Fake IDs:** made from the real ID and a secret key, which is created in `secrets/` on the first run. Git ignores that folder.
- **Date shifting:** all dates of a patient move by the same 1 to 365 days, forwards or backwards. The answer is the same before and after.
- **Approved columns only:** a column that is not on the list cannot be released.
- **Small groups:** a count under 10, also zero, is refused, and rare values of race, ethnicity and sex are hidden.
- **Leak scan:** before publishing, all released text is searched for real names, addresses and ID numbers. One certain match stops the run.

## The query guard, our own feature

Two harmless answers can be subtracted. A made-up example: one question returns 50 and a slightly narrower one returns 46, so together they expose a group of 4.

The guard remembers which fake patient IDs were behind each answer. It refuses a question if its group differs from the group of any earlier answer by 1 to 9 patients. The history is saved, so a restart does not clear it. The refusal looks the same as for a small group, and only the private log says why. It compares **pairs only**: three or more questions together can still reveal a small group.

## Ask in plain English (optional)

`POST /ask` turns a question in words into filters. It never counts anything.

1. A language model at Groq (`openai/gpt-oss-120b`) puts the question into the filter form, with medical terms as words. It gets only the question: no data, no codes, no results. Do not type anything about a real person.
2. Our program finds the codes in the catalog. If a term fits none or several, it returns the choices.
3. Every word and number of the question must have a place in the filters. If not, the question is refused and the words are named, so no condition is lost unseen. This is strict on purpose: write "aged 65 or over", not "elderly".
4. You get the filters and a sentence that says what they count. Read it, because a word can still be understood in the wrong way. If it is right, send the filters to `POST /count`.

It needs a key in the environment, and it is limited to 300 characters and 5 questions a minute for all visitors together. Without a key, `/ask` says that it is disabled and everything else works.

```powershell
$env:GROQ_API_KEY = "<your key>"
python -m clinic serve
```

`GET /codes?q=diabetes` searches the codes and names without AI. It shows no counts, and only terms of at least 10 patients.

## Bad inputs

| # | Bad input | Response |
|---|---|---|
| 1 | HbA1c of 53 mmol/mol | Converted to 7.0% and logged |
| 2 | HbA1c of 48 labelled % | Rejected, because we do not guess the unit |
| 3 | Lab dated 30 February | Rejected |
| 4 | Birth date in 2090 | Blanked. The patient is left out of age questions. |
| 5 | Medication for an unknown patient | Rejected |
| 6 | The same row twice | One kept, one logged as removed |
| 7 | Query aimed at one patient | Refused |
| 8 | Two queries that differ by a few patients | First answered, second refused |
| 9 | A required file or column is missing | Clear message, nothing published |
| 10 | A quotation mark that is never closed | Clear message, nothing published |

## Tests

`python -m pytest -q` runs 432 tests on made-up data, usually in about a minute, or over 3 minutes on a laptop on battery. One warning about `httpx` is harmless. The tests never call Groq: a stand-in plays the model.

## Ask a new question or add a filter

Save a question as a JSON file, such as `my_question.json`, with one or more of these filters:

```json
{"drug": "metformin", "lab": {"code": "4548-4", "op": ">=", "value": 7, "when": "any"}}
```

Then use `python -m clinic run --data <folder> --question my_question.json`, or send the same text to `POST /count`. `GET /catalog` lists the diagnoses, drugs and tests you can use. To add a new kind of filter, follow the four steps in the comment `HOW TO ADD A FILTER` in `clinic/query.py`.

## Put it online (Google Cloud Run)

**Not done yet:** I ran out of time to deploy this project, so it is not online, and the Docker build and the commands below are untested. Nothing else in this README needs them.

Only the code, the lists in `config/` and the finished `out/release/research.duckdb` are uploaded. `.gcloudignore` leaves out everything else: raw CSV files, the secret key, the report and the query log. So use `run` first. In PowerShell, with your own project ID:

```powershell
$P = "<project ID>"; $R = "asia-south1"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com --project $P
$SA = "$(gcloud projects describe $P --format='value(projectNumber)')-compute@developer.gserviceaccount.com"
gcloud projects add-iam-policy-binding $P --member="serviceAccount:$SA" --role="roles/run.builder" --condition=None

# the Groq key, for /ask
gcloud secrets create groq-api-key --replication-policy=automatic --project $P
Read-Host "Groq key" | gcloud secrets versions add groq-api-key --data-file=- --project $P
gcloud secrets add-iam-policy-binding groq-api-key --member="serviceAccount:$SA" --role="roles/secretmanager.secretAccessor" --project $P

gcloud meta list-files-for-upload     # look before you upload: one file from out/, and no other data
gcloud run deploy clinic --source . --project $P --region $R --allow-unauthenticated --max-instances 1 --memory 1Gi --set-secrets "GROQ_API_KEY=groq-api-key:latest"
```

Leave out `--set-secrets` and the three lines about the key to deploy without `/ask`.

**Online, the query guard is weaker:**
- The query history is lost when the instance restarts. Cloud Run also stops an instance that nobody uses for a while. After that, two questions that are too close can both be answered, one before and one after. `--min-instances 1` makes this rarer, but costs money.
- All visitors share one history, so one visitor's questions can block another's. That is also why there is never more than one instance: two would not know each other's answers.
- There is no login, and anyone with the address can ask.

## Project layout

- In `clinic/`, `cli.py`: the four commands. `pipeline.py`: runs the steps and publishes the release.
- `ingest.py`: reads the CSV files and counts every line. `validate.py`: dates, blanks, repeats, unknown patients.
- `units.py`: one unit per lab test. `drugs.py`: generic drug names.
- `privacy.py`: fake IDs, shifted dates, approved columns. `check.py`: the seven checks.
- `query.py`: the questions and their filters. `guard.py`: the only way to get an answer.
- `catalog.py`: the codes and names of at least 10 patients. `ask.py`: from words to filters.
- `report.py`: writes `report.md`. `rowlog.py`: the log of changed and rejected rows.
- `verify.py`: the second program. `api.py`: the query API.
- `break_demo.py`: the ten bad inputs. `sample_data.py`: the made-up dataset. `errors.py`: the error that is safe to show.
- `config/`: units, drug names and everyday medical terms. `Dockerfile`, `.gcloudignore`, `.dockerignore`: for Cloud Run. `questions/`: the research question. `tests/`: the tests.

## Limits

1. The query guard compares pairs only, and it refuses about 1 in 8 ordinary questions.
2. The clean rows must never be shared. About 96% of patients have a combination of diagnoses that nobody else has.
3. The API has no login, so by default it listens on this computer only. Online, the query history is lost at every restart and all visitors share it.
4. Anyone with both the secret key and the raw data can link fake IDs back to patients.
5. `verify` supports HbA1c questions only, finds a drug by its name in the prescription, and says "not supported" for a filter it does not know.
6. `/ask` makes sure that no word is dropped, not that every word is understood. The person has to read the readback.

All limits and the reasons for each choice are in [docs/design.md](docs/design.md). What AI was used for, and what it got wrong, is in [docs/ai_log.md](docs/ai_log.md).

## Data credit

[Coherent Data Set](https://registry.opendata.aws/synthea-coherent-data/), MITRE, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). All patients are synthetic.
