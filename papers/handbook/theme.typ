// The look of the documentation books that papers/handbook/build.py typesets from the
// project's Markdown docs. The layout follows the catena enterprise Administrator's Guide
// (dark cover, part pages, numbered chapters, running headers); the colours and fonts
// come from handbook.toml, which build.py writes to build/brand.typ, so each project's
// books wear its own design system.

#import "build/brand.typ": brand

#let ink = rgb(brand.ink)
#let text-colour = rgb(brand.text)
#let accent = rgb(brand.accent)
#let accent-text = rgb(brand.accent-text)
#let muted = rgb(brand.muted)
#let border = rgb(brand.border)
#let wash = rgb(brand.wash)
#let cover-dim = rgb("#8a9aab")
#let warn = rgb("#c42b32")
#let good = rgb("#1e7a45")
#let amber = rgb("#8f5d00")
#let violet = rgb("#5b3fd6")

// ── Pieces the converted pages call ─────────────────────────────────────────

/// A rule between sections (Markdown `---`).
#let horizontalrule = block(above: 14pt, below: 14pt, line(length: 100%, stroke: 0.5pt + border))

/// Admonitions (`!!! note "Title"`). The kind picks the colour; unknown kinds read as notes.
#let callout(kind: "note", title: none, body) = {
  let styles = (
    note: (accent-text, "Note"), info: (accent-text, "Info"), abstract: (accent-text, "Summary"),
    tip: (good, "Tip"), success: (good, "Success"), check: (good, "Success"), done: (good, "Done"),
    question: (violet, "Question"), example: (violet, "Example"), quote: (muted, "Quote"),
    warning: (amber, "Warning"), caution: (amber, "Caution"), attention: (amber, "Attention"),
    danger: (warn, "Danger"), error: (warn, "Error"), failure: (warn, "Failure"), bug: (warn, "Bug"),
  )
  let (fg, label) = styles.at(kind, default: (accent-text, upper(kind.first()) + kind.slice(1)))
  block(
    width: 100%, inset: (left: 12pt, rest: 10pt), radius: (right: 8pt), above: 12pt, below: 12pt,
    fill: wash, stroke: (left: 3pt + fg), breakable: true,
    {
      text(size: 8pt, weight: "bold", fill: fg, tracking: 0.06em,
        upper(if title != none and title != "" { title } else { label }))
      v(2pt)
      body
    },
  )
}

/// One tab of a tabbed block (`=== "Title"`): in print every tab is shown, one after another.
#let tab-block(title: "", body) = block(
  width: 100%, above: 10pt, below: 10pt, inset: (top: 8pt, x: 10pt, bottom: 10pt),
  radius: 8pt, stroke: 0.6pt + border, breakable: true,
  {
    text(size: 8pt, weight: "bold", fill: accent-text, tracking: 0.06em, upper(title))
    v(2pt)
    body
  },
)

/// The file name above a code block (```` ```yaml title="x.yaml" ````).
#let code-title(name) = block(below: 5pt, above: 10pt, sticky: true,
  text(font: brand.code-font, size: 8pt, fill: muted, name))

/// A status pill (the Lux docs mark pages and roadmap rows with these).
#let pill(label, kind: none) = box(
  inset: (x: 5pt, y: 2.5pt), outset: (y: 1pt), radius: 4pt,
  fill: if kind == "now" { rgb("#e3f4ea") } else { wash },
  text(size: 7.5pt, weight: "semibold", fill: if kind == "now" { good } else { accent-text },
    tracking: 0.02em, upper(label)),
)

/// A colour sample (the design-system pages show tokens with these).
#let swatch(hex) = box(baseline: 15%, width: 1.6em, height: 0.95em, radius: 2pt,
  fill: rgb(hex), stroke: 0.5pt + border)

/// Keys (`++ctrl+k++`).
#let kbd(..keys) = keys.pos().map(k => box(
  inset: (x: 3pt, y: 1pt), outset: (y: 2pt), radius: 3pt, stroke: 0.5pt + border, fill: white,
  text(font: brand.code-font, size: 0.85em, k),
)).join([+])

/// An image inside a line of text: no taller than the text around it.
#let doc-image(path) = box(baseline: 15%, image(path, height: 1.1em))

/// A diagram or screenshot on its own: natural size (or the width the page asks for), but
/// never wider than the column or taller than about half the page, so tall screenshots
/// don't push past the page edge.
#let doc-figure(path, caption: none, width: auto) = figure(
  layout(size => {
    let natural = measure(image(path))
    let w = if width == auto { natural.width } else { width }
    let h = natural.height * (w / natural.width)
    let scale = calc.min(1.0, size.width / w, 4.2in / h)
    image(path, width: w * scale)
  }),
  caption: if caption != none and caption != "" { caption },
  numbering: none,
)

/// Where the online docs run something live (a demo widget, generated API pages).
#let online-only(what) = callout(kind: "info", title: "In the online documentation", what)

