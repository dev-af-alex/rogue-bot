"""Audit recorded decisions without connecting to a phone or a model."""

import argparse
from pathlib import Path

from rogue_bot.application.replay import replay


def print_mismatch(name, action, predicted):
    print(name, action, "=>", predicted)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--ocr", action="store_true", help="Also rerun OCR on retained images")
    args = parser.parse_args()
    counts = replay(args.folder, check_ocr=args.ocr, on_mismatch=print_mismatch)
    print(dict(counts))
