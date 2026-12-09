#!/usr/bin/env python3
"""Merge CSV files into one table, dedupe on a key, and report what changed.

Usage:
  python3 merge_dedupe.py --key email --out merged.csv --report report.md a.csv b.csv c.csv

What it does:
  - unions the columns of every input file (no data silently lost)
  - normalizes the key before comparing (trim, lowercase, optional +tag strip)
  - keeps the first non-empty value per column per key (or the last, with --prefer-last)
  - counts: rows read, bad rows, blank keys, duplicates dropped, field conflicts
  - writes a markdown report you can paste into a message

Exit codes: 0 ok, 1 bad input, 2 unusable arguments.
"""
import argparse
import csv
import sys


def read_rows(path):
    """Read a CSV as dicts. Tries utf-8-sig, falls back to latin-1 (never crashes on one bad byte)."""
    for enc in ("utf-8-sig", "latin-1"):
        try:
            with open(path, newline="", encoding=enc) as fh:
                reader = csv.DictReader(fh)
                if not reader.fieldnames:
                    raise ValueError("no header row")
                return list(reader), [f.strip() for f in reader.fieldnames]
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError("utf-8/latin-1", b"", 0, 1, "cannot decode")


def norm_key(value, strip_plus=False):
    k = (value or "").strip().lower()
    if strip_plus and "@" in k:
        local, _, domain = k.partition("@")
        k = local.split("+", 1)[0] + "@" + domain
    return k


def merge(files, key, strip_plus=False, prefer_last=False):
    stats = {
        "files": [],
        "rows_read": 0,
        "bad_rows": 0,
        "blank_keys": 0,
        "duplicates": 0,
        "conflicts": 0,
    }
    columns = []
    order = []
    merged = {}

    for path in files:
        try:
            rows, fields = read_rows(path)
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            print(f"cannot read {path}: {exc}", file=sys.stderr)
            sys.exit(1)

        for f in fields:
            if f not in columns:
                columns.append(f)

        contributed = 0
        dropped = 0
        for row in rows:
            stats["rows_read"] += 1
            if row.get(None):
                stats["bad_rows"] += 1  # extra cells past the header land under the None key
            k = norm_key(row.get(key), strip_plus)
            if not k:
                stats["blank_keys"] += 1
                continue
            if k in merged:
                stats["duplicates"] += 1
                dropped += 1
                target = merged[k]
            else:
                merged[k] = {}
                order.append(k)
                target = merged[k]
                contributed += 1
            for col, val in row.items():
                if col is None:
                    continue
                val = (val or "").strip()
                if not val:
                    continue
                old = target.get(col, "")
                if not old:
                    target[col] = val
                elif col == key:
                    continue  # same key in different case/spacing is not a conflict
                elif old != val:
                    stats["conflicts"] += 1
                    if prefer_last:
                        target[col] = val
        stats["files"].append({"path": path, "rows": len(rows), "new_keys": contributed, "dropped": dropped})

    return merged, columns, order, stats


def write_csv(path, merged, columns, order):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, restval="", extrasaction="ignore")
        w.writeheader()
        for k in order:
            w.writerow({c: merged[k].get(c, "") for c in columns})


def write_report(path, key, merged, columns, order, stats):
    out = []
    out.append("# Merge report\n")
    out.append(f"- Key: `{key}`")
    out.append(f"- Input files: {len(stats['files'])}")
    out.append(f"- Rows read: {stats['rows_read']}")
    out.append(f"- Unique keys kept: {len(order)}")
    out.append(f"- Duplicates dropped: {stats['duplicates']}")
    out.append(f"- Rows with a blank key (skipped): {stats['blank_keys']}")
    out.append(f"- Ragged rows (extra cells): {stats['bad_rows']}")
    out.append(f"- Field conflicts on the same key: {stats['conflicts']}")
    out.append(f"- Output columns: {', '.join(columns)}\n")
    out.append("## Per file\n")
    out.append("| file | rows | new keys | duplicates dropped |")
    out.append("| --- | --- | --- | --- |")
    for f in stats["files"]:
        out.append(f"| {f['path']} | {f['rows']} | {f['new_keys']} | {f['dropped']} |")
    out.append("")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out))


def main():
    ap = argparse.ArgumentParser(description="Merge CSVs, dedupe on a key, report what changed.")
    ap.add_argument("--key", required=True, help="column to dedupe on, e.g. email")
    ap.add_argument("--out", required=True, help="merged CSV to write")
    ap.add_argument("--report", help="markdown report to write")
    ap.add_argument("--prefer-last", action="store_true", help="later files win field conflicts")
    ap.add_argument("--strip-plus", action="store_true", help="treat a+tag@x.com as a@x.com")
    ap.add_argument("files", nargs="+", help="input CSV files, in priority order")
    args = ap.parse_args()

    merged, columns, order, stats = merge(args.files, args.key, args.strip_plus, args.prefer_last)

    if not order:
        print(f"nothing merged: no row had a non-empty '{args.key}'", file=sys.stderr)
        sys.exit(1)

    write_csv(args.out, merged, columns, order)
    if args.report:
        write_report(args.report, args.key, merged, columns, order, stats)

    print(f"kept {len(order)} unique rows from {stats['rows_read']} read; "
          f"dropped {stats['duplicates']} duplicates, {stats['blank_keys']} blank keys; "
          f"{stats['conflicts']} field conflicts")


if __name__ == "__main__":
    main()