// ── Parts ───────────────────────────────────────────────────────────────────
#let part(number, name, blurb) = {
  pagebreak(weak: true, to: "odd")
  set page(header: none, footer: none, fill: ink)
  v(1fr)
  text(font: brand.code-font, size: 10pt, fill: accent, tracking: 0.2em, [PART #number])
  v(6pt)
  heading(level: 1, numbering: none, supplement: [Part], outlined: true, bookmarked: true,
    [Part #number · #name])
  v(10pt)
  if blurb != none { block(width: 70%, text(size: 11pt, fill: cover-dim, blurb)) }
  v(2fr)
  pagebreak()
}

// ── Code ────────────────────────────────────────────────────────────────────
#let code-style(body) = {
  show raw: set text(font: brand.code-font, size: 1.04em)
  show raw.where(block: false): box.with(fill: wash, inset: (x: 3pt, y: 0pt), outset: (y: 3pt), radius: 3pt)
  show raw.where(block: true): block.with(fill: ink, inset: 11pt, radius: 8pt, width: 100%)
  show raw.where(block: true): set text(fill: rgb("#e6eaf0"), size: 8.2pt)
  show raw.where(block: true): set par(justify: false)
  body
}

// ── The book ────────────────────────────────────────────────────────────────
#let handbook(
  product: "", title: "", subtitle: none, version: "", date: "", logo: none, source: none,
  body,
) = {
  set document(title: [#product · #title], author: brand.author)
  set text(font: brand.text-font, size: 10pt, fill: text-colour, lang: "en", region: "ca")
  set par(justify: false, leading: 0.68em, spacing: 1.05em)
  set list(indent: 4pt, marker: text(fill: accent-text, [•]))
  set enum(indent: 4pt)
  set terms(indent: 0pt, hanging-indent: 14pt, separator: [ ])
  show terms.item: it => block(below: 8pt, {
    text(weight: "semibold", it.term)
    linebreak()
    pad(left: 14pt, it.description)
  })
  show link: set text(fill: accent-text)
  show: code-style

  set table(stroke: (x, y) => (bottom: 0.5pt + border, top: if y == 0 { 0.5pt + border }),
            inset: (x: 5pt, y: 5pt))
  show table.cell.where(y: 0): set text(weight: "semibold", fill: muted)
  show table: set text(size: 8.5pt)
  show table: set par(justify: false)
  // pandoc centres tables; the docs read better flush left
  show figure.where(kind: table): set align(left)
  show figure.where(kind: table): set block(breakable: true)

  set figure(gap: 8pt)
  show figure.caption: set text(size: 8.5pt, fill: muted)
  show footnote.entry: set text(size: 8pt)

  // ── cover ──
  page(margin: 0pt, fill: ink, header: none, footer: none, {
    if logo != none { place(top + left, dx: 56pt, dy: 84pt, image(logo, height: 54pt)) }
    place(top + left, dx: 56pt, dy: 300pt, block(width: 440pt, {
      text(font: brand.code-font, size: 11pt, fill: accent, tracking: 0.25em, upper(product))
      v(14pt)
      text(size: 38pt, weight: "bold", fill: white, tracking: -0.01em, title)
      v(18pt)
      line(length: 64pt, stroke: 3pt + accent)
      v(18pt)
      if subtitle != none { text(size: 12pt, fill: cover-dim, subtitle) }
    }))
    place(bottom + left, dx: 56pt, dy: -56pt, text(size: 9pt, fill: cover-dim,
      [Edition for #product #version #h(8pt) · #h(8pt) #date]))
  })

  // ── body pages ──
  set page(
    paper: "us-letter",
    margin: (inside: 72pt, outside: 60pt, top: 72pt, bottom: 68pt),
    header: context {
      set text(size: 8pt, fill: muted)
      if calc.odd(here().page()) {
        let prev = query(heading.where(level: 1).before(here()))
        h(1fr)
        if prev.len() > 0 { prev.last().body }
      } else {
        [#product · #title]
      }
      v(-4pt); line(length: 100%, stroke: 0.4pt + border)
    },
    footer: context {
      set text(size: 8pt, fill: muted, font: brand.code-font)
      let n = counter(page).display()
      if calc.odd(here().page()) { h(1fr); n } else { n }
    },
  )

  set heading(numbering: (..n) => {
    let n = n.pos()
    if n.len() == 1 { numbering("1", ..n) } else if n.len() <= 3 { numbering("1.1", ..n) }
  })
  show heading.where(level: 1): it => {
    if it.supplement == [Part] {
      text(size: 30pt, weight: "bold", fill: white, it.body)
    } else {
      pagebreak(weak: true)
      v(30pt)
      if it.numbering != none {
        text(font: brand.code-font, size: 10pt, fill: accent-text, tracking: 0.15em,
          [CHAPTER #counter(heading).display(it.numbering)])
        v(4pt)
      }
      block(below: 20pt, text(size: 24pt, weight: "bold", fill: ink, tracking: -0.01em, it.body))
    }
  }
  show heading.where(level: 2): it => block(above: 20pt, below: 10pt, sticky: true, {
    if it.numbering != none {
      text(font: brand.code-font, size: 9.5pt, fill: accent-text, counter(heading).display() + h(8pt))
    }
    text(size: 14pt, weight: "semibold", fill: ink, it.body)
  })
  show heading.where(level: 3): it => block(above: 16pt, below: 8pt, sticky: true,
    text(size: 11.5pt, weight: "semibold", fill: ink, it.body))
  show heading.where(level: 4): it => block(above: 12pt, below: 6pt, sticky: true,
    text(size: 10pt, weight: "semibold", fill: muted, it.body))
  show heading: it => if it.level > 4 {
    block(above: 10pt, below: 6pt, sticky: true, text(size: 9.5pt, weight: "semibold", fill: muted, it.body))
  } else { it }

  // ── contents ──
  {
    set page(numbering: "i")
    counter(page).update(1)
    heading(level: 1, numbering: none, outlined: false, [Contents])
    show outline.entry.where(level: 1): it => {
      if it.element.supplement == [Part] {
        v(12pt)
        text(size: 9pt, weight: "bold", fill: accent-text, tracking: 0.08em, upper(it.element.body))
      } else {
        v(4pt)
        strong(it)
      }
    }
    outline(title: none, depth: 2, indent: 1.4em)
    if source != none {
      v(1fr)
      text(size: 8pt, fill: muted, source)
    }
  }

  counter(page).update(1)
  body
}
