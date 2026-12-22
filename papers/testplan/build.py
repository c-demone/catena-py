# SPDX-License-Identifier: AGPL-3.0-only
"""Build the catena test plan: python3 build.py [--screen] [--out DIR]

Needs `pip install typst fonttools`. Redraws the diagrams and icons (figures/make.py),
then typesets the print edition (pages in fours for a saddle-stitched booklet, nothing
printed to the page edge), or with --screen the same plan without the notes pages.
The fonts are in fonts/ (Inter and JetBrains Mono, SIL Open Font License).
"""
import argparse
import datetime
import pathlib
import subprocess
import sys

import typst

HERE = pathlib.Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(HERE / "dist"))
    parser.add_argument("--screen", action="store_true", help="screen edition: no notes pages")
    args = parser.parse_args()
    subprocess.run([sys.executable, str(HERE / "figures" / "make.py")], check=True)
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pdf = out / f"catena-test-plan{'-screen' if args.screen else ''}.pdf"
    typst.compile(
        str(HERE / "testplan.typ"),
        output=str(pdf),
        root=str(HERE),
        font_paths=[str(HERE / "fonts")],
        sys_inputs={"print": "0" if args.screen else "1",
                    "date": datetime.date.today().strftime("%B %Y")},
    )
    print(pdf)


if __name__ == "__main__":
    main()
