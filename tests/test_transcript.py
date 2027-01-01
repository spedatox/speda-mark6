from app.services.transcript import final_needed, summary

FALL, SPRING = "fall", "spring"
TERMS = [{"id": i, "title": i, "properties": {"Academic Year": "2025-26", "Season": s, "Status": "Past"}}
         for i, s in ((SPRING, "Spring"), (FALL, "Fall"))]


def course(code, letter, ects, term, status="Passed"):
    return {"id": f"{code}-{status}-{term}", "title": code,
            "properties": {"Code": code, "Letter": letter, "ECTS": ects, "Term": [term], "Status": status}}


SPRING_2026 = [course(c, letter, e, SPRING) for c, letter, e in (
    ("ECON100", "BA", 4), ("EPR122", "AA", 1), ("IUL152", "BA", 1), ("MIS101", "AA", 3), ("MIS112", "BA", 6),
    ("MIS142", "CC", 4), ("MIS213", "BA", 4), ("WED124", "AA", 4))] + [course("ENG102", "BA", 3, SPRING, "Exempt")]


def test_gpa_matches_the_one_the_university_published():
    assert summary(SPRING_2026, TERMS)["cgpa"] == 3.43


def test_a_course_counts_once():
    earned, exempt = course("EPR121", "BB", 2, FALL), course("EPR121", "BA", 2, SPRING, "Exempt")
    assert summary([earned, exempt], TERMS)["cgpa"] == 3.0
    retaken = [course("MIS141", "FF", 4, FALL, "Failed"), course("MIS141", "BB", 4, SPRING)]
    totals = summary(retaken, TERMS)
    assert totals["cgpa"] == 3.0 and [(t["term"], t["gpa"], t["cgpa"]) for t in totals["terms"]] == [
        (FALL, 0.0, 0.0), (SPRING, 3.0, 3.0)]


def test_final_needed_is_calculated_or_refused():
    data = {"Status": "In Progress", "Midterm": 42, "Midterm Weight": 25, "Final Weight": 50, "Homework Weight": 25}
    needed = final_needed(data)
    assert needed["not_scored_yet"] == ["Homework"]
    assert needed["final_for_overall_if_those_average"]["80"] == {
        "50": 39.0, "60": 59.0, "70": 79.0, "80": 99.0, "90": "out of reach"}
    assert final_needed({**data, "Homework": 85})["final_for_overall"]["60"] == 56.5
    assert "115%" in final_needed({**data, "Homework Weight": 40})
    assert final_needed({"Status": "In Progress", "Midterm": 99, "Midterm Weight": 50, "Final Weight": 50})[
        "final_for_overall"]["50"] == 1.0
    assert "Unknown" in final_needed({"Status": "In Progress", "Midterm": 100, "Final Weight": 50})
    assert final_needed({**data, "Final": 60}) is None and final_needed({**data, "Status": "Passed"}) is None
