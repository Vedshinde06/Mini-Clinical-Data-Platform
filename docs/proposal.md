# Mini Clinical Data Platform

One command turns four raw patient files into a clean, private database that answers researchers with counts only. **Answer to the research question: 66 patients**, confirmed by a second program that shares no code with the pipeline. Code: https://github.com/Vedshinde06/Mini-Clinical-Data-Platform

## Design

I used Python and DuckDB. `run` does five steps: read the files, check the rows, clean units and drug names, protect privacy, and check the result. It publishes a release only if all seven checks pass. Every row that is rejected or removed is logged with a reason: on the supplied data, 1,249 repeated rows are removed and none are rejected. `python -m clinic break` shows how ten bad inputs are handled. I chose DuckDB because pandas needs more memory and more code per question, and PostgreSQL needs a server, which is hard to start with one command.

## Privacy

Real IDs, names and addresses become fake IDs, made with a secret key that stays out of the repo. All dates of a patient move by the same number of days, and the answer is the same before and after. Only columns on an approved list are released. Before publishing, a leak scan searches all output for real names, addresses and ID numbers. Counts under 10 are refused.

## Several queries that together reveal one person

A made-up example: one question returns 50 and a slightly narrower one returns 46. Both are allowed, but together they expose a group of 4. The brief asks only for an explanation. I also built a guard against this. It remembers which fake patient IDs were behind each answer, and refuses a question if its group differs from an earlier one by 1 to 9 patients. The history is saved, so a restart does not clear it, and every refusal looks the same. The idea came from the data: small changes to the research question gave totals only a few patients apart. A real system would add a query budget per researcher, noise in the answers, and human review.

## Limits

- The guard compares pairs only. Three or more questions together can still reveal a small group.
- It refuses about 1 in 8 ordinary questions, and one person's questions can block another's.
- The clean rows must never be shared: about 96% of patients have a combination of diagnoses that nobody else has.
- Anyone with both the secret key and the raw data can link fake IDs back to patients.
- The second program checks HbA1c questions only.

## What I left out and why

- **Logins and hosting:** the API listens on this computer only, so I spent the time on correct data and privacy.
- **Noise and query budgets:** they need user accounts and a decision on how exact answers must be.
- **An AI model inside the pipeline:** cleaning must give the same result every time.
- **A web page:** the API already has a page to try it, and the page was last on my list.

## AI log

I used AI to explore the data, plan, write code and tests, and review them. The full log is in `docs/ai_log.md` in the repo.

| AI was used for | What it got wrong | What I changed or rejected |
|---|---|---|
| Counting rows | It trusted the database's own count, so rows after a stray quotation mark vanished unseen. | Found with broken files. The program now counts the lines itself and stops if any are lost. |
| Hiding ages over 90 | Its rule missed patients with records after they turned 90, and then missed stop dates. | Found by testing it on the data and listing every released date. It now checks them all. |
| Exploring the data | Its table of patients per step showed two totals fewer than 10 apart, which reveals a small group. | The report shows only the final answer. |
| Checking for missed drugs | It compared words, so a question about estradiol failed because of ethinyl estradiol, another drug. | Found by review. The check now compares ingredients. |
| Planning the query guard | It kept the history in memory, so two servers would not see each other's answers. | Found by review. The history is now read from a saved log for every question. |
| Suggesting bad input rules | It wanted to reject a patient with an impossible birth date. | I rejected that. The date is blanked and the patient stays, so other counts are right. |
