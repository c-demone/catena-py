"""Typeset the project's Markdown docs as PDF books.

    python3 papers/handbook/build.py [--version V] [--ref REF] [--out DIR] [--book SLUG]

Reads handbook.toml next to this file. Each [[book]] there names the sections of the
MkDocs nav (or a plain list of Markdown files) that go into it. Every page goes through
pandoc into Typst, and theme.typ lays the book out in the project's colours and fonts.

Needs pandoc 3.6 or later on the PATH and `pip install -r papers/requirements.txt`.

How a page is converted:

1. Text clean-up for what MkDocs understands and pandoc doesn't: admonitions and tabs
   become fenced divs, snippets are pulled in, light/dark image pairs keep the light one,
   HTML figures become plain images with captions, the few HTML widgets become Typst calls.
2. pandoc reads the result into its syntax tree (JSON).
3. The tree is fixed up here: one chapter heading per page, heading labels that are
   unique across the book, links between pages turned into links inside the PDF (or to
   the file on GitHub when the page is in another book), images resolved against the repo.
4. pandoc writes the tree out as Typst, and the book's main file includes each chapter.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tomllib
import unicodedata

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent          # the repository
BUILD = HERE / "build"             # generated Typst (not kept in git)

PANDOC_IN = ("markdown+lists_without_preceding_blankline+pipe_tables+task_lists+footnotes"
             "+definition_lists+fenced_divs+raw_attribute+backtick_code_blocks"
             "-citations-tex_math_dollars-tex_math_single_backslash-subscript-superscript"
             "-yaml_metadata_block-raw_tex-implicit_header_references-smart")
IMAGE_TYPES = {".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp"}

warnings: list[str] = []


def warn(msg: str) -> None:
    warnings.append(msg)


# ── Configuration and the nav ───────────────────────────────────────────────

class _Loader:
    """A YAML loader for mkdocs.yml that ignores the `!!python/name:` tags."""

    @staticmethod
    def load(text: str):
        import yaml

        class L(yaml.SafeLoader):
            pass

        def ignore(loader, suffix, node):
            return None

        L.add_multi_constructor("tag:yaml.org,2002:python/", ignore)
        L.add_multi_constructor("!", ignore)
        return yaml.load(text, Loader=L)


def read_nav(mkdocs_file: pathlib.Path) -> tuple[pathlib.Path, list[tuple[str, list[tuple[str | None, str]]]]]:
    """The MkDocs nav as [(section title, [(page title or None, path), ...]), ...].

    A top-level page is a section with one page; nested groups are flattened in order.
    """
    conf = _Loader.load(mkdocs_file.read_text())
    docs_dir = mkdocs_file.parent / conf.get("docs_dir", "docs")
    sections = []

    def flatten(items):
        pages = []
        for item in items:
            if isinstance(item, str):
                pages.append((None, item))
            elif isinstance(item, dict):
                for title, value in item.items():
                    if isinstance(value, str):
                        pages.append((title, value))
                    elif isinstance(value, list):
                        pages.extend(flatten(value))
        return pages

    for item in conf.get("nav", []):
        if isinstance(item, str):
            sections.append((None, [(None, item)]))
        else:
            for title, value in item.items():
                if isinstance(value, str):
                    sections.append((title, [(title, value)]))
                else:
                    sections.append((title, flatten(value)))
    return docs_dir, sections


# ── Step 1: text clean-up ───────────────────────────────────────────────────

FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")
ADMONITION = re.compile(r'^(\s*)(!!!|\?\?\?\+?)\s+([\w-]+)(?:\s+"(.*)")?\s*$')
TAB = re.compile(r'^(\s*)===\+?\s+"(.*)"\s*$')
SNIPPET = re.compile(r'^(\s*)-{1,}8<-{1,}\s+"([^"]+)"\s*$')
MKDOCSTRINGS = re.compile(r"^:::\s+([\w.]+)\s*$")


def typst_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def raw_typst(code: str) -> str:
    """Inline Typst inside Markdown (pandoc raw attribute)."""
    ticks = "``" if "`" in code else "`"
    return f"{ticks}{code}{ticks}{{=typst}}"


def indent_of(line: str) -> int:
    return len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip(" "))


def strip_front_matter(text: str) -> str:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1 and re.match(r"^[\w-]+:", text[4:end].strip() or "x:"):
            return text[end + 5:]
    return text


def snippet_part(text: str, section: str | None) -> str:
    """`file:name` takes the lines between `[start:name]` and `[end:name]` markers;
    `file:3:9` takes lines 3 to 9."""
    if not section:
        return text
    lines = text.splitlines()
    if re.fullmatch(r"\d+(:\d+)?", section):
        a, _, b = section.partition(":")
        return "\n".join(lines[int(a) - 1:int(b) if b else None])
    out, on = [], False
    for line in lines:
        if f"[start:{section}]" in line:
            on = True
            continue
        if f"[end:{section}]" in line:
            on = False
            continue
        if on:
            out.append(line)
    return "\n".join(out)


def pull_snippets(text: str, depth: int = 0) -> str:
    """pymdownx.snippets: `--8<-- "path"` lines, paths from the repo root."""
    out = []
    for line in text.splitlines():
        m = SNIPPET.match(line)
        if m and depth < 3:
            name, section = m.group(2), None
            if not (ROOT / name).is_file() and ":" in name:
                name, section = name.split(":", 1)
            path = ROOT / name
            if path.is_file():
                inner = snippet_part(path.read_text(), section)
                inner = pull_snippets(inner, depth + 1)
                out.extend(m.group(1) + l if l else l for l in inner.splitlines())
            else:
                warn(f"snippet not found: {m.group(2)}")
        else:
            out.append(line)
    return "\n".join(out)


class Masker:
    """Hides fenced code blocks and code spans from the text clean-up, so nothing inside
    code is ever rewritten."""

    def __init__(self):
        self.store: list[list[str] | str] = []

    def mask_fences(self, lines: list[str]) -> list[str]:
        out, i = [], 0
        while i < len(lines):
            m = FENCE.match(lines[i])
            if not m:
                out.append(lines[i]); i += 1; continue
            indent, fence, info = m.group(1), m.group(2), m.group(3).strip()
            j = i + 1
            while j < len(lines):
                c = FENCE.match(lines[j])
                if c and c.group(2)[0] == fence[0] and len(c.group(2)) >= len(fence) and not c.group(3).strip():
                    break
                j += 1
            body = [l[len(indent):] if l.startswith(indent) else l.lstrip() for l in lines[i + 1:j]]
            lang, title = self.info(info)
            block = []
            if title:
                block += ["```{=typst}", f"#code-title({typst_str(title)})", "```", ""]
            runs = [len(r) for b in body for r in re.findall(r"`+", b)]
            ticks = "`" * max(3, max(runs, default=0) + 1)
            block += [ticks + lang] + body + [ticks]
            self.store.append(block)
            out.append(f"{indent}\x00F{len(self.store) - 1}\x00")
            i = j + 1
        return out

    @staticmethod
    def info(info: str) -> tuple[str, str | None]:
        """```` ```yaml title="x" linenums="1" ```` → ("yaml", "x")."""
        info = info.strip().strip("{}").strip()
        title = None
        m = re.search(r'title="([^"]*)"', info)
        if m:
            title = m.group(1)
        lang = info.split()[0].lstrip(".") if info else ""
        if "=" in lang:
            lang = ""
        return re.sub(r"[^\w+#-]", "", lang), title

    def mask_spans(self, line: str) -> str:
        def keep(m):
            self.store.append(m.group(0))
            return f"\x00S{len(self.store) - 1}\x00"
        return re.sub(r"(`+)(?!\{).+?(?<!`)\1(?!`)", keep, line)

    def unmask(self, text: str) -> str:
        def lines_of(m):
            indent, n = m.group(1), int(m.group(2))
            return "\n".join(indent + l if l else l for l in self.store[n])
        text = re.sub(r"^([ \t]*)\x00F(\d+)\x00$", lines_of, text, flags=re.M)
        for _ in range(3):  # spans can sit inside spans' replacements only once, but be safe
            text = re.sub(r"\x00S(\d+)\x00", lambda m: self.store[int(m.group(1))], text)
        return text


def blocks_to_divs(lines: list[str]) -> list[str]:
    """Admonitions and tabs (indented bodies) → pandoc fenced divs, recursively."""
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        a, t = ADMONITION.match(line), TAB.match(line)
        if not (a or t):
            out.append(line); i += 1; continue
        base = indent_of(line)
        j = i + 1
        while j < len(lines) and (not lines[j].strip() or indent_of(lines[j]) >= base + 4):
            j += 1
        body = lines[i + 1:j]
        while body and not body[-1].strip():
            body.pop()
        body = [l.expandtabs(4)[base + 4:] if l.strip() else "" for l in body]
        body = blocks_to_divs(body)
        pad = " " * base
        if a:
            kind, title = a.group(3).lower(), a.group(4)
            attrs = f'.admonition kind="{kind}"'
            if title is not None:
                attrs += f' title="{title.replace(chr(34), chr(39))}"'
        else:
            attrs = f'.tab title="{t.group(2).replace(chr(34), chr(39))}"'
        out += ["", f"{pad}:::::: {{{attrs}}}", ""]
        out += [pad + l if l else "" for l in body]
        out += ["", f"{pad}::::::", ""]
        i = j
    return out


KEY_NAMES = {"cmd": "Cmd", "ctrl": "Ctrl", "shift": "Shift", "alt": "Alt", "opt": "Option",
             "option": "Option", "enter": "Enter", "esc": "Esc", "tab": "Tab", "space": "Space"}
EMOJI = {"octicons-arrow-right-24": "→", "material-check": "✓", "material-close": "✗",
         "material-arrow-right": "→"}


def clean_inline(line: str) -> str:
    """HTML and MkDocs-only inline syntax on one line (code spans already hidden)."""
    # Lux status pills: <span class="lux-pill now">Phase 1</span>
    def pill(m):
        kinds = m.group(1).split()
        kind = next((k for k in kinds if k != "lux-pill"), None)
        label = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        args = typst_str(label) + (f", kind: {typst_str(kind)}" if kind else "")
        return raw_typst(f"#pill({args})")
    line = re.sub(r'<span class="([^"]*\bpill\b[^"]*)"[^>]*>(.*?)</span>', pill, line)
    # Rubix design-system colour swatches and chips
    line = re.sub(
        r'<div class="rx-swatch" style="--s:(#[0-9a-fA-F]{3,8})"><i></i><div><b>(.*?)</b>'
        r'<code>(.*?)</code>\s*<span class="hex">(.*?)</span><span class="use">(.*?)</span></div></div>',
        lambda m: f'- {raw_typst(f"#swatch({typst_str(m.group(1))})")} **{m.group(2)}** '
                  f'`{m.group(3)}` {m.group(4)}: {m.group(5)}',
        line)
    line = re.sub(r'<span class="rx-chip" style="--s:(#[0-9a-fA-F]{3,8})"></span>',
                  lambda m: raw_typst(f"#swatch({typst_str(m.group(1))})"), line)
    # keys: ++ctrl+shift+n++
    def keys(m):
        names = [KEY_NAMES.get(k.lower(), k.upper() if len(k) == 1 else k.capitalize())
                 for k in m.group(1).split("+")]
        return raw_typst("#kbd(" + ", ".join(typst_str(n) for n in names) + ")")
    line = re.sub(r"\+\+([\w]+(?:\+[\w]+)*)\+\+", keys, line)
    # icons and emoji shortcodes
    line = re.sub(r":((?:material|octicons|fontawesome|simple)-[a-z0-9-]+):(\{[^}]*\})?( ?)",
                  lambda m: EMOJI.get(m.group(1), "") + (m.group(3) if m.group(1) in EMOJI else ""), line)
    # light/dark image pairs: keep the light one
    line = re.sub(r"!\[[^\]]*\]\([^)]*#only-dark[^)]*\)(\{[^}]*\})?", "", line)
    line = line.replace("#only-light", "")
    line = re.sub(r'<img [^>]*src="[^"]*#only-dark"[^>]*>', "", line)
    # plain HTML that has a Markdown equivalent
    def img(m):
        tag = m.group(0)
        src = re.search(r'src="([^"]+)"', tag)
        alt = re.search(r'alt="([^"]*)"', tag)
        width = re.search(r'width="(\d+)(px)?"', tag)
        size = f'{{width="{width.group(1)}px"}}' if width else ""
        return f"![{alt.group(1) if alt else ''}]({src.group(1)}){size}" if src else ""
    line = re.sub(r"<img\b[^>]*>", img, line)
    line = re.sub(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', r"[\2](\1)", line)
    line = re.sub(r"</?(b|strong)>", "**", line)
    line = re.sub(r"</?(i|em)>", "*", line)
    line = re.sub(r"<code>(.*?)</code>", lambda m: "`" + m.group(1).replace("&lt;", "<").replace("&gt;", ">") + "`", line)
    line = re.sub(r"</?(span|small|sup|sub|p|section|center|kbd|mark|u)\b[^>]*>", "", line)
    # attr_list: drop classes and styles, keep {#id}
    def attrs(m):
        keep = re.findall(r"#[\w-]+|width=\"?\d+(?:px|%)?\"?", m.group(1))
        return "{" + " ".join(keep) + "}" if keep else ""
    line = re.sub(r"\{\s*:?\s*((?:[.#][\w-]+|[\w-]+=\"?[^}\"]*\"?)(?:\s+(?:[.#][\w-]+|[\w-]+=\"?[^}\"]*\"?))*)\s*\}",
                  attrs, line)
    return line


def clean_page(text: str) -> str:
    text = strip_front_matter(text)
    text = pull_snippets(text)
    masker = Masker()
    lines = masker.mask_fences(text.splitlines())

    # mkdocstrings API pages and abbreviations
    kept, skip = [], False
    for line in lines:
        m = MKDOCSTRINGS.match(line)
        if m:
            kept += ["", "```{=typst}",
                     f"#online-only[The reference for #raw({typst_str(m.group(1))}) is generated "
                     f"from the code's docstrings and appears in the online documentation.]",
                     "```", ""]
            skip = True
            continue
        if skip and (line.startswith(" ") or line.startswith("\t")):
            continue
        skip = False
        if re.match(r"^\*\[[^\]]+\]:", line):
            continue
        kept.append(line)
    lines = blocks_to_divs(kept)

    text = "\n".join(masker.mask_spans(l) for l in lines)

    # HTML figures → an image whose alt text is the caption
    def figure(m):
        inner = m.group(1)
        im = re.search(r"!\[([^\]]*)\]\(([^)\s]+)[^)]*\)", inner) or None
        src = im.group(2) if im else (re.search(r'src="([^"]+)"', inner) or [None, None])[1]
        cap = re.search(r"<figcaption>(.*?)</figcaption>", inner, re.S)
        caption = re.sub(r"<[^>]+>", "", cap.group(1)).strip() if cap else (im.group(1) if im else "")
        caption = " ".join(caption.split()).replace("[", "\\[").replace("]", "\\]")
        return f"\n\n![{caption}]({src})\n\n" if src else ""
    text = re.sub(r"<figure\b[^>]*>(.*?)</figure>", figure, text, flags=re.S)

    # live HTML demos (design-system samples) can't be printed
    def demo(m):
        return ("\n\n```{=typst}\n#online-only[A live sample of this appears in the online "
                "documentation.]\n```\n\n")
    text = re.sub(r'^<div class="[^"]*demo[^"]*"[^>]*>.*?^</div>\s*$', demo, text, flags=re.S | re.M)

    out = []
    for line in text.splitlines():
        if re.match(r"^\s*:{6} ", line):  # our own fenced divs (admonitions, tabs)
            out.append(line)
            continue
        line = clean_inline(line)
        # wrapper divs (grid cards, heroes, termynal): keep what's inside
        if re.fullmatch(r"\s*</?div\b[^>]*>\s*", line):
            line = ""
        line = re.sub(r"</?div\b[^>]*>", "", line)
        out.append(line)
    text = "\n".join(out)
    # an ATX heading straight above `---` would otherwise read as a setext heading
    text = re.sub(r"^(#{1,6} .*)\n(?=\S)", r"\1\n\n", text, flags=re.M)
    # H1 with a pill: move the pill under the heading so contents and headers stay clean
    text = re.sub(r"^(# .*?)\s*(`#pill\(.*?\)`\{=typst\})\s*$", r"\1\n\n\2\n", text, flags=re.M)
    return masker.unmask(text)


# ── Steps 2 to 4: the syntax tree ───────────────────────────────────────────

def pandoc(args: list[str], data: str) -> str:
    res = subprocess.run(["pandoc", *args], input=data, capture_output=True, text=True)
    if res.returncode != 0:
        sys.exit(f"pandoc failed: {res.stderr}")
    if res.stderr.strip():
        warn("pandoc: " + res.stderr.strip())
    return res.stdout


def stringify(x) -> str:
    if isinstance(x, list):
        return "".join(stringify(i) for i in x)
    if not isinstance(x, dict):
        return ""
    t, c = x.get("t"), x.get("c")
    if t == "Str":
        return c
    if t in ("Space", "SoftBreak", "LineBreak"):
        return " "
    if t in ("Code", "Math"):
        return c[1]
    if t in ("RawInline", "RawBlock", "Note"):
        return ""
    if t in ("Link", "Image", "Span"):
        return stringify(c[1])
    if t == "Quoted":
        return '"' + stringify(c[1]) + '"'
    if t == "Cite":
        return stringify(c[1])
    if isinstance(c, list):
        return stringify(c)
    return ""


def slugify(text: str) -> str:
    """Python-Markdown's toc slugify, so `page.md#anchor` links from the site still work."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    return re.sub(r"[-\s]+", "-", text)


def label_safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.:-]", "-", s)


class Page:
    def __init__(self, book, nav_title: str | None, rel: str, path: pathlib.Path):
        self.book, self.nav_title, self.rel, self.path = book, nav_title, rel, path
        self.slug = label_safe(re.sub(r"\.md$", "", rel).replace("/", "-")) or "index"
        self.ast = None
        self.ids: dict[str, str] = {}   # anchor in the page → label in the book


def raw_block(code: str):
    return {"t": "RawBlock", "c": ["typst", code]}


def raw_inline(code: str):
    return {"t": "RawInline", "c": ["typst", code]}


class Book:
    def __init__(self, conf: dict, site: dict, docs_dir: pathlib.Path, sections, ref: str):
        self.conf, self.site, self.docs_dir, self.ref = conf, site, docs_dir, ref
        self.slug = conf["slug"]
        self.parts: list[tuple[str | None, list[Page]]] = []
        for title, pages in sections:
            items = []
            for page_title, rel in pages:
                path = docs_dir / rel
                if not path.is_file():
                    warn(f"{self.slug}: nav page missing: {rel}")
                    continue
                items.append(Page(self, page_title, rel, path))
            if items:
                self.parts.append((title, items))
        self.pages = [p for _, ps in self.parts for p in ps]

    # pass 1: read every page and give each heading its label
    def read(self):
        for page in self.pages:
            md = clean_page(page.path.read_text())
            page.ast = json.loads(pandoc(["-f", PANDOC_IN, "-t", "json"], md))
            self.headings(page)

    def headings(self, page: Page):
        blocks = page.ast["blocks"]
        h1 = [b for b in blocks if b["t"] == "Header" and b["c"][0] == 1]
        first = next((b for b in blocks if b["t"] == "Header"), None)
        shift = 0
        if len(h1) == 1 and first is h1[0] and blocks[0] is not first:
            # a logo or badges above the title (READMEs): the title opens the chapter
            blocks.remove(first)
            blocks.insert(0, first)
        if not (len(h1) == 1 and first is h1[0]):
            shift = 1
            title = page.nav_title or page.rel
            blocks.insert(0, {"t": "Header", "c": [1, ["", [], []], [{"t": "Str", "c": title}]]})
        seen: dict[str, int] = {}
        for i, b in enumerate(blocks):
            if b["t"] != "Header":
                continue
            level, (ident, classes, kvs), inlines = b["c"]
            if i == 0 and shift:
                level = 1
            else:
                level = min(level + shift, 6)
            # anchors written as <a name="x"></a> inside the heading
            anchors = []
            keep = []
            for x in inlines:
                if x["t"] == "RawInline" and x["c"][0] == "html":
                    m = re.search(r'<a\s+(?:name|id)="([^"]+)"', x["c"][1])
                    if m:
                        anchors.append(m.group(1))
                    continue
                keep.append(x)
            while keep and keep[0]["t"] == "Space":
                keep.pop(0)
            auto = slugify(stringify(keep))
            base = ident or auto or "section"
            n = seen.get(base, 0)
            seen[base] = n + 1
            anchor = base if n == 0 else f"{base}_{n}"
            label = page.slug if level == 1 and not page.ids.get("") else f"{page.slug}--{label_safe(anchor)}"
            if level == 1 and "" not in page.ids:
                page.ids[""] = label
            page.ids.setdefault(anchor, label)
            page.ids.setdefault(auto, label)
            for a in anchors:
                page.ids.setdefault(a, label)
            b["c"] = [level, [label, classes, kvs], keep]
        # anchors elsewhere on the page point at the heading above them
        current = page.ids[""]

        def scan(x):
            nonlocal current
            if isinstance(x, list):
                for i in x:
                    scan(i)
            elif isinstance(x, dict):
                if x.get("t") == "Header":
                    current = x["c"][1][0]
                elif x.get("t") == "RawInline" and x["c"][0] == "html":
                    m = re.search(r'<a\s+(?:name|id)="([^"]+)"', x["c"][1])
                    if m:
                        page.ids.setdefault(m.group(1), current)
                elif isinstance(x.get("c"), list):
                    scan(x["c"])
        scan(page.ast["blocks"])

    # pass 2: links, images, divs
    def resolve_link(self, page: Page, url: str) -> tuple[str, str] | None:
        """→ ("label", name) for a place in this book, ("url", url) otherwise, None if gone."""
        if re.match(r"^[a-z][a-z0-9+.-]*:", url):
            return ("url", url)
        target, _, anchor = url.partition("#")
        if not target:
            label = page.ids.get(anchor) or page.ids.get(slugify(anchor))
            return ("label", label or page.ids[""])
        rel_dir = page.path.parent
        path = (rel_dir / target).resolve()
        if path.is_dir() and (path / "index.md").is_file():
            path = path / "index.md"
        elif not path.exists() and path.with_suffix(".md").is_file():
            path = path.with_suffix(".md")
        if not path.exists():
            warn(f"{self.slug}/{page.rel}: broken link {url}")
            return None
        for other in self.pages:
            if other.path.resolve() == path:
                if not anchor:
                    return ("label", other.ids[""])
                label = other.ids.get(anchor) or other.ids.get(slugify(anchor))
                if not label:
                    warn(f"{self.slug}/{page.rel}: unknown anchor {url}")
                return ("label", label or other.ids[""])
        try:
            repo_rel = path.relative_to(ROOT.resolve())
        except ValueError:
            return None
        kind = "tree" if path.is_dir() else "blob"
        gh = f"https://github.com/{self.site['repo']}/{kind}/{self.ref}/{repo_rel.as_posix()}"
        return ("url", gh + (f"#{anchor}" if anchor else ""))

    def image_path(self, page: Page, url: str) -> str | None:
        if re.match(r"^[a-z][a-z0-9+.-]*:", url):
            return None  # remote images (badges) can't be embedded
        url = url.split("#")[0].split("?")[0]
        path = (page.path.parent / url).resolve()
        if not path.is_file() or path.suffix.lower() not in IMAGE_TYPES:
            warn(f"{self.slug}/{page.rel}: image not found {url}")
            return None
        return "/" + path.relative_to(ROOT.resolve()).as_posix()

    def fix_inlines(self, page: Page, inlines: list) -> list:
        out = []
        for x in inlines:
            t = x["t"]
            if t == "Link":
                attr, body, (url, title) = x["c"]
                body = self.fix_inlines(page, body)
                where = self.resolve_link(page, url)
                if where is None:
                    out.extend(body)
                elif where[0] == "label":
                    x["c"] = [attr, body, ["#" + where[1], title]]
                    out.append(x)
                else:
                    x["c"] = [attr, body, [where[1], title]]
                    out.append(x)
            elif t == "Image":
                path = self.image_path(page, x["c"][2][0])
                if path:
                    out.append(raw_inline(f"#doc-image({typst_str(path)})"))
            elif t == "RawInline" and x["c"][0] == "html":
                if re.match(r"<br\s*/?>", x["c"][1]):
                    out.append({"t": "LineBreak"})
            elif t in ("Emph", "Strong", "Strikeout", "Underline", "SmallCaps", "Superscript", "Subscript"):
                x["c"] = self.fix_inlines(page, x["c"])
                out.append(x)
            elif t in ("Span",):
                out.extend(self.fix_inlines(page, x["c"][1]))
            elif t == "Quoted":
                x["c"][1] = self.fix_inlines(page, x["c"][1])
                out.append(x)
            elif t == "Note":
                x["c"] = self.fix_blocks(page, x["c"])
                out.append(x)
            else:
                out.append(x)
        return out

    def figure(self, page: Page, image, caption: str):
        path = self.image_path(page, image["c"][2][0])
        if not path:
            return None
        cap = typst_str(caption) if caption.strip() else "none"
        width = dict(image["c"][0][2]).get("width", "")
        m = re.fullmatch(r"(\d+)(px)?", width)
        size = f", width: {int(m.group(1)) * 0.75}pt" if m else ""
        return raw_block(f"#doc-figure({typst_str(path)}, caption: {cap}{size})")

    def fix_blocks(self, page: Page, blocks: list) -> list:
        out = []
        for b in blocks:
            t = b["t"]
            if t in ("Para", "Plain"):
                items = [i for i in b["c"] if i["t"] not in ("Space", "SoftBreak")]
                if items and all(i["t"] == "Image" for i in items):
                    for im in items:
                        fig = self.figure(page, im, stringify(im["c"][1]))
                        if fig:
                            out.append(fig)
                    continue
                b["c"] = self.fix_inlines(page, b["c"])
                if b["c"]:
                    out.append(b)
            elif t == "Figure":
                attr, (short, cap_blocks), body = b["c"]
                images = []

                def find(x):
                    if isinstance(x, list):
                        for i in x:
                            find(i)
                    elif isinstance(x, dict):
                        if x.get("t") == "Image":
                            images.append(x)
                        elif isinstance(x.get("c"), list):
                            find(x["c"])
                find(body)
                caption = stringify(cap_blocks)
                for im in images:
                    fig = self.figure(page, im, caption)
                    if fig:
                        out.append(fig)
            elif t == "Header":
                b["c"][2] = self.fix_inlines(page, b["c"][2])
                out.append(b)
            elif t == "Div":
                (ident, classes, kvs), body = b["c"]
                kv = dict(kvs)
                body = self.fix_blocks(page, body)
                if "admonition" in classes:
                    title = kv.get("title")
                    args = f"kind: {typst_str(kv.get('kind', 'note'))}"
                    if title is not None:
                        args += f", title: {typst_str(title)}"
                    out += [raw_block(f"#callout({args})["), *body, raw_block("]")]
                elif "tab" in classes:
                    out += [raw_block(f"#tab-block(title: {typst_str(kv.get('title', ''))})["), *body, raw_block("]")]
                else:
                    out.extend(body)
            elif t == "RawBlock" and b["c"][0] == "html":
                text = re.sub(r"<[^>]+>|&nbsp;", " ", b["c"][1]).strip()
                if text and not re.fullmatch(r"<!--.*-->", b["c"][1].strip(), re.S):
                    warn(f"{self.slug}/{page.rel}: dropped HTML with text: {text[:60]!r}")
            elif t in ("BulletList", "OrderedList"):
                items = b["c"] if t == "BulletList" else b["c"][1]
                items = [self.fix_blocks(page, item) for item in items]
                if t == "BulletList":
                    b["c"] = items
                else:
                    b["c"][1] = items
                out.append(b)
            elif t == "BlockQuote":
                b["c"] = self.fix_blocks(page, b["c"])
                out.append(b)
            elif t == "DefinitionList":
                b["c"] = [[self.fix_inlines(page, term), [self.fix_blocks(page, d) for d in defs]]
                          for term, defs in b["c"]]
                out.append(b)
            elif t == "Table":
                self.fix_table(page, b)
                out.append(b)
            elif t == "LineBlock":
                b["c"] = [self.fix_inlines(page, l) for l in b["c"]]
                out.append(b)
            else:
                out.append(b)
        return out

    def fix_table(self, page: Page, table):
        # Table: attr, caption, colspecs, head, bodies, foot; cells hold blocks
        def cells(rows):
            for row in rows:
                for cell in row[1]:
                    cell[4] = self.fix_blocks(page, cell[4])
        c = table["c"]
        cells(c[3][1])
        for body in c[4]:
            cells(body[2]); cells(body[3])
        cells(c[5][1])

    def write(self, out_dir: pathlib.Path, version: str, date: str) -> pathlib.Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        includes = []
        numerals = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]
        part_no = 0
        blurbs = self.conf.get("blurbs", {})
        for title, pages in self.parts:
            if title and len(pages) > 1 and len(self.parts) > 1:
                blurb = blurbs.get(title)
                includes.append(f"#part({typst_str(numerals[part_no])}, {typst_str(title)}, "
                                f"{('[' + blurb + ']') if blurb else 'none'})")
                part_no += 1
            for n, page in enumerate(pages):
                ast = dict(page.ast)
                ast["blocks"] = self.fix_blocks(page, page.ast["blocks"])
                typ = pandoc(["-f", "json", "-t", "typst", "--wrap=none"], json.dumps(ast))
                # pandoc centres every table; the docs read better flush left
                typ = typ.replace("align(center)[#table(", "align(left)[#table(")
                name = f"{len(includes):03d}-{page.slug}.typ"
                (out_dir / name).write_text('#import "/papers/handbook/theme.typ": *\n\n' + typ)
                includes.append(f'#include "{name}"')
        site = self.site
        logo = site.get("logo")
        source = f"Typeset from the Markdown in github.com/{site['repo']} at {self.ref}."
        if site.get("online"):
            source += (f" The online documentation at {site['online']} has the same pages, "
                       "with live samples and generated API pages.")
        main = [
            '#import "/papers/handbook/theme.typ": *',
            "#show: handbook.with(",
            f"  product: {typst_str(site['name'])},",
            f"  title: {typst_str(self.conf['title'])},",
            f"  subtitle: {('[' + self.conf['subtitle'] + ']') if self.conf.get('subtitle') else 'none'},",
            f"  version: {typst_str(version)}, date: {typst_str(date)},",
            f"  logo: {typst_str('/' + logo) if logo else 'none'},",
            f"  source: {typst_str(source)},",
            ")",
            "",
            *includes,
        ]
        path = out_dir / "main.typ"
        path.write_text("\n".join(main) + "\n")
        return path


def write_brand(site: dict, brand: dict):
    BUILD.mkdir(parents=True, exist_ok=True)
    fields = {"author": site.get("author", ""), **brand}
    lines = ["#let brand = ("] + [f"  {k}: {typst_str(str(v))}," for k, v in fields.items()] + [")"]
    (BUILD / "brand.typ").write_text("\n".join(lines) + "\n")


def git_ref() -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "main"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", default="dev", help="the release this edition is for, e.g. 0.8.0")
    parser.add_argument("--ref", default=None, help="git ref for links to files on GitHub (default: HEAD)")
    parser.add_argument("--out", default=str(HERE / "dist"))
    parser.add_argument("--book", action="append", help="build only this book (slug); repeatable")
    parser.add_argument("--strict", action="store_true", help="fail on any warning")
    args = parser.parse_args()

    import typst

    conf = tomllib.loads((HERE / "handbook.toml").read_text())
    site, brand = conf["site"], conf["brand"]
    ref = args.ref or git_ref()
    version = args.version.removeprefix("v")
    date = datetime.date.today().strftime("%B %Y")

    if site.get("mkdocs"):
        docs_dir, sections = read_nav(ROOT / site["mkdocs"])
    else:
        docs_dir, sections = ROOT, []
    by_title = {title: pages for title, pages in sections}

    if BUILD.exists():
        shutil.rmtree(BUILD)
    write_brand(site, brand)
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    fonts = []
    for f in site.get("fonts", []):
        if (ROOT / f).is_dir():
            fonts.append(str(ROOT / f))
        else:
            warn(f"font folder {f} not found: the books fall back to Typst's own fonts")

    for book_conf in conf["book"]:
        if args.book and book_conf["slug"] not in args.book:
            continue
        if "pages" in book_conf:  # a plain list of files: [["Title", "path.md"], ...]
            book_sections = [(None, [(t, p) for t, p in book_conf["pages"]])]
            root_dir = ROOT
        else:
            # an older release's nav may not have every section yet: build what it has
            missing = [s for s in book_conf["sections"] if s not in by_title]
            if missing:
                warn(f"{book_conf['slug']}: no nav section {missing} in {site['mkdocs']}")
            book_sections = [(s, by_title[s]) for s in book_conf["sections"] if s in by_title]
            if not book_sections:
                continue
            root_dir = docs_dir
        book = Book(book_conf, site, root_dir, book_sections, ref)
        book.read()
        main_typ = book.write(BUILD / book.slug, version, date)
        pdf = out / f"{site['short']}-{book.slug}-{version}.pdf"
        typst.compile(str(main_typ), output=str(pdf), root=str(ROOT), font_paths=fonts)
        print(pdf)

    for w in warnings:
        print("warning:", w, file=sys.stderr)
    if args.strict and warnings:
        sys.exit(f"{len(warnings)} warnings")


if __name__ == "__main__":
    main()
