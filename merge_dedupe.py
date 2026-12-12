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
import io
import sys


import re

NULL_TOKENS = {"n/a", "na", "null", "none", "-", "--", "#n/a"}
ID_HINT = re.compile(r"(^|[^a-z])(id|no|num|number|code|ref|invoice|order)([^a-z]|$)", re.I)


def read_rows(path):
    """Read a CSV as dicts, keeping row numbers and every ragged row on record.

    Returns (rows, header, ragged, blank_lines) where rows is [(row_no, dict)].
    A short row is kept with the missing cells empty; a long row's extra cells
    are reported by row number instead of vanishing into a None key.
    """
    for enc in ("utf-8-sig", "latin-1"):
        try:
            with open(path, newline="", encoding=enc) as fh:
                text = fh.read()
                if not text.strip():
                    raise ValueError("empty file")
                try:
                    delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",\t;|").delimiter
                except csv.Error:
                    delimiter = ","
                # Sniffer also guesses quoting, and it guesses doublequote=False on real
                # exports; that splits fields containing "" and shifts whole rows.
                # Take the delimiter from the sniff, keep standard quoting rules.
                reader = csv.reader(io.StringIO(text), delimiter=delimiter,
                                    quotechar='"', doublequote=True,
                                    skipinitialspace=False)
                try:
                    header = [h.strip().lstrip("\ufeff") for h in next(reader)]
                except StopIteration:
                    raise ValueError("no header row")
                if not header:
                    raise ValueError("empty header row")
                rows, ragged, blank = [], [], 0
                for no, cells in enumerate(reader, start=2):
                    if not any((c or "").strip() for c in cells):
                        blank += 1
                        continue
                    if len(cells) < len(header):
                        ragged.append({"row": no, "kind": "short",
                                       "fields": header[len(cells):]})
                    elif len(cells) > len(header):
                        ragged.append({"row": no, "kind": "long",
                                       "fields": cells[len(header):]})
                    rows.append((no, {h: (cells[i] if i < len(cells) else None)
                                      for i, h in enumerate(header)}))
                return rows, header, ragged, blank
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
        "collisions": [],
        "placeholders": {},
        "ragged": [],
        "blank_lines": 0,
    }
    columns = []
    order = []
    merged = {}

    for path in files:
        try:
            rows, fields, ragged, blank = read_rows(path)
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            print(f"cannot read {path}: {exc}", file=sys.stderr)
            sys.exit(1)

        stats["blank_lines"] += blank
        for r in ragged:
            r["file"] = path
            stats["ragged"].append(r)
        id_cols = [f for f in fields if ID_HINT.search(f)]

        for f in fields:
            if f not in columns:
                columns.append(f)

        contributed = 0
        dropped = 0
        for no, row in rows:
            stats["rows_read"] += 1
            for col, val in row.items():
                t = (val or "").strip().lower()
                if t in NULL_TOKENS:
                    stats["placeholders"][t] = stats["placeholders"].get(t, 0) + 1
            k = norm_key(row.get(key), strip_plus)
            if not k:
                stats["blank_keys"] += 1
                continue
            if k in merged:
                stats["duplicates"] += 1
                dropped += 1
                target = merged[k]
                for idc in id_cols:
                    new_v = (row.get(idc) or "").strip()
                    old_v = (target.get(idc) or "").strip()
                    if new_v and old_v and new_v.lower() != old_v.lower():
                        stats["collisions"].append(
                            {"key": k, "col": idc, "kept": old_v, "dropped": new_v, "row": no})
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
    out.append(f"- Ragged rows: {len(stats['ragged'])}")
    for r in stats["ragged"]:
        if r["kind"] == "short":
            out.append(f"  - row {r['row']}: short, missing columns kept empty: {', '.join(r['fields'])}")
        else:
            out.append(f"  - row {r['row']}: {len(r['fields'])} extra cells dropped: {', '.join(map(str, r['fields']))}")
    if stats["blank_lines"]:
        out.append(f"- Blank lines skipped: {stats['blank_lines']}")
    out.append(f"- Field conflicts on the same key: {stats['conflicts']}")
    if stats["collisions"]:
        by_key = {}
        for c in stats["collisions"]:
            by_key.setdefault(c["key"], []).append(c)
        rows_hit = {(c["key"], c["row"]) for c in stats["collisions"]}
        out.append(f"- Key collisions (same key, different identifier): {len(by_key)} keys "
                   f"across {len(rows_hit)} dropped rows, {len(stats['collisions'])} conflicting fields")
        for k, items in by_key.items():
            seen, parts = set(), []
            for c in items:
                sig = (c["col"], c["kept"], c["dropped"])
                if sig in seen:
                    continue
                seen.add(sig)
                parts.append(f"{c['col']} {c['kept']} vs {c['dropped']}")
            out.append(f"  - {k}: " + "; ".join(parts))
        out.append("  - a key collision means the dedupe key is not unique per record; "
                   "pick a key that is, or those rows are separate records and one is being lost")
    if stats["placeholders"]:
        extra = ", ".join(f"{k} x{v}" for k, v in sorted(stats["placeholders"].items()))
        out.append(f"- Placeholder values kept as-is (treated as data): {extra}")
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
    ap.add_argument("--out", "-o", required=True, help="merged CSV to write")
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
          f"{stats['conflicts']} field conflicts; {len(stats['ragged'])} ragged rows; "
          f"{len({c['key'] for c in stats['collisions']})} key collisions")
    seen = set()
    for c in stats["collisions"]:
        sig = (c["key"], c["col"], c["kept"], c["dropped"])
        if sig in seen:
            continue
        seen.add(sig)
        print(f"  COLLISION {c['key']}: {c['col']} {c['kept']} vs {c['dropped']}", file=sys.stderr)


if __name__ == "__main__":
    main()
