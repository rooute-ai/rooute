import importlib.util
import itertools
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "seed_demo_issues", Path(__file__).parent.parent / "scripts" / "seed_demo_issues.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_fifty_issues_in_bounds():
    issues = mod.build_issues()
    assert len(issues) == 50
    b = mod.BBOX
    for i in issues:
        assert b["south"] <= i["lat"] <= b["north"] and b["west"] <= i["lng"] <= b["east"]
        assert 1 <= len(i["notes"].split()) <= 40


def test_clusters_within_25m():
    issues = mod.build_issues()
    by_cluster = {}
    for i in issues:
        if i["cluster"]:
            by_cluster.setdefault(i["cluster"], []).append((i["lat"], i["lng"]))
    assert len(by_cluster) == 8
    assert sum(len(v) for v in by_cluster.values()) == 30
    for pts in by_cluster.values():
        assert 2 <= len(pts) <= 5
        for a, b in itertools.combinations(pts, 2):
            assert mod.distance_m(a, b) < 25


def test_dry_run_no_network(monkeypatch, capsys):
    def boom(*a, **k):
        raise AssertionError("network used")

    monkeypatch.setattr(mod.urllib.request, "build_opener", boom)
    monkeypatch.setattr("sys.argv", ["x", "--dry-run"])
    mod.main()
    assert len(capsys.readouterr().out.strip().splitlines()) == 51
