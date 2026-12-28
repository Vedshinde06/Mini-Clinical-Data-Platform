# AI log

What AI was used for in this project, what it got wrong, and how we found out.

| AI was used for | What it got wrong | How it was found and what changed |
|---|---|---|
| Exploring the data and computing the answer two ways | Its step-by-step patient table showed two totals fewer than 10 apart, which reveals a small group | The report shows only the final answer, never the steps |
| Suggesting bad input rules | It first proposed rejecting an impossible birth date outright | We blank the date and keep the patient, so other counts stay correct |
| Comparing technologies | Nothing found wrong | We rejected pandas and PostgreSQL |
| Row numbering and accounting | It trusted DuckDB's own count, so rows swallowed by a stray quote vanished with nothing logged | Found by reviewing with deliberately broken files. We now count the lines ourselves and stop if any are lost. |
| Choosing value ranges | The rule gave four tests a range of 0 to 0, which would reject every real value in another folder | Found by checking the rule against the data before using it. The upper limit is now at least 100. |
| Heart trace values | It assumed they were lists of numbers, but half are embedded images that a text scan cannot read | All text over 200 characters is now withheld |
| Listing the ingredients of brand names | Two entries in the plan kept a salt, `norethindrone acetate` and `estradiol valerate`, although salts are removed from every other drug | Found by checking the list against our own rule. Both now use the base ingredient. |
| Writing the unit rules in SQL | Its first version reused a column alias that DuckDB does not allow there, so almost every unit test failed | Found by running the tests. The list of tests is now joined first, which is also easier to read. |
| Counting the lines of a file | Its first version took 1.7 seconds on the largest file, against a target of under one | Found by timing it on the supplied data. It now does less work per line and takes about 0.95 seconds. |
| Handling an empty prescriptions file | It added a guard for this case without a test | Found by re-reading its own code. A test was added, and it fails when the guard is taken out. |
| Working out ages | The plan did not say how, and the obvious DuckDB function makes people born on 29 February turn 18 a day early | Found by testing that date before building. We compare month and day ourselves. |
| Hiding ages over 90 | The first rule missed patients with records after they turned 90 | Found by testing the rule on the data. The rule now checks every date. |
| Hiding ages over 90, second look | The corrected rule still skipped stop dates, which the release also shows | Found by asking which released dates the rule did not cover. Stop dates now count too. |
| Building the patients table | It used `SELECT *`, so the raw ethnicity column was released instead of the protected one, because SQL ignores capitals in names | Found by the tests for approved columns and small groups. Every column is now listed by name. |
| Writing the tests for dates and questions | Two rules had no real test: shifting the stop date of a diagnosis, and a high result that follows a different drug | Found by breaking each rule on purpose and seeing that no test failed. Both cases were added. |
| Writing the messy test data | Two wrong rules went unnoticed, because one patient was lost and another gained, so the total stayed the same | Found by breaking each rule on purpose. Those rules now have a second patient. |
| Writing the independent check | It left out rows with blank extra columns, which the pipeline keeps | Found by comparing both programs on random messy files. They now agree on the same patients in all of them. |
| Stopping a run with Ctrl+C | The program called it an unexpected error, because DuckDB reports it in its own way | Found by pressing Ctrl+C during a real run. It now prints "Stopped." |
| Testing the checks | No test noticed an extra released row, or an address that only starts the same | Found by breaking each check on purpose. Both cases were added. |
| Deciding which values the leak scan must never see | It treated every passport and licence as certain, so a placeholder such as `unknown` stopped a good run | Found by review. A single word without a digit is now only a warning. |
| Checking that no prescription is missed | The check compared words, so a question about estradiol failed because of ethinyl estradiol, another ingredient | Found by review. The check now looks at the ingredients of the prescription too. |
| Limiting what a question may hold | The question model let half a character through, and the database then stopped with an error | Found by trying strange values before building the API. The length limit now makes the model refuse it, and a test covers it. |
| Writing the API tests | One test used a very long text as its own name, which Windows does not allow. Two sample questions were so close that the coming query guard would refuse one | Found by running the tests and by reading the next task. Both were changed. |
| Testing Ctrl+C on the API | Its first test said that the server did not stop, but the test itself had Ctrl+C switched off | Found by checking the test before changing the code. The server stops at once. |
| Keeping the tests fast | Its new tests repeated the same work, and the suite once took over a minute | Found by timing it. They now share one dataset and one demo run. |
| Planning the query guard | The plan kept the history in memory, so two servers on one release would not see each other's answers | Found by review before building. The history is now read from the log for every question. |
| Testing the query guard with many threads | The test still passed when the line that makes the second server wait was taken out | Found by breaking each rule on purpose. A new test asks the second server at the worst moment, and it notices. |
| Testing the message for a reversed age range | Its first API test checked only the name of the field, not the message | Found by re-reading the test before the fix. A second test now checks the message. |
| Looking for a way around the query guard | Its first example with three questions was refused, because one was close to the answer of `run`, so the guard looked stronger than it is | Found by asking why it was refused. With more made-up patients all three were answered and showed a group of 3. The limit is in the design. |
| Checking the values in a question | Ages had to be real numbers, but a lab value of `true` still counted as 1.0 | Found by review. A lab value must now be a number too. |
| Writing the design | It gave the number of patients in two small side remarks, and a sentence about the filters hinted at the answers of other questions | Found by checking every number before the final version. All three are gone. |
| Writing the setup steps | One line in the README asks a question in a real window, and that question takes the next pasted line as its answer. The test in a fresh copy could not show this. | Found by re-reading the steps. The line no longer asks. |
| Writing the demo script | The part of the report shown on screen ended with the heading "Drug names not recognised", as if there were some | Found by rehearsing the script. It now stops before that heading. |
| Reviewing the finished project: drug names | Our rules knew only the spellings of the supplied data. With metformin written in ten other ways, eight patients were missed and all seven checks still passed | Found by making up new spellings and comparing `run` with `verify`. A known ingredient inside an unknown name now counts, and Glucophage is on the brand list. |
| Fixing the drug names | Its first version of the fix lost the second drug of a combination, glipizide | Found by an existing test. Each part of a name is now looked at by itself. |
| Reviewing the finished project: lab limits | Its rule of three times the highest supplied value rejected results that very sick patients do have, such as an ALT of 1500 or a glucose of 750 | Found by trying high values. The upper limits of 52 tests are now ten times higher. HbA1c, globulin and total protein stay strict. |
| Rehearsing a new filter for the live call | `verify` ignored a filter that it did not know and reported a mismatch | Found by adding a filter for sex in a copy of the project. It now says "not supported". |
| Building `/ask` | Its first list of allowed words let "more than one HbA1c above 7" and "HbA1c above 7 at start" through, although the filters cannot express them | Found by reading the list again before writing the tests. A comparison now counts only as a whole and next to a number. |
| Writing the lab units for `/ask` | It compared the unit word by word, so "mmHg" would not have matched "mm[Hg]" | Found by going through ordinary questions before testing. The brackets are now ignored. |

**AI inside the product.** `/ask` uses a language model at Groq to turn a question in words into filters. It never sees data and never counts. All automatic tests use a stand-in for the model.
