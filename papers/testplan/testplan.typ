// SPDX-License-Identifier: AGPL-3.0-only
// catena · Test plan and benchmarks
// Build: python3 build.py            (print edition, pages in fours)
//        python3 build.py --screen   (screen edition, no notes pages)
#import "theme.typ": *

#let edition = sys.inputs.at("edition", default: "Plan for review")
#let date = sys.inputs.at("date", default: "December 2026")

#show: whitepaper.with(edition: edition, date: date)

#include "sections/00-about.typ"
#contents()

#counter(page).update(1)
#set page(numbering: "1")

#include "sections/01-summary.typ"
#include "sections/02-method.typ"
#include "sections/03-lab.typ"
#include "sections/04-baselines.typ"
#include "sections/05-submit.typ"
#include "sections/06-data.typ"
#include "sections/07-operations.typ"
#include "sections/08-server.typ"
#include "sections/09-security.typ"
#include "sections/10-insights.typ"
#include "sections/11-kubernetes.typ"
#include "sections/12-real.typ"
#include "sections/13-costs.typ"
#include "sections/14-decisions.typ"

#show: appendices
#include "sections/15-recipes.typ"
#include "sections/16-records.typ"

#back-matter()
