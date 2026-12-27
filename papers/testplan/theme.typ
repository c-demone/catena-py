// SPDX-License-Identifier: AGPL-3.0-only
// The look of the catena test plan: the LUX test plan's layout (experiments, lab procedures,
// tier chips, notes pages for a stapled booklet) in the Catena Design System's light theme:
// Inter for everything readable, JetBrains Mono for code, Ink and navy structure with one
// cyan accent for whatever runs or is produced, Wash tiles, no shadows or gradients.

#let ink = rgb("#0f1622")
#let slate = rgb("#4e5d6e")
#let navy = rgb("#213c5e")
#let paper = rgb("#f2f4f7")
#let canvas = rgb("#e6ebf2")
#let border = rgb("#d0d8e4")
#let rule = rgb("#c3cdda")
#let cyan = rgb("#18c3ef")
#let teal = rgb("#0a7396")
#let success = rgb("#1e7a45")
#let info = rgb("#2c6fa3")
#let error = rgb("#c42b32")

/// The print edition: page count a multiple of four (notes pages before the back cover),
/// nothing printed to the page edge. The screen edition skips the notes pages.
#let print-mode = sys.inputs.at("print", default: "1") == "1"

#let product = [catena]
#let doc-title = [Test plan]

#let ico(name, size: 14pt) = box(baseline: 18%, image("figures/icons/" + name + ".svg", width: size))

// ── Status chips ────────────────────────────────────────────────────────────
// State is never colour alone: each chip pairs a mark with a word.
#let chip(mark, label, fg, fill) = box(
  inset: (x: 5pt, y: 2.6pt), outset: (y: 1pt), radius: 8pt, fill: fill,
  {
    if mark != none { box(baseline: 15%, image("figures/icons/" + mark + ".svg", width: 7.5pt)); h(3pt) }
    text(size: 7pt, weight: 700, fill: fg, tracking: 0.04em, upper(label))
  },
)
#let decided = chip("mark-decided", "Decided", success, rgb("#e4f2e9"))
#let proposed = chip("mark-proposed", "Proposed", teal, rgb("#e2f6fc"))
#let open-q = chip("mark-open", "Open", slate, canvas)
#let release(v) = chip(none, v, ink, paper)

// ── Blocks ──────────────────────────────────────────────────────────────────
#let lead(body) = block(above: 4pt, below: 16pt, text(size: 12.5pt, weight: 500, fill: ink, body))

#let callout(kind: "note", title: none, body) = {
  let (icon, label, fg) = (
    note: ("doc", "Note", slate),
    why: ("compass", "Why", teal),
    decided: ("check", "Decided", success),
    proposed: ("flag", "Proposed", teal),
    open: ("flag", "Still open", slate),
    idea: ("bolt", "Key idea", teal),
  ).at(kind)
  block(
    width: 100%, inset: 12pt, radius: 12pt, fill: paper, breakable: false, above: 14pt, below: 14pt,
    grid(
      columns: (26pt, 1fr), column-gutter: 10pt,
      box(width: 26pt, height: 26pt, radius: 7pt, fill: white, align(center + horizon, image("figures/icons/" + icon + ".svg", width: 16pt))),
      {
        text(size: 7.5pt, weight: 800, fill: fg, tracking: 0.1em, upper(if title != none { title } else { label }))
        v(2pt)
        set text(size: 9.5pt)
        body
      },
    ),
  )
}

// a big statement, set off by a short gold bar above it
#let pull(body) = block(above: 18pt, below: 18pt, {
  box(width: 36pt, height: 4pt, radius: 2pt, fill: cyan)
  v(8pt)
  text(size: 14pt, weight: 700, fill: ink, tracking: -0.01em, body)
})

// a row of figures that matter, each on a Paper tile
#let stats(..items) = {
  let items = items.pos()
  block(above: 14pt, below: 14pt, grid(
    columns: (1fr,) * items.len(), column-gutter: 8pt,
    ..items.map(((big, small)) => block(
      width: 100%, height: 62pt, inset: (x: 10pt, y: 9pt), radius: 12pt, fill: paper,
      {
        text(size: 17pt, weight: 800, fill: ink, tracking: -0.02em, big)
        v(-6pt)
        text(size: 8pt, weight: 500, fill: slate, small)
      },
    ))
  ))
}

