# Demo script, about 3 minutes

Every command and question is here to copy, so nothing is typed during the recording. The numbers of other questions are not written here, because this repo is public.

## Before recording

- [ ] Laptop plugged in. On battery, `run` took 85 seconds, `verify` 26 and `break` 8. Plugged in, `run` takes 20 to 50 seconds and `verify` about 5.
- [ ] Internet on. The page `/docs` needs it.
- [ ] Notifications off. A large font in the terminal, and a wide window, because the table of `break` is 110 characters wide.
- [ ] No other `serve` is running.
- [ ] Do one practice run of the whole script. Then start again from step 2 with a **new `run`**, because the guard remembers the practice questions. Ask the questions in the order below.
- [ ] Open PowerShell in the project folder and prepare it:

```powershell
Set-ExecutionPolicy -Scope Process RemoteSigned -Force
.venv\Scripts\Activate.ps1
cls
```

- [ ] Never show on screen: the CSV files, the folder `secrets/`, the private log `queries.sqlite`. Do not use `--show-exact`.

## The script

### 1. The problem (0:00)

**Show:** the title of `README.md`, or the empty terminal.

**Say:** "Researchers need answers from patient records, but nobody should learn who a patient is. This project turns four raw files into one private database that gives only counts."

### 2. `run` (0:15)

```powershell
python -m clinic run --data coherent-clinical-data-csv\coherent-clinical-data-csv
```

**Appears:** seven steps with their times, then seven checks that all say `pass`, then:

```
Answer: 66 patients
```

**Say while it works** (if it takes longer than 45 seconds, cut the waiting out of the video): "One command does five steps. It reads the files, checks every row, cleans units and drug names, replaces identities and shifts the dates, and then checks the result."

**Say at the end:** "All seven checks pass, so the release is published. The answer to the research question is 66 patients."

### 3. The report (1:00)

```powershell
Get-Content out\release\report.md -TotalCount 28
```

**Appears:** the answer, a table with the rows in, kept, rejected and removed of each file, and a table with the rows of each rule.

**Say:** "Every row is accounted for. Out of almost 1.5 million lab results, 1,249 exact repeats were removed, and below you see how many rows each cleaning rule changed."

### 4. `verify` (1:15)

```powershell
python -m clinic verify --data coherent-clinical-data-csv\coherent-clinical-data-csv
```

**Appears:**

```
Match
The release and the independent recalculation both count 66 patients.
```

**Say:** "A second program, which shares no code with the first, reads the raw files again. It gets the same answer."

### 5. The API (1:25)

```powershell
python -m clinic serve
```

**Appears:** `The API is ready. Open http://127.0.0.1:8000/docs and press Ctrl+C to stop.`

Open http://127.0.0.1:8000/docs in the browser. Under `POST /count` the research question is already filled in:

```json
{
  "diagnosis": "44054006",
  "drug": "metformin",
  "age_at_first_drug": {"min": 18},
  "lab": {"code": "4548-4", "op": ">", "value": 5.7, "when": "after_first_drug"}
}
```

Press **Execute** and scroll to **Server response**, right below the button. Further down the page there is an **Example Value** with `"count": 0`. That is not the reply, so do not scroll that far.

**Appears:**

```json
{
  "status": "ok",
  "count": 66,
  "message": null
}
```

**Say:** "Researchers send filters, never SQL, and they get only a count. This is the research question, and the answer is 66 again."

### 6. The query guard (1:40)

HbA1c above 6. Click in the box, press Ctrl+A, paste, press **Execute**:

```json
{
  "diagnosis": "44054006",
  "drug": "metformin",
  "age_at_first_drug": {"min": 18},
  "lab": {"code": "4548-4", "op": ">", "value": 6, "when": "after_first_drug"}
}
```

**Appears:** `"status": "ok"` with a count.

HbA1c above 5.8, in the same way:

```json
{
  "diagnosis": "44054006",
  "drug": "metformin",
  "age_at_first_drug": {"min": 18},
  "lab": {"code": "4548-4", "op": ">", "value": 5.8, "when": "after_first_drug"}
}
```

**Appears:**

```json
{
  "status": "refused",
  "count": null,
  "message": "Refused: this answer could reveal a small group."
}
```

**Say:** "This is my own feature. If one answer is 50 and the next one is 46, you can subtract them and learn about 4 people. So the guard remembers earlier answers and refuses a question that is too close to one of them."

### 7. An unknown code (2:10)

```json
{"diagnosis": "0000000"}
```

**Appears:** exactly the same refusal.

**Say:** "This diagnosis code does not exist. The reply is the same, so a refusal does not tell you why."

### 8. Bad inputs (2:20)

Go back to the terminal, press **Ctrl+C**, then:

```powershell
python -m clinic break
```

**Appears:** a table with ten bad inputs, what was expected and what happened. The last line is:

```
10 of 10 handled as expected
```

**Say:** "Here are ten bad inputs on made-up data. A lab result in another known unit is converted. An impossible date is rejected. A question about one patient is refused. And when a quotation mark is never closed, the run stops and nothing is published."

### 9. The end (2:50)

**Say:** "The guard compares pairs of questions only, so a real system would also need a query budget, noise and human review. Thank you for watching."
