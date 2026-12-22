"""Build every PDF this repository ships with a release: python3 papers/build.py --version V --out DIR

- the documentation books typeset from the Markdown docs (papers/handbook/, see its README)
- every booklet in papers/<name>/ that has a build.py (a white paper, a test plan...),
  in each edition the booklet offers (print and screen)
- any other book listed in EXTRA below

Every PDF lands in DIR with the release version in its name, ready to attach to the
release. The release workflow (.github/workflows/docs-pdf.yml) runs this; so can you.
"""
import argparse
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent

# Build scripts outside papers/ that also take --out (paths from the repo root).
EXTRA: list[str] = []


def editions(script: pathlib.Path) -> list[list[str]]:
    """Booklets mark their second edition with --screen (print is the default) or
    --print (screen is the default). Build both."""
    help_text = subprocess.run([sys.executable, str(script), "--help"],
                               capture_output=True, text=True).stdout
    if "--screen" in help_text:
        return [[], ["--screen"]]
    if "--print" in help_text:
        return [[], ["--print"]]
    return [[]]


def with_version(name: str, version: str) -> str:
    stem = name.removesuffix(".pdf")
    # a booklet that already names its version (from pyproject.toml, say) keeps its name
    if version == "dev" or re.search(r"-\d+\.\d+(\.\d+)?([-.][0-9A-Za-z.]+)?(-print|-screen)?$", stem):
        return name
    for edition in ("-screen", "-print"):
        if stem.endswith(edition):
            return f"{stem.removesuffix(edition)}-{version}{edition}.pdf"
    return f"{stem}-{version}.pdf"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", default="dev", help="the release, e.g. 0.8.0 (a leading v is dropped)")
    parser.add_argument("--ref", default=None, help="git ref the docs' links to GitHub point at")
    parser.add_argument("--out", default=str(ROOT / "dist"))
    args = parser.parse_args()
    version = args.version.removeprefix("v")
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    # the documentation books
    handbook = HERE / "handbook" / "build.py"
    if handbook.is_file():
        cmd = [sys.executable, str(handbook), "--version", version, "--out", str(out)]
        if args.ref:
            cmd += ["--ref", args.ref]
        subprocess.run(cmd, check=True)

    # booklets, each in every edition
    scripts = sorted(p for p in HERE.glob("*/build.py") if p.parent.name != "handbook")
    scripts += [ROOT / e for e in EXTRA]
    for script in scripts:
        for flags in editions(script):
            with tempfile.TemporaryDirectory() as tmp:
                subprocess.run([sys.executable, str(script), "--out", tmp, *flags], check=True)
                for pdf in sorted(pathlib.Path(tmp).glob("*.pdf")):
                    target = out / with_version(pdf.name, version)
                    shutil.move(str(pdf), target)
                    print(target)


if __name__ == "__main__":
    main()
