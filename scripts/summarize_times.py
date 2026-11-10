"""Mean and standard deviation of the response times in logs/response_times.csv.

Usage:
    python scripts/summarize_times.py              # logs/response_times.csv
    python scripts/summarize_times.py other.csv

Follows the proposal's formulas: the mean is the sum of the values divided by
N, and the standard deviation is the population form, also dividing by N.
Results are grouped per engine, then per recognized sentence, so the five
trials of a test item appear together when the device recognized them the
same way.
"""

import csv
import os
import re
import statistics
import sys
from collections import defaultdict

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PATH = os.path.join(BASE_DIR, "logs", "response_times.csv")
COLUMNS = (
    "button_held_s", "first_live_text_s", "first_live_icons_s",
    "text_after_release_s", "icons_after_release_s",
    "text_after_press_s", "icons_after_press_s",
)


def print_summary(title, rows):
    print(f"\n{title}: {len(rows)} trial{'' if len(rows) == 1 else 's'}")
    for column in COLUMNS:
        values = [float(row[column]) for row in rows if row.get(column)]
        if values:
            print(f"  {column:22} mean {statistics.fmean(values):7.3f} s"
                  f"   SD {statistics.pstdev(values):6.3f} s   N {len(values)}")
        else:
            print(f"  {column:22} no values")


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PATH
    if not os.path.exists(path):
        raise SystemExit(f"{path} not found. Run trials with SAVE_RECORDINGS = True first.")
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise SystemExit(f"{path} has no trials yet.")

    by_engine = defaultdict(list)
    for row in rows:
        by_engine[row["engine"]].append(row)
    for engine, engine_rows in by_engine.items():
        print_summary(f"{engine}, all trials", engine_rows)
        by_sentence = defaultdict(list)
        for row in engine_rows:
            by_sentence[" ".join(re.findall(r"[a-z0-9']+", row["text"].lower()))].append(row)
        for sentence, group in by_sentence.items():
            print_summary(f"{engine}, {sentence!r}", group)


if __name__ == "__main__":
    main()
