# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
from types import SimpleNamespace

import pytest

from catena.jobs.factory import TaskDAG


def job(name, dependencies=None, inputs=None, outputs=None):
    return SimpleNamespace(name=name, dependencies=dependencies, inputs=inputs, outputs=outputs)


def test_inputs_create_afterok_edges_and_order():
    jobs = [
        job('report', inputs={'fit': 'model.fit', 'rates': 'clean.rates'}),
        job('model', inputs={'rates': 'clean.rates'}, outputs={'fit': None}),
        job('clean', outputs={'rates': None}),
    ]
    dag = TaskDAG(jobs)
    assert dag.order() == ['clean', 'model', 'report']
    assert dag.parents('report') == {'afterok': ['clean', 'model']} or \
        sorted(dag.parents('report')['afterok']) == ['clean', 'model']
    assert dag.edges['clean', 'model']['dep_type'] == 'afterok'


def test_order_is_stable_for_independent_jobs():
    dag = TaskDAG([job('b'), job('a'), job('c')])
    assert dag.order() == ['b', 'a', 'c']


def test_explicit_dependencies_any_type():
    dag = TaskDAG([job('a'), job('b'),
                   job('c', dependencies={'afterany': 'a', 'afternotok': ['b']})])
    assert dag.parents('c') == {'afterany': ['a'], 'afternotok': ['b']}


def test_singleton_is_a_node_flag_not_an_edge():
    dag = TaskDAG([job('a', dependencies={'singleton': []})])
    assert dag.nodes['a']['singleton'] is True
    assert dag.number_of_edges() == 0


@pytest.mark.parametrize('jobs, message', [
    ([job('a', dependencies={'afterok': 'ghost'})], "unknown job 'ghost'"),
    ([job('a', dependencies={'afterok': 'a'})], 'cannot depend on itself'),
    ([job('a'), job('a')], 'must be unique'),
    ([job('a', dependencies={'afterok': 'b'}), job('b', dependencies={'afterok': 'a'})],
     'dependency cycle'),
    ([job('a', outputs={'x': None}), job('b', inputs={'y': 'a.nope'})],
     "declares no output named 'nope'"),
    ([job('a', outputs={'x': None}), job('b', inputs={'y': 'a.x'},
                                         dependencies={'afterany': 'a'})],
     'conflicting types'),
    ([job('a'), job('b', inputs={'y': 'a'})], "must look like '<job>.<output>'"),
])
def test_invalid_graphs_are_rejected(jobs, message):
    with pytest.raises(ValueError, match=message):
        TaskDAG(jobs)


def test_input_and_matching_explicit_afterok_are_merged():
    dag = TaskDAG([job('a', outputs={'x': None}),
                   job('b', inputs={'y': 'a.x'}, dependencies={'afterok': 'a'})])
    assert dag.parents('b') == {'afterok': ['a']}