// icon cards in a grid: (icon, title, body); cards in a row share one height
#let cards(columns: 2, ..items) = layout(size => {
  let gutter = 8pt
  let w = (size.width - gutter * (columns - 1)) / columns
  let inner((icon, title, body)) = {
    grid(columns: (22pt, 1fr), column-gutter: 8pt, align: horizon,
      box(width: 22pt, height: 22pt, radius: 6pt, fill: paper, align(center + horizon, image("figures/icons/" + icon + ".svg", width: 14pt))),
      text(size: 10pt, weight: 700, fill: ink, title))
    v(3pt)
    set text(size: 8.8pt, fill: slate)
    set par(leading: 0.6em)
    body
  }
  let all = items.pos()
  let rows = range(0, all.len(), step: columns).map(i => all.slice(i, calc.min(i + columns, all.len())))
  block(above: 12pt, below: 12pt, {
    for (ri, row) in rows.enumerate() {
      let h = calc.max(..row.map(it => measure(block(width: w - 22pt, inner(it))).height)) + 22pt
      if ri > 0 { v(gutter, weak: false) }
      block(breakable: false, above: 0pt, below: 0pt, grid(
        columns: (w,) * columns, column-gutter: gutter,
        ..row.map(it => block(width: w, height: h, inset: 11pt, radius: 12pt, stroke: 0.8pt + rule, fill: white, inner(it)))
      ))
    }
  })
})

// a numbered list of steps with gold numbers
#let steps(..items) = {
  let items = items.pos()
  block(above: 10pt, below: 12pt, grid(
    columns: (18pt, 1fr), column-gutter: 8pt, row-gutter: 7pt,
    ..items.enumerate().map(((i, body)) => (
      box(width: 16pt, height: 16pt, radius: 8pt, fill: cyan, align(center + horizon, text(size: 8pt, weight: 800, fill: ink, str(i + 1)))),
      block(above: 0pt, inset: (top: 2pt), body),
    )).flatten()
  ))
}

#let fig(name, caption, width: 100%) = figure(
  image("figures/" + name + ".svg", width: width),
  caption: caption,
)

// ── Code ────────────────────────────────────────────────────────────────────
#let code-style(body) = {
  show raw: set text(font: "JetBrains Mono", size: 1.0em)
  show raw.where(block: false): box.with(fill: paper, inset: (x: 2.5pt, y: 0pt), outset: (y: 2.5pt), radius: 3pt)
  show raw.where(block: true): block.with(fill: paper, inset: 11pt, radius: 12pt, width: 100%)
  show raw.where(block: true): set text(fill: ink, size: 8.2pt)
  body
}

// ── Sections ────────────────────────────────────────────────────────────────
#let section-icon = state("section-icon", none)
#let section(icon, title) = {
  section-icon.update(icon)
  heading(level: 1, title)
}
#let chapter-word = state("chapter-word", "SECTION")
#let appendices(body) = {
  counter(heading).update(0)
  chapter-word.update("APPENDIX")
  set heading(numbering: (..n) => {
    let n = n.pos()
    if n.len() == 1 { numbering("A", ..n) } else { numbering("A.1", ..n) }
  })
  body
}

// ── The helix mark and the wordmark ────────────────────────────────────────
// The mark is the logo's own drawing (assets/catena-mark.svg), never redrawn.
#let mark(size) = box(baseline: 15%, image("assets/catena-mark.svg", width: size * 1.6))
#let wordmark(size) = text(font: "Inter", weight: 700, size: size, fill: ink, tracking: -0.03em, [catena])

