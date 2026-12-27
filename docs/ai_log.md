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
