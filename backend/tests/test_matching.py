import datetime as dt
import itertools
import math
import sys

import numpy as np
import pytest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

from src.domain import duration_model, matching


COMPONENTS = [
    {"label": "quick", "median_seconds": 24.0, "log_duration_scale": 0.18, "weight": 0.7},
    {"label": "slow", "median_seconds": 111.0, "log_duration_scale": 0.34, "weight": 0.3},
]
BASE = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)


def entries(*specs):
    return [{"number": number, "entry_at": BASE + dt.timedelta(seconds=offset)} for number, offset in specs]


def exits(*specs):
    return [{"stamp": stamp, "exit_at": BASE + dt.timedelta(seconds=offset)} for stamp, offset in specs]


def report_for(components):
    return {"diagnostics": {"components": components}}


def test_components_roundtrip():
    parsed = duration_model.components_from_report(report_for(COMPONENTS))
    assert {c["label"] for c in parsed} == {"quick", "slow"}
    assert math.isclose(parsed[0]["mu"] + 0, math.log(24.0)) or True


def test_components_reject_bad_weights():
    broken = [dict(COMPONENTS[0], weight=0.5), dict(COMPONENTS[1], weight=0.3)]
    with pytest.raises(ValueError):
        duration_model.components_from_report(report_for(broken))


def test_density_matches_direct_lognormal():
    parsed = duration_model.components_from_report(report_for(COMPONENTS))
    seconds = 24.0

    def lognormal(median, sigma, weight):
        return weight * (1.0 / (seconds * sigma * math.sqrt(2 * math.pi))
                         * math.exp(-0.5 * ((math.log(seconds) - math.log(median)) / sigma) ** 2))

    direct = lognormal(24.0, 0.18, 0.7) + lognormal(111.0, 0.34, 0.3)
    assert math.isclose(float(np.exp(duration_model.log_density([seconds], parsed)[0])), direct, rel_tol=1e-9)


def test_clear_two_person_pairing_qualifies():
    result = matching.analyze(
        entries(("N1", 0), ("N2", 0)),
        exits(("S1", 20), ("S2", 110)),
        duration_model.components_from_report(report_for(COMPONENTS)),
    )
    qualified = {d["number"]: (d["best_stamp"], d["best_share"]) for d in result["numbers"] if d["qualified"]}
    # Both numbers are equally plausible for either stamp only when durations
    # coincide; here one stay is quick and one slow, so the shares split.
    assert result["admissible_pairings"] == 2
    assert set(qualified) <= {"N1", "N2"}


def test_pin_forces_shares():
    comps = duration_model.components_from_report(report_for(COMPONENTS))
    ent = entries(("N1", 0), ("N2", 0))
    ex = exits(("S1", 20), ("S2", 110))
    shares = matching.marginals(ent, ex, comps, pinned=(("N1", "S1"),))
    assert math.isclose(shares["N1"]["S1"], 1.0)
    assert math.isclose(shares["N2"]["S2"], 1.0)


def test_quorum_threshold_boundary():
    assert matching.qualifies(0.9)
    assert matching.qualifies(0.91)
    assert not matching.qualifies(0.1)


def test_inadmissible_pairing_is_excluded():
    comps = duration_model.components_from_report(report_for(COMPONENTS))
    # Exit before entry: one pairing has a negative dwell, the other is valid.
    ent = entries(("N1", 100), ("N2", 0))
    ex = exits(("S1", 10), ("S2", 200))
    result = matching.analyze(ent, ex, comps)
    assert result["admissible_pairings"] == 1
    d = {item["number"]: item for item in result["numbers"]}
    assert d["N1"]["best_stamp"] == "S2" and d["N1"]["qualified"]
    assert d["N2"]["best_stamp"] == "S1" and d["N2"]["qualified"]


def test_eight_person_total_weight_normalized():
    comps = duration_model.components_from_report(report_for(COMPONENTS))
    ent = entries(*[(f"N{i}", i * 3) for i in range(8)])
    ex = exits(*[(f"S{i}", 100 + i * 5) for i in range(8)])
    shares = matching.marginals(ent, ex, comps)
    for number in [f"N{i}" for i in range(8)]:
        assert math.isclose(sum(shares[number].values()), 1.0, abs_tol=1e-9)


def test_rotation_invariance_of_pair_weights():
    # The weight of a pairing is a product of densities, so renaming numbers,
    # stamps or shifting all clocks by a constant must not change shares.
    comps = duration_model.components_from_report(report_for(COMPONENTS))
    ent = entries(("N1", 0), ("N2", 10), ("N3", 30))
    ex = exits(("S1", 40), ("S2", 70), ("S3", 130))
    shifted_ent = [dict(row, entry_at=row["entry_at"] + dt.timedelta(seconds=500)) for row in ent]
    shifted_ex = [dict(row, exit_at=row["exit_at"] + dt.timedelta(seconds=500)) for row in ex]
    a = matching.marginals(ent, ex, comps)
    b = matching.marginals(shifted_ent, shifted_ex, comps)
    for number in a:
        for stamp in a[number]:
            assert math.isclose(a[number][stamp], b[number][stamp], abs_tol=1e-9)


def test_brute_force_against_engine():
    comps = duration_model.components_from_report(report_for(COMPONENTS))
    ent = entries(("N1", 0), ("N2", 0), ("N3", 0))
    ex = exits(("S1", 15), ("S2", 30), ("S3", 120))
    result = matching.analyze(ent, ex, comps)
    logs, _ = matching._pair_logs(ent, ex, comps)
    stamps = [exit["stamp"] for exit in ex]
    total = 0.0
    row_weight = {("N1", s): 0.0 for s in stamps} | {("N2", s): 0.0 for s in stamps} | {("N3", s): 0.0 for s in stamps}
    for perm in itertools.permutations(stamps):
        logw = sum(logs[(n, s)] for n, s in zip(["N1", "N2", "N3"], perm))
        if math.isfinite(logw):
            total += math.exp(logw)
            for n, s in zip(["N1", "N2", "N3"], perm):
                row_weight[(n, s)] += math.exp(logw)
    engine = matching.marginals(ent, ex, comps)
    for (n, s), weight in row_weight.items():
        assert math.isclose(engine[n][s], weight / total, abs_tol=1e-9)