// ── The paper ───────────────────────────────────────────────────────────────
#let whitepaper(edition: "", date: none, body) = {
  set document(title: [catena · Test plan and benchmarks], author: "Chris Demone")
  set page(paper: "us-letter")
  set text(font: "Inter", size: 9.6pt, fill: ink, lang: "en", region: "ca", number-type: "lining")
  set par(justify: false, leading: 0.72em, spacing: 1.1em)
  set list(indent: 3pt, body-indent: 6pt, marker: box(baseline: -1.5pt, rect(width: 4pt, height: 4pt, radius: 2pt, fill: cyan)))
  set enum(indent: 3pt)
  set strong(delta: 300)
  show link: set text(fill: info)
  show: code-style

  set table(stroke: (x, y) => (bottom: 0.5pt + border, top: if y == 0 { 0.8pt + rule }),
            inset: (x: 6pt, y: 6pt), align: left + top)
  show table.cell.where(y: 0): set text(weight: 800, size: 7.2pt, fill: slate, tracking: 0.06em)
  show table.cell.where(y: 0): it => upper(it)
  show table: set text(size: 8.6pt)
  show table: set par(leading: 0.6em)

  set figure(gap: 8pt)
  show figure: set block(above: 16pt, below: 18pt)
  show figure.where(kind: table): set figure.caption(position: top)
  show figure.caption: it => {
    set text(size: 8pt, fill: slate)
    set par(leading: 0.6em)
    block(width: 100%, align(left, [#text(weight: 800, fill: teal, tracking: 0.04em, [#it.supplement #context it.counter.display(it.numbering)]) #h(4pt) #it.body]))
  }

  // ── cover: white, every mark well inside the page ──
  page(margin: 0pt, header: none, footer: none, {
    place(top + left, dx: 60pt, dy: 60pt, rect(width: 492pt, height: 5pt, radius: 2.5pt, fill: cyan))
    place(top + left, dx: 60pt, dy: 92pt, grid(columns: 2, column-gutter: 10pt, align: horizon,
      mark(36pt), wordmark(34pt)))
    // a pipeline, large: finished steps in navy, the running one in cyan
    place(top + left, dx: 252pt, dy: 150pt, image("figures/cover.svg", width: 300pt))
    place(top + left, dx: 60pt, dy: 404pt, block(width: 470pt, {
      text(size: 10pt, weight: 800, fill: teal, tracking: 0.25em, [TEST PLAN AND BENCHMARKS])
      v(12pt)
      text(size: 40pt, weight: 800, fill: ink, tracking: -0.02em, [Proving catena])
      v(6pt)
      text(size: 17pt, weight: 600, fill: ink, [Experiments, baselines and a budget \ for testing catena on Slurm and Kubernetes.])
      v(16pt)
      box(width: 56pt, height: 4pt, radius: 2pt, fill: cyan)
      v(14pt)
      text(size: 11pt, fill: slate, [Each promise catena makes becomes an experiment with a question, a prediction, \
        a scripted setup and a pass rule, measured against sbatch, Snakemake and Nextflow. \
        Clusters come from containers at home and a few hours of rented Azure.])
    }))
    place(bottom + left, dx: 60pt, dy: -60pt, text(size: 8.5pt, fill: slate,
      [#edition #h(6pt) · #h(6pt) #date]))
    place(bottom + right, dx: -60pt, dy: -60pt, text(size: 8.5pt, fill: slate, [Chris Demone]))
  })

  // ── body pages ──
  set page(
    paper: "us-letter",
    margin: (inside: 72pt, outside: 60pt, top: 70pt, bottom: 64pt),
    header: context {
      let p = here().page()
      set text(size: 7.5pt, fill: slate, weight: 600)
      if calc.odd(p) {
        let prev = query(heading.where(level: 1).before(here()))
        let name = if prev.len() > 0 { prev.last().body } else { [] }
        h(1fr); name
      } else {
        mark(9pt); h(5pt); [#product · #doc-title]
      }
      v(-3pt); line(length: 100%, stroke: 0.4pt + border)
    },
    footer: context {
      set text(size: 7.5pt, fill: slate, font: "JetBrains Mono")
      let n = counter(page).display()
      if calc.odd(here().page()) { h(1fr); n } else { n }
    },
  )

  set heading(numbering: (..n) => {
    let n = n.pos()
    if n.len() == 1 { numbering("1", ..n) } else { numbering("1.1", ..n) }
  })
  show heading.where(level: 1): it => {
    pagebreak(weak: true)
    v(18pt)
    context {
      let ic = section-icon.get()
      grid(columns: (auto, 1fr), column-gutter: 12pt, align: horizon,
        if ic != none and it.numbering != none {
          box(width: 36pt, height: 36pt, radius: 10pt, fill: paper, align(center + horizon, image("figures/icons/" + ic + ".svg", width: 22pt)))
        },
        if it.numbering != none {
          text(size: 8pt, weight: 800, fill: teal, tracking: 0.2em,
            [#chapter-word.get() #counter(heading).display(it.numbering)])
        },
      )
    }
    v(10pt)
    block(below: 10pt, text(size: 24pt, weight: 800, fill: ink, tracking: -0.02em, it.body))
    box(width: 36pt, height: 4pt, radius: 2pt, fill: cyan)
    v(6pt)
  }
  show heading.where(level: 2): it => block(above: 20pt, below: 9pt, sticky: true,
    text(size: 13pt, weight: 800, fill: ink, tracking: -0.01em, it.body))
  show heading.where(level: 3): it => block(above: 14pt, below: 7pt, sticky: true,
    text(size: 10.5pt, weight: 700, fill: ink, it.body))

  body
}

// contents page, front matter
#let contents() = {
  set page(numbering: "i")
  heading(level: 1, numbering: none, outlined: false, [Contents])
  show outline.entry.where(level: 1): it => {
    v(5pt)
    text(weight: 700, it)
  }
  outline(title: none, depth: 1, indent: 0pt)
}

// lined notes pages, so the page count (covers included) is a multiple of four and
// the sheets fold into a saddle-stitched booklet with no stray blanks; then the back cover
#let back-matter() = {
  if print-mode {
    pagebreak(weak: true)
    context {
      // pages used so far, counting the cover; the back cover is one more
      let used = here().page() - 1
      let k = calc.rem(4 - calc.rem(used + 1, 4), 4)
      for i in range(k) {
        if i > 0 { pagebreak() }
        text(size: 8pt, weight: 800, fill: slate, tracking: 0.12em, [NOTES])
        v(14pt)
        for j in range(26) { block(above: 0pt, below: 0pt, height: 22pt, align(bottom, line(length: 100%, stroke: 0.4pt + border))) }
      }
    }
  }
  pagebreak(weak: true)
  page(header: none, footer: none, margin: 60pt, {
    v(1fr)
    grid(columns: 2, column-gutter: 10pt, align: horizon, mark(28pt), wordmark(26pt))
    v(14pt)
    text(size: 13pt, weight: 700, fill: ink, [Pipelines in any language, on Slurm and Kubernetes, defined in YAML.])
    v(10pt)
    box(width: 40pt, height: 4pt, radius: 2pt, fill: cyan)
    v(10pt)
    block(width: 340pt, text(size: 8.5pt, fill: slate, [
      catena is open source under the AGPL-3.0, with a commercial licence for organisations
      that can't use it. The parts that run inside jobs (the `lux` package and the job driver)
      and the examples are Apache-2.0. catena enterprise is licensed commercially. \
      Product names belong to their owners and are used only to describe compatibility.
    ]))
    v(10pt)
    text(size: 8pt, fill: slate, [© 2026 Chris Demone])
  })
}


// ── Experiments ─────────────────────────────────────────────────────────────
#let tier-chip(t) = {
  let (label, fg, fill) = (
    change: ("Every change", success, rgb("#e4f2e9")),
    nightly: ("Nightly", info, rgb("#e3eef7")),
    cloud: ("Rented cloud", teal, rgb("#e2f6fc")),
    once: ("Once, then on change", slate, canvas),
  ).at(t)
  chip(none, label, fg, fill)
}

/// One experiment, laid out the same way every time.
#let experiment(id, title, tiers: (), when: none, cost: none, question: [], hypothesis: [], body) = {
  block(above: 22pt, below: 6pt, sticky: true, breakable: false, {
    grid(columns: (auto, 1fr), column-gutter: 10pt, align: horizon,
      box(inset: (x: 7pt, y: 4pt), radius: 7pt, fill: ink, text(size: 9pt, weight: 800, fill: cyan, font: "JetBrains Mono", id)),
      text(size: 14pt, weight: 800, fill: ink, tracking: -0.01em, title))
    v(6pt)
    {
      for t in tiers { tier-chip(t); h(4pt) }
      if when != none { release(when); h(4pt) }
      if cost != none { chip("mark-open", cost, slate, white) }
    }
  })
  block(width: 100%, inset: 12pt, radius: 12pt, fill: paper, breakable: false, above: 8pt, below: 10pt,
    grid(columns: (74pt, 1fr), row-gutter: 8pt, column-gutter: 8pt,
      text(size: 7.5pt, weight: 800, fill: teal, tracking: 0.1em, [QUESTION]), text(weight: 600, question),
      text(size: 7.5pt, weight: 800, fill: teal, tracking: 0.1em, [HYPOTHESIS]), hypothesis,
    ))
  body
}

// a labelled paragraph inside an experiment: Setup, Measure, Baseline, Pass rule …
#let part(label, body) = {
  block(above: 10pt, below: 4pt, sticky: true,
    text(size: 7.5pt, weight: 800, fill: slate, tracking: 0.1em, upper(label)))
  block(above: 0pt, below: 6pt, body)
}

// ── Lab procedures ──────────────────────────────────────────────────────────
// One step: what to do, the exact command, what you should see, what to write down.
#let lab(body, cmd: none, see: none, record: none) = (body: body, cmd: cmd, see: see, record: record)

#let procedure(id, materials: [], ..steps) = {
  block(above: 20pt, below: 8pt, sticky: true, grid(
    columns: (auto, 1fr), column-gutter: 10pt, align: horizon,
    box(width: 26pt, height: 26pt, radius: 7pt, fill: paper, align(center + horizon, image("figures/icons/flask.svg", width: 16pt))),
    {
      text(size: 7.5pt, weight: 800, fill: teal, tracking: 0.1em, [LAB PROCEDURE · #id])
      linebreak()
      text(size: 11pt, weight: 800, fill: ink, [Step by step, with what to see and what to record])
    },
  ))
  block(width: 100%, inset: 11pt, radius: 12pt, stroke: 0.8pt + rule, above: 6pt, below: 10pt, breakable: false, {
    text(size: 7.5pt, weight: 800, fill: slate, tracking: 0.1em, [MATERIALS AND PREREQUISITES])
    v(4pt)
    set text(size: 9pt)
    materials
  })
  for (i, s) in steps.pos().enumerate() {
    block(breakable: false, above: 9pt, below: 9pt, grid(
      columns: (18pt, 1fr), column-gutter: 8pt,
      box(width: 16pt, height: 16pt, radius: 8pt, fill: cyan,
        align(center + horizon, text(size: 8pt, weight: 800, fill: ink, str(i + 1)))),
      {
        block(above: 0pt, below: 5pt, inset: (top: 2pt), s.body)
        if s.cmd != none { block(above: 4pt, below: 5pt, s.cmd) }
        let rows = ()
        if s.see != none { rows += (text(size: 7pt, weight: 800, fill: info, tracking: 0.08em, [YOU SHOULD SEE]), s.see) }
        if s.record != none { rows += (text(size: 7pt, weight: 800, fill: teal, tracking: 0.08em, [RECORD]), s.record) }
        if rows.len() > 0 {
          set text(size: 8.8pt)
          grid(columns: (78pt, 1fr), column-gutter: 6pt, row-gutter: 5pt, align: (left + top, left + top), ..rows)
        }
      },
    ))
  }
}
