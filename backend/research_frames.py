"""Closed-bar alignment and forward validation for hourly Supertrend research."""
from collections import defaultdict
from statistics import mean, median

HOUR = 3_600_000
RANGE = ("tight", "wide")
TREND = ("start", "run")


def aggregate(bars, size):
    # UTC 00:00 boundaries, discard partial buckets on both ends.
    offset = (-bars[0]["ts"] // HOUR) % size
    result = []
    for i in range(offset, len(bars)-size+1, size):
        chunk = bars[i:i+size]
        result.append(dict(ts=chunk[0]["ts"], o=chunk[0]["o"], c=chunk[-1]["c"],
                           h=max(b["h"] for b in chunk), l=min(b["l"] for b in chunk)))
    return result


def align(rows, quarters, four, daily):
    for row in rows:
        close = row["ts"] + HOUR
        short = quarters.get(close)
        swing = four.get(close // (4*HOUR) * (4*HOUR))
        day = daily.get(close // (24*HOUR) * (24*HOUR))
        side = row["side"]
        score = None
        if short and swing and day:
            score = sum((short == side, swing["side"] == side, day == side,
                         row["er"] >= .3))
        row["mtf"] = dict(short=short, swing=swing["side"] if swing else None,
                          regime=swing["state"] if swing else None, day=day, score=score)


def lifecycle(flips):
    """Group completed forward windows by features known at the flip close."""
    groups = defaultdict(list)
    for row, outcome in flips:
        scale = row["atrPct"]
        if not scale:
            continue
        age = row["legHours"]
        deviation = row["emaGap"]
        result = (outcome["favorable"]/scale, outcome["adverse"]/scale, outcome["gain"],
                  outcome["aligned"])
        groups["all"].append(result)
        groups["early" if age <= 6 else "middle" if age <= 12 else "old"].append(result)
        groups[row["distance"]].append(result)
        groups["behind" if deviation < 0 else "normal" if deviation < 2 else "extended"].append(result)
        groups[row["momentum"]].append(result)
        if age > 12 and row["distance"] == "far":
            groups["oldFar"].append(result)
        else:
            groups["rest"].append(result)

    stats = {}
    for key, values in groups.items():
        favorable, adverse, gain, aligned = zip(*values)
        stats[key] = dict(count=len(values), favorable=median(favorable), adverse=median(adverse),
                          noRoom=mean(x < 1 for x in favorable), gain=mean(gain), aligned=mean(aligned))
    return stats


def validate(rows, samples, hours):
    groups = defaultdict(list)
    next_trend = next_range = 0
    for i, (row, outcome) in enumerate(samples):
        context = row["mtf"]
        state = row["state"]
        side = row["side"]
        future = rows[i+hours]["state"]
        # For decay, compare against the direction before the six-bar ER decline.
        direction = 1 if outcome["rising"] else -1 if outcome["falling"] else 0
        record = (direction == side, direction == -side, outcome["gain"],
                  future in TREND, future in RANGE)
        groups[state].append(record)
        if i >= 6 and state in ("run", "fade") and rows[i-6]["state"] in TREND:
            groups["decay" if state == "fade" else "running"].append(
                (direction == rows[i-6]["side"], direction == -rows[i-6]["side"],
                 outcome["gain"] * side * rows[i-6]["side"], future in TREND, future in RANGE))
        if state in RANGE:
            key = "rangeUp" if row["delta"] > 0 else "rangeDown"
            groups[key].append(record)
            if i >= next_range:
                groups[key + "Spaced"].append(record)
                next_range = i + hours
        if state in TREND:
            key = "trendUp" if row["delta"] > 0 else "trendDown"
            groups[key].append(record)
            if i >= next_trend:
                groups[key + "Spaced"].append(record)
                next_trend = i + hours
        if not row["flip"]:
            continue
        groups["flips"].append(record)
        if context["score"] is not None:
            groups[str(context["score"])].append(record)
        if context["swing"] and context["day"]:
            groups["both" if context["swing"] == context["day"] == side
                   else "against" if context["swing"] == context["day"] else "mixed"].append(record)
        if state in RANGE and context["swing"]:
            groups["range"].append(record)
            if context["regime"] in TREND:
                groups["resume" if context["swing"] == side else "counter"].append(record)
            else:
                groups["other"].append(record)

    result = {}
    for name, values in groups.items():
        aligned, reversed_, gain, trending, ranging = zip(*values)
        result[name] = dict(count=len(values), aligned=mean(aligned), reverse=mean(reversed_),
                            gain=mean(gain), trending=mean(trending), ranging=mean(ranging))
    return result
