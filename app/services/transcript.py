"""GPA and exam arithmetic over the HQ Transcript, so no model ever does it by hand.

Letters come from OBS. The university grades on a curve, so a letter is never derived from a score.
"""
POINTS = {"AA": 4.0, "BA": 3.5, "BB": 3.0, "CB": 2.5, "CC": 2.0, "DC": 1.5, "DD": 1.0, "FD": 0.5, "FF": 0.0}
SEASONS = {"Fall": 0, "Spring": 1, "Summer": 2}
PARTS = ("Midterm", "Final", "Homework", "Attendance")
TARGETS = (50, 60, 70, 80, 90)
OTHER_WORK = (100, 80, 60)


def term_order(term):
    props = term["properties"]
    return props.get("Academic Year") or "", SEASONS.get(props.get("Season"), 0)


def counted(rows, order):
    """One graded row per course: an earned grade beats an exemption, then the latest attempt counts."""
    best = {}
    for row in rows:
        props = row["properties"]
        if props.get("Letter") not in POINTS or not props.get("ECTS"):
            continue
        rank = (props.get("Status") != "Exempt", order.get((props.get("Term") or [None])[0], ("", 0)))
        key = props.get("Code") or row["id"]
        if key not in best or rank > best[key][0]:
            best[key] = (rank, row)
    return [row for _, row in best.values()]


def gpa(rows):
    """ECTS-weighted average and the ECTS behind it."""
    ects = sum(row["properties"]["ECTS"] for row in rows)
    points = sum(row["properties"]["ECTS"] * POINTS[row["properties"]["Letter"]] for row in rows)
    return (round(points / ects + 1e-9, 2) if ects else None), ects


def summary(rows, terms):
    """Each term's GPA, and the CGPA of everything graded up to it. A term in progress has no GPA yet."""
    order = {term["id"]: term_order(term) for term in terms}
    out = []
    for term in sorted(terms, key=term_order):
        if term["properties"].get("Status") == "Upcoming":
            continue
        mine = [r for r in rows if term["id"] in r["properties"].get("Term", [])]
        states = {r["properties"].get("Status") for r in mine}
        closed = "In Progress" not in states and states & {"Passed", "Failed"}
        average, ects = gpa(counted(mine, order))
        so_far = [r for r in rows if order.get((r["properties"].get("Term") or [None])[0], ("~", 0)) <= order[term["id"]]]
        out.append({"id": term["id"], "term": term["title"], "gpa": average if closed else None,
                    "graded_ects": ects or None, "cgpa": gpa(counted(so_far, order))[0]})
    overall, ects = gpa(counted(rows, order))
    return {"cgpa": overall, "graded_ects": ects, "terms": out}


def final_needed(props):
    """The final score each overall score takes, or what has to be known first. None once the final is in."""
    if props.get("Status") != "In Progress" or props.get("Final") is not None:
        return None
    weights = {part: props.get(f"{part} Weight") or 0 for part in PARTS}
    if not weights["Final"] or (props.get("Midterm") is not None and not weights["Midterm"]):
        return "Unknown until the midterm and final weights are recorded."
    if sum(weights.values()) != 100:
        return f"Unknown: the recorded weights add up to {sum(weights.values()):g}%, not 100%."
    earned = sum(props[p] * weights[p] / 100 for p in PARTS if p != "Final" and props.get(p) is not None)
    open_parts = [p for p in PARTS if p != "Final" and weights[p] and props.get(p) is None]
    open_weight = sum(weights[p] for p in open_parts)

    def table(other):
        out = {}
        for target in TARGETS:
            score = (target - earned - other * open_weight / 100) / (weights["Final"] / 100)
            out[str(target)] = "out of reach" if score > 100 else max(0, round(score, 1))
        return out

    if not open_parts:
        return {"final_for_overall": table(0)}
    return {"not_scored_yet": open_parts, "final_for_overall_if_those_average": {str(o): table(o) for o in OTHER_WORK}}
