# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from catena_bench import spec


def test_values_by_tier():
    assert spec.by_tier({'change': 2, 'nightly': 5}, 'nightly') == 5
    assert spec.by_tier({'change': 2}, 'cloud') is None
    assert spec.by_tier({'dag': 'x'}, 'change') == {'dag': 'x'}    # not a tier table
    assert spec.by_tier(3, 'change') == 3


def test_templates_fill_in_and_nest():
    assert spec.expand('{a}/{b}', {'a': 'x', 'b': '{a}y'}) == 'x/xy'
    assert spec.expand('{{literal}} {a}', {'a': 1}) == '{literal} 1'
    with pytest.raises(spec.SpecError, match='not defined'):
        spec.expand('{nope}', {})
    assert spec.expand('{nope}', {}, strict=False) == '{nope}'


def test_experiment_ids():
    assert spec.experiment_path('E2').name == 'e02.toml'
    assert spec.experiment_path('e12').name == 'e12.toml'
    with pytest.raises(spec.SpecError):
        spec.experiment_path('X2')


@pytest.mark.parametrize('tier', spec.TIERS)
def test_the_real_experiment_files_load_in_every_tier(tier):
    lab = spec.load_lab(tier)
    tools = spec.load_tools()
    for path in sorted(spec.EXPERIMENTS.glob('e[0-9]*.toml')):
        exp = spec.load_experiment(path.stem, tier)
        for step in exp.steps:
            # an experiment with no leg in this tier (E6 has no cloud run) runs nothing there
            if tier in exp.tiers:
                assert step.reps > 0, f'{exp.id} {step.id} has no repetitions in {tier}'
            for t in step.tools:
                assert t in tools, f'{exp.id} {step.id}: {t} is not in tools.toml'
                assert step.action in tools[t], f'{t} has no {step.action} command'
        for rule in exp.rules:
            assert rule['step'] in {s.id for s in exp.steps}, rule['id']
    assert lab['tier'] == tier


def test_mistakes_name_the_file(tmp_path):
    (tmp_path / 'e03.toml').write_text('id = "E3"\ntitle = "x"\n[[steps]]\nid = "a"\n')
    with pytest.raises(spec.SpecError, match='e03.toml'):
        spec.load_experiment('E3', 'change', tmp_path)
