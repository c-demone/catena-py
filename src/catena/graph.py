# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""
Manifest YAML <-> graph JSON, the format the visual editor works in.

    {
      "version": 1,
      "manifest": {"cluster_profile": "dev", "lux_root": ..., ...},   # top-level keys
      "nodes": [{"id": "clean", "data": {"job_script": "scripts/clean.py",
                 "outputs": {"rates": {"kind": "table"}}, "job": {...}},
                 "position": {"x": 0, "y": 0}}],
      "edges": [{"id": "clean->stats", "source": "clean", "target": "stats",
                 "kind": "afterok"},
                {"id": "clean.rates->stats.rates", "source": "clean",
                 "sourceHandle": "rates", "target": "stats",
                 "targetHandle": "rates", "kind": "data"}]
    }

Dependency edges come from `dependencies`, data edges from `inputs`
(`inputs: {rates: clean.rates}`). A data edge implies afterok, as in the
manifest. Positions are kept under a top-level `ui:` key in the YAML, which
catena ignores when running.

Round trip: graph_to_manifest(manifest_to_graph(m)) describes the same jobs as
m. YAML anchors (`&tiny` / `*tiny`) are written out expanded.
"""
from __future__ import annotations

from typing import Any, Dict, List

import yaml

GRAPH_VERSION = 1
DEPENDENCY_KINDS = ('afterok', 'afterany', 'afternotok', 'after', 'aftercorr', 'singleton')


def _jobs(manifest: Dict[str, Any]) -> List[tuple]:
    jobs = manifest.get('jobs') or []
    if jobs and isinstance(jobs[0], list):            # !include gives lists of lists
        jobs = [x for y in jobs for x in y]
    out = []
    for block in jobs:
        for name, definition in (block or {}).items():
            out.append((name, dict(definition or {})))
    return out


def manifest_to_graph(manifest: Dict[str, Any]) -> Dict[str, Any]:
    """A parsed manifest (dict) as graph JSON."""
    positions = ((manifest.get('ui') or {}).get('positions') or {})
    nodes, edges = [], []
    for name, definition in _jobs(manifest):
        deps = definition.pop('dependencies', None) or {}
        node = {'id': name, 'data': definition}
        if name in positions:
            node['position'] = positions[name]
        nodes.append(node)
        for kind, parents in deps.items():
            for parent in ([parents] if isinstance(parents, str) else parents or []):
                edges.append({'id': f'{parent}->{name}', 'source': parent,
                              'target': name, 'kind': kind})
        for local, ref in (definition.get('inputs') or {}).items():
            parent, _, output = str(ref).partition('.')
            edges.append({'id': f'{parent}.{output}->{name}.{local}', 'source': parent,
                          'sourceHandle': output, 'target': name, 'targetHandle': local,
                          'kind': 'data'})
    top = {k: v for k, v in manifest.items() if k not in ('jobs', 'ui')}
    return {'version': GRAPH_VERSION, 'manifest': top, 'nodes': nodes, 'edges': edges}


def graph_to_manifest(graph: Dict[str, Any]) -> Dict[str, Any]:
    """Graph JSON as a manifest dict (ready for yaml.safe_dump)."""
    if graph.get('version', GRAPH_VERSION) != GRAPH_VERSION:
        raise ValueError(f"unsupported graph version {graph.get('version')}")
    ids = {n['id'] for n in graph.get('nodes', [])}
    deps: Dict[str, Dict[str, List[str]]] = {}
    inputs: Dict[str, Dict[str, str]] = {}
    for e in graph.get('edges', []):
        src, dst, kind = e['source'], e['target'], e.get('kind', 'afterok')
        for end in (src, dst):
            if end not in ids:
                raise ValueError(f"edge {e.get('id', src + '->' + dst)} refers to unknown job '{end}'")
        if kind == 'data':
            if not e.get('sourceHandle') or not e.get('targetHandle'):
                raise ValueError(f"data edge {src}->{dst} needs sourceHandle and targetHandle")
            inputs.setdefault(dst, {})[e['targetHandle']] = f"{src}.{e['sourceHandle']}"
        elif kind in DEPENDENCY_KINDS:
            lst = deps.setdefault(dst, {}).setdefault(kind, [])
            if src not in lst:
                lst.append(src)
        else:
            raise ValueError(f"unknown edge kind '{kind}'")

    jobs, positions = [], {}
    for node in graph.get('nodes', []):
        data = {k: v for k, v in (node.get('data') or {}).items()
                if k not in ('dependencies', 'inputs')}
        if node['id'] in inputs:
            data['inputs'] = inputs[node['id']]
        if node['id'] in deps:
            data['dependencies'] = {k: v[0] if len(v) == 1 else v
                                    for k, v in deps[node['id']].items()}
        jobs.append({node['id']: data})
        if node.get('position'):
            positions[node['id']] = node['position']

    manifest = dict(graph.get('manifest') or {})
    manifest['jobs'] = jobs
    if positions:
        manifest['ui'] = {'positions': positions}
    return manifest


def yaml_to_graph(text: str) -> Dict[str, Any]:
    return manifest_to_graph(yaml.safe_load(text) or {})


def graph_to_yaml(graph: Dict[str, Any]) -> str:
    return yaml.safe_dump(graph_to_manifest(graph), sort_keys=False, default_flow_style=False)
