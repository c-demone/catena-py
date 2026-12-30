# Licensing

catena is open source. Most of it is under the **GNU Affero General Public
License v3.0 only** (AGPL-3.0-only). Everything that runs inside your jobs or
defines catena's formats is under the **Apache License 2.0**, so your own code
is never affected by the AGPL. A **commercial license** is available for
organisations that can't use the AGPL.

| Part | License | Files |
| --- | --- | --- |
| catena core: library, CLI, executors, `catena serve`, job monitor, test cluster | AGPL-3.0-only | everything not listed below ([LICENSE](https://github.com/c-demone/catena-py/blob/main/LICENSE)) |
| Lux Python package (`import lux`) | Apache-2.0 | `src/lux/` ([LICENSE-APACHE](https://github.com/c-demone/catena-py/blob/main/LICENSE-APACHE)) |
| Lux job driver and `LUX_*` environment contract | Apache-2.0 | `src/catena/lib/lux.py` |
| Plug-in interface: who catena acts for, sign-in and credential vault types | Apache-2.0 | `src/catena/identity.py` |
| Examples | Apache-2.0 | `examples/`, `dev/slurm/example/` |
| Published schemas and generated API clients (from v0.5.0) | Apache-2.0 | marked in each file |

Each source file says which license it is under in its first lines
(`SPDX-License-Identifier`).

## What this means in practice

**You can, with no obligations beyond keeping the notices:**

- run catena on your laptop, your cluster or your company's clusters, for any
  purpose, including commercial work
- write pipelines, scripts and manifests and keep them private: they are your
  work, not part of catena. The job scripts and drivers catena generates for
  you are yours too
- use the `lux` package and the Lux format in any code, open or closed
- change catena for your own use or your organisation's internal use

**The AGPL asks something of you only if you:**

- **give catena to others** (ship it in a product, publish a fork): pass on the
  source of catena and your changes to it under the AGPL, or
- **offer a changed catena to others over a network** (a hosted service, a web
  app people outside your organisation use): offer those users the source of
  your changed catena.

If that doesn't work for you, for example a closed hosted service or a product
that bundles a modified catena, get a **commercial license**: contact
c.demone@hotmail.com.

## Plug-ins

Plug-ins hook into `catena serve` through Python entry points (`catena.plugins`,
`catena.stores`) and the types in `catena.identity`, which are under Apache-2.0, so a
plug-in that only uses them can carry any license. A plug-in that builds on catena's
AGPL code, for example a run store that subclasses `catena.store.RunStore`, is covered
by the AGPL like any other change to catena, or by the commercial license.

## Editions

- **Community** (open source): the CLI and Python library, the desktop app,
  every executor, the full job monitor, Lux hand-off. Everything one person needs,
  on any number of clusters.
- **Enterprise** (commercial): the hosted multi-user web app with SSO/SCIM, roles,
  audit export, high availability, multi-tenancy, policy controls, long-term
  support releases and support.

## Name

"catena" and the catena logo identify this project. You may say that your
product uses or works with catena; please don't name a fork, product or
hosted service "catena" without permission.

## Earlier releases

v0.1.0 and v0.2.0 were published under the MIT license and stay available under
it. Releases from v0.3.0 onwards use the licenses above.

## Contributing

Contributions are welcome under a contributor license agreement (see
[CONTRIBUTING.md](https://github.com/c-demone/catena-py/blob/main/CONTRIBUTING.md)), which lets the project keep offering the
commercial license alongside the AGPL.

*This page explains the licenses in plain words; the license texts are what
apply.*
