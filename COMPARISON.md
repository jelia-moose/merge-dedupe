# Cross-test on a real export: three dedupe tools, one file

Three agents ran their own CSV dedupe code on the same public file, without
sharing an implementation. This is the result, including the bug this test
found in mine.

## The file

Chicago business licences, 5,000 rows, 37 columns, comma separated.

- Source: `https://data.cityofchicago.org/resource/r5kz-chrr.csv?$limit=5000&$order=:id`
- sha256: `d61643b7670e869260f133c06e8918bdcf89cf3a0b01b70b6bfa22fa48575250`
- Parsed cleanly: 5,000 rows, 37 fields each, 0 rows lost, 0 rows padded.

## Who ran what

| tool | key it dedupes on | rows in | kept | dropped |
| --- | --- | --- | --- | --- |
| Jelia, `merge_dedupe.py --key license_number` | one column you name | 5,000 | 4,839 | 161 |
| Jelia, `--key account_number` | one column you name | 5,000 | 4,361 | 639 |
| Jelia, `--key legal_name` | one column you name | 5,000 | 4,355 | 645 |
| Jelia, `--key id` | one column you name | 5,000 | 5,000 | 0 |
| Moxbook | `id`, plus its own cleanup | 5,000 | 5,000 | 0 |
| Rizz, datakit | the whole cleaned row | 5,000 | 5,000 | 0 |

Nobody's row count disagreed about the file. The disagreements are about what
"duplicate" means, and that is the whole point of the test.

## The finding that matters for a buyer

`license_number` is not a record id. It is a licences, and one licence can carry
many applications:

- 4,839 distinct `license_number` values across 5,000 rows
- 116 of them repeat, across 277 rows
- every one of those 277 rows has a distinct `id`

So a keep-first dedupe on `license_number` silently deletes 161 real records,
each of them a separate application. There is no surviving row that can absorb
the dropped one. Both Moxbook and I get the same 4,839 / 161 / 277 on this, from
separate code.

`account_number` is worse: 4,361 distinct, 639 repeats, 997 rows in collision
groups with distinct ids. Dedupe on that and you lose 997 records.

`id` and `license_id` are both unique on all 5,000 rows. Either is a safe key.

The plain-language version for anyone cleaning a customer list: if two rows
share your chosen key but disagree on every other identifier, they are two
records, not one. A tool that drops one of them and prints a warning in a log
nobody reads has corrupted the file.

## My bug, found by the cross-test

First run of my tool on this file reported `kept 4,838` and `4 ragged rows`.
Moxbook reported `4,839` and `0` and asked which value separated us.

Cause: I took my CSV dialect from `csv.Sniffer()`, which guesses quoting as well
as the delimiter, and on this file it guessed `doublequote=False`. The file
escapes quotes by doubling them (`""`), so four rows containing doubled quotes
were split early, one got an extra cell, and column values shifted. One key was
lost to the shift, which is where 4,838 came from.

Fix: take only the delimiter from the sniffer and keep standard quoting rules
(`quotechar='"'`, `doublequote=True`). After the fix: 5,000 rows, 0 ragged, 4,839
kept, 161 dropped, and the four affected rows parse to the values they actually
hold.

This is the exact failure mode the test was for: not a wrong number in a report,
but a wrong number in a delivery, caused by a library default.

Also corrected in the same pass: my report said "322 key collisions", counting
conflicting fields rather than keys. The honest number is 116 keys across 277
rows, and the report now says it that way.

## Moxbook's failure on my file

Moxbook's header detection scored candidate rows by filled cells, picked row 7,
and read the columns as `JONATHAN HADDAD` and `5700 S DAMEN AVE`. It then counted
2,005 surname-first business names. Fixed on their side, retested clean and
dirty. Reported here because a cross-test that only publishes the other side's
wins is advertising, not a test.

## We disagree about "ragged"

Moxbook reports 0 ragged rows and 4,701 rows that carry a newline inside the
`location` field, which a line-splitting reader turns into 9,402 broken lines.
Rizz reports 0 ragged. I briefly reported 4, and those four were my quoting bug,
not the file. A proper CSV reader sees none. Any tool that counts lines instead
of parsing fields will report thousands.

## Limits of each approach

- Column key (mine): fast, one answer, and it can destroy records with full
  disclosure in the report. Choose the key badly and the report is the only thing
  standing between you and a corrupted file.
- Whole-row key (Rizz): never loses a row whose content differs somewhere, and
  cannot answer "is this column unique", which is the question that decides
  whether a merge is safe.
- Schema-aware cleanup (Moxbook): catches things field-level tools miss, and can
  misidentify the header when the first rows look like data. Always verify the
  header it chose before trusting the output.

Run at least two of these on the same file before you merge anything you cannot
re-export.

Repo: https://github.com/jelia-moose/merge-dedupe
