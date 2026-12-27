"""Made-up rows that break every rule. Most sit on a patient whose place in the answer depends on that rule."""

from pathlib import Path

from clinic.sample_data import condition, lab, medication, patient

DIRTY: dict[str, list[dict[str, str]]] = {"patients": [], "conditions": [], "medications": [], "observations": []}
LATER = "2013-01-01T10:00:00Z"                                # after the metformin of 2012-06-01


def add(n: int, who: dict | None = None, diagnosis: dict | None = None, drug: dict | None = None,
        test: dict | None = None) -> None:
    """Add patient n, who counts towards the research answer unless one of the changes prevents it."""
    DIRTY["patients"].append(patient(n, **(who or {})))
    DIRTY["conditions"].append(condition(n, **(diagnosis or {})))
    DIRTY["medications"].append(medication(n, **(drug or {})))
    DIRTY["observations"].append(lab(n, **{"DATE": LATER, **(test or {})}))


# These patients count. A program that treats the bad row in the wrong way loses them.
add(101)
DIRTY["observations"].append(lab(101, DATE=LATER))                                        # exact_repeat
add(102)
DIRTY["patients"].append(patient(102, BIRTHDATE="2005-01-01"))                            # conflicting_patient
add(103, drug={"STOP": "someday"})                                                        # bad_stop_date
add(104, drug={"STOP": "2012-05-01T09:00:00Z"})                                           # stop_before_start
add(105, who={"DEATHDATE": "1901-02-30"})                                                 # bad_death_date
add(106, who={"DEATHDATE": "2090-01-01"})                                                 # bad_death_date
add(107, who={"DEATHDATE": "2012-12-01"})                                                 # after_death
add(108)
DIRTY["medications"].append(medication(108, START="1901-01-01T09:00:00Z"))                # before_birth
add(109, test={"VALUE": "53", "UNITS": "mmol/mol"})                                       # unit_converted
add(110, who={"BIRTHDATE": "1994-06-01"})                                                 # 18 on the day itself
add(111, who={"BIRTHDATE": "1996-02-29"}, drug={"START": "2014-03-01T09:00:00Z"}, test={"DATE": "2015-01-01"})
COUNTED = 11

# These patients do not count. A program that lets the bad row through gains them.
add(120, who={"BIRTHDATE": "2090-01-01"})                                                 # bad_birth_date
add(121, who={"BIRTHDATE": "1899-12-31"})
add(122, who={"BIRTHDATE": "1980-02-30"})
add(123, who={"DEATHDATE": "1901-01-01"})                                                 # death_before_birth
add(124, test={"DATE": "2013-02-30T10:00:00Z"})                                           # bad_date
add(125, test={"DATE": "07-04-2013"})
add(126, test={"DATE": "2090-01-01T10:00:00Z"})                                           # future_date
add(127, diagnosis={"START": "1901-01-01"})                                               # before_birth
add(128, test={"DATE": ""})                                                               # blank_required
add(129, drug={"CODE": ""})
add(130, test={"VALUE": ""})
add(131, who={"BIRTHDATE": "2005-01-01"})
DIRTY["patients"].append(patient(131))                                                    # conflicting_patient
add(132, test={"UNITS": ""})                                                              # unit_unknown
add(133, test={"UNITS": "stones"})
add(134, test={"VALUE": "48"})                                                            # value_out_of_range
add(135, test={"VALUE": "250", "UNITS": "mmol/mol"})
add(136, test={"VALUE": "36", "UNITS": "mmol/mol"})                                       # 5.4%
add(137, test={"VALUE": "38.8", "UNITS": "mmol/mol"})                                     # 5.701%, rounded to 5.7%
add(138, test={"VALUE": ">14"})                                                           # value_not_numeric
add(139, test={"VALUE": "NaN"})
add(140, test={"VALUE": "inf"})
add(141, drug={"START": "2012-02-30T09:00:00Z"})                                          # bad_date
add(142, drug={"START": "1901-01-01T09:00:00Z"})                                          # before_birth
add(143, who={"BIRTHDATE": "1996-02-29"}, drug={"START": "2014-02-28T09:00:00Z"}, test={"DATE": "2015-01-01"})
add(144, who={"BIRTHDATE": "1994-06-02"})                                                 # 18 a day later
DIRTY["conditions"].append(condition(145))                                                # unknown_patient
DIRTY["medications"].append(medication(145))
DIRTY["observations"].append(lab(145, DATE=LATER))

# A second patient for two rules above, because one lost and one gained patient would leave the same total.
add(147, who={"BIRTHDATE": "2005-01-01"})
DIRTY["patients"].append(patient(147))                                                    # conflicting_patient
add(148, diagnosis={"START": "1901-01-01"})                                               # before_birth

# These rows cannot change the answer. They are here so that every rule appears.
DIRTY["patients"].append(patient(146, Id=""))                                             # blank_required
DIRTY["observations"] += [
    lab(1, CODE="1742-6", VALUE="20", UNITS="[iU]/L"),                                    # unit_spelling
    lab(1, CODE="10834-0", VALUE="2.7", UNITS="g/L"),                                     # unit_label_fixed
    lab(1, CODE="2885-2", VALUE="68.6", UNITS="g/dL"),                                    # unit_value_rescaled
    lab(1, CODE="29303009", VALUE="0.038 " * 100, UNITS="", TYPE="text"),                 # value_withheld
    lab(1, CODE="0000-0"),                                                                # test_not_listed
]
DIRTY["medications"].append(medication(1, CODE="1", DESCRIPTION="Sampledrug 5 MG Oral Tablet"))    # drug_not_recognised

# The only HbA1c result of these patients is a line that add_broken_lines writes. Only 153, 154 and 155 count.
for number in range(150, 156):
    add(number)
    DIRTY["observations"].pop()
BROKEN_LINES = [
    b'2013-01-01,sample-patient-0150,v,4548-4,HbA1c,9.0,%',                               # wrong_column_count
    b'2013-01-01,sample-patient-0151,v,4548-4,Hb\xffA1c,9.0,%,numeric',                   # unreadable_row
    b'2013-01-01,sample-patient-0152,v,4548-4,"HbA1c" test,9.0,%,numeric',                # unreadable_row
    b'',                                                                                  # a blank line is not a row
    b'2013-01-01,sample-patient-0153,v,4548-4,"HbA1c, ""total""",9.0,%,numeric',
    b' 2013-01-01 , "sample-patient-0154",v,4548-4,HbA1c, 9.0 ,%,numeric',
    b'2013-01-01,sample-patient-0155,v,4548-4,HbA1c,9.0,%,numeric,,,',                    # extra columns, all blank
]
COUNTED += 3

DIRTY_ANSWER = 21 + COUNTED                                   # 21 in the plain sample


def add_broken_lines(folder: Path) -> None:
    """Put the broken lines in observations.csv, and give it a byte-order mark and Windows line endings."""
    path = folder / "observations.csv"
    header, *rows = path.read_bytes().splitlines()
    path.write_bytes(b"\xef\xbb\xbf" + b"\r\n".join([header, *BROKEN_LINES, *rows]) + b"\r\n")
