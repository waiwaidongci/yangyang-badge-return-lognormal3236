"""The approved quick/slow lognormal mixture, reused as the stay-duration density.

A run that a reviewer has approved exposes two lognormal components in its
diagnostics.  Each component is described by its median duration, the scale of
the log duration and its mixture weight.  This module turns those diagnostics
back into a density over seconds so matching weights can be computed without
refitting anything.
"""
import math

import numpy as np

LOG_2PI = math.log(2.0 * math.pi)


def components_from_report(report):
    """Return the two lognormal components of an approved run as numbers."""
    diagnostics = (report or {}).get("diagnostics") or {}
    raw = diagnostics.get("components")
    if not raw or len(raw) != 2:
        raise ValueError("The approved run does not expose exactly two duration components.")
    if {str(component.get("label")) for component in raw} != {"quick", "slow"}:
        raise ValueError("The approved run must label its quick and slow components.")
    components = []
    for component in raw:
        try:
            median = float(component["median_seconds"])
            scale = float(component["log_duration_scale"])
            weight = float(component["weight"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("The approved run exposes an unreadable duration component.") from None
        if not math.isfinite(median) or median <= 0:
            raise ValueError("A duration component has a non-positive median.")
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError("A duration component has a non-positive log scale.")
        if not math.isfinite(weight) or not 0 < weight <= 1:
            raise ValueError("A duration component has an out-of-range weight.")
        components.append({
            "label": str(component["label"]), "mu": math.log(median),
            "sigma": scale, "weight": weight,
        })
    if abs(sum(component["weight"] for component in components) - 1.0) > 1e-6:
        raise ValueError("The approved mixture weights do not sum to one.")
    return components


def log_density(seconds, components):
    """Natural log of the mixture density over seconds, elementwise."""
    values = np.asarray(seconds, dtype=float)
    result = np.full(values.shape, -np.inf, dtype=float)
    positive = values > 0
    if not np.any(positive):
        return result
    duration = values[positive]
    log_duration = np.log(duration)
    terms = []
    for component in components:
        sigma = component["sigma"]
        terms.append(
            math.log(component["weight"]) - log_duration - math.log(sigma)
            - 0.5 * LOG_2PI - 0.5 * ((log_duration - component["mu"]) / sigma) ** 2
        )
    result[positive] = np.logaddexp.reduce(np.vstack(terms), axis=0)
    return result
