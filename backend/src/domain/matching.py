"""Weight latent number/stamp pairings by the approved stay-duration density.

A session holds anonymous entry marks (a *number* token and the entry clock)
and exit marks (a *stamp* and the exit clock).  Which entry belongs to which
exit is unobserved, so every bijection between numbers and stamps is a
candidate *pairing*.  A pairing is only admissible when every exit is later
than its entry.  Each admissible pairing is weighted by the product of the
density of its stay durations under the approved quick/slow mixture.  A number
earns a duration certificate when pairings that contain one and the same
number/stamp pair carry at least the quorum of the total weight.

Working in log space keeps the eight-factor products from underflowing; a
single additive constant cancels out of every share, so only relative weights
matter.
"""
import itertools
import math

from src.domain import duration_model

MAX_PEOPLE = 8
QUORUM = 0.9
_QUORUM_EPSILON = 1e-9


def dwell_seconds(entry_at, exit_at):
    return (exit_at - entry_at).total_seconds()


def _pair_logs(entries, exits, components):
    """Log density for each candidate (number, stamp) pair."""
    seconds = {
        (entry["number"], exit["stamp"]): dwell_seconds(entry["entry_at"], exit["exit_at"])
        for entry in entries for exit in exits
    }
    keys = list(seconds)
    if keys:
        densities = duration_model.log_density([seconds[key] for key in keys], components)
        lookup = {key: float(value) for key, value in zip(keys, densities)}
    else:
        lookup = {}
    for key, value in seconds.items():
        if value <= 0.0:
            lookup[key] = -math.inf
    return lookup, seconds


def validate(entries, exits, pinned=()):
    numbers = [entry["number"] for entry in entries]
    stamps = [exit["stamp"] for exit in exits]
    if len(numbers) != len(set(numbers)) or len(stamps) != len(set(stamps)):
        raise ValueError("Entry numbers and exit stamps must each be unique.")
    if len(numbers) != len(stamps):
        raise ValueError("A session needs exactly one exit stamp for every entry number.")
    if not 1 <= len(numbers) <= MAX_PEOPLE:
        raise ValueError(f"A session holds between 1 and {MAX_PEOPLE} people.")
    pinned_numbers = {number for number, _ in pinned}
    pinned_stamps = {stamp for _, stamp in pinned}
    if len(pinned_numbers) != len(pinned) or len(pinned_stamps) != len(pinned):
        raise ValueError("A late ticket pinned the same number or stamp twice.")
    if not pinned_numbers <= set(numbers) or not pinned_stamps <= set(stamps):
        raise ValueError("A late ticket references a number or stamp outside the session.")
    return numbers, stamps


def _admissible_sums(logs, numbers, stamps, pinned):
    """Pair weights and the total weight over all admissible, pin-consistent pairings."""
    pinned_stamp_of = {number: stamp for number, stamp in pinned}
    pinned_stamps = set(pinned_stamp_of.values())
    free_numbers = [number for number in numbers if number not in pinned_stamp_of]
    free_stamps = sorted(stamp for stamp in stamps if stamp not in pinned_stamps)
    pair_weights = {(number, stamp): 0.0 for number in numbers for stamp in stamps}

    base = 0.0
    for number, stamp in pinned_stamp_of.items():
        if not math.isfinite(logs[(number, stamp)]):
            return pair_weights, 0.0, 0
        base += logs[(number, stamp)]

    admissible = []
    for permutation in itertools.permutations(free_stamps):
        total_log = base
        for number, stamp in zip(free_numbers, permutation):
            total_log += logs[(number, stamp)]
            if not math.isfinite(total_log):
                break
        else:
            admissible.append((total_log, permutation))
    if not admissible:
        return pair_weights, 0.0, 0

    peak = max(total_log for total_log, _ in admissible)
    total = 0.0
    for total_log, permutation in admissible:
        share = math.exp(total_log - peak)
        total += share
        for number, stamp in zip(free_numbers, permutation):
            pair_weights[(number, stamp)] += share
    for number, stamp in pinned_stamp_of.items():
        pair_weights[(number, stamp)] = total
    return pair_weights, total, len(admissible)


def marginals(entries, exits, components, pinned=()):
    """Weight share of every candidate stamp for every number."""
    numbers, stamps = validate(entries, exits, pinned)
    logs, _ = _pair_logs(entries, exits, components)
    pair_weights, total, _count = _admissible_sums(logs, numbers, stamps, pinned)
    if not total > 0.0:
        raise ValueError("No admissible pairing joins a positive stay density to every pair.")
    return {
        number: {stamp: pair_weights[(number, stamp)] / total for stamp in stamps}
        for number in numbers
    }


def best_pair(shares_for_number):
    """The stamp with the largest share; a clearing share is unique."""
    return max(shares_for_number.items(), key=lambda item: (item[1], item[0]))


def qualifies(share):
    return share >= QUORUM - _QUORUM_EPSILON


def analyze(entries, exits, components, pinned=()):
    """Per-number decisions plus the count of admissible pairings."""
    numbers, stamps = validate(entries, exits, pinned)
    logs, seconds = _pair_logs(entries, exits, components)
    pair_weights, total, count = _admissible_sums(logs, numbers, stamps, pinned)
    if not total > 0.0:
        raise ValueError("No admissible pairing joins a positive stay density to every pair.")
    shares = {
        number: {stamp: pair_weights[(number, stamp)] / total for stamp in stamps}
        for number in numbers
    }
    decisions = []
    for number in numbers:
        stamp, share = best_pair(shares[number])
        decisions.append({
            "number": number, "best_stamp": stamp, "best_share": share,
            "dwell_seconds": seconds[(number, stamp)], "qualified": qualifies(share),
        })
    return {"numbers": decisions, "admissible_pairings": count}


def share_of(entries, exits, components, number, stamp, pinned=()):
    return marginals(entries, exits, components, pinned)[number][stamp]
