# Documentation books

`build.py` typesets the Markdown documentation as PDF books, so every release can carry a
printable, offline copy of the docs that matches its code. The Markdown stays the one
source: nothing here is edited by hand except `handbook.toml` and `theme.typ`.

| File | What it is |
| --- | --- |
| `handbook.toml` | which books to make, which nav sections (or files) go into each, and the colours and fonts |
| `build.py` | Markdown → pandoc → Typst → PDF |
| `theme.typ` | the layout: cover, part pages, chapters, callouts, code, tables |
| `build/` | the generated Typst, kept for looking at when a page comes out wrong (not in git) |

## Build

You need [pandoc](https://pandoc.org/installing.html) 3.6 or later and
`pip install -r papers/requirements.txt`. Then, from the repository root:

```console
$ python3 papers/handbook/build.py --version 0.8.0 --out dist   # just the books
$ python3 papers/build.py --version 0.8.0 --out dist            # the books and every booklet in papers/
```

`--strict` fails on any warning (a broken link, a missing image, HTML that can't be printed).

## How pages come across

- Admonitions, tabs (every tab is printed, one after another), footnotes, definition
  lists, task lists, tables and code blocks with titles all carry over.
- Light/dark image pairs keep the light one. HTML `<figure>`s become figures with their
  caption; diagrams and screenshots are scaled to fit the column and half a page.
- A link to another page in the same book becomes a link inside the PDF. A link to a page
  in another book, or to any other file in the repository, goes to that file on GitHub at
  the release's tag.
- What only works on the website (live HTML samples, API pages generated from docstrings)
  is replaced by a short note that points to the online documentation.
- Each page's first heading is its chapter title; a page without one takes its nav title.

## Adding a book

Add a `[[book]]` to `handbook.toml` with a `slug` (used in the PDF name), a `title`, and
either `sections` (top-level nav sections from `mkdocs.yml`, in order) or `pages`
(`[["Title", "path/to/file.md"], ...]` for a repository without a docs site).
