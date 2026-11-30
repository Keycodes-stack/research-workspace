

def test_pdf_control_char_degree_sign_is_read_as_degree():
    from app.verification.text import normalize, number_units
    assert "190°C" in normalize("complete degradation occurs at above 190\x02C. In addition")
    assert ("190", "c") in number_units("degradation around 190\x02C. Quantification")
    assert normalize("a\x01b") == "ab"


def test_units_are_measurement_units_not_labels_or_counts():
    from app.verification.text import number_units, semantic_problem
    assert number_units("A 2023 review of 20 patients and 1 daughter at the 2022 FIFA World Cup") == set()
    assert number_units("a four-year field test") == {("4", "year")}
    assert number_units("10 mg/kg for a 12-week course at 85 °C") == {("10", "mg/kg"), ("12", "week"), ("85", "c")}
    src = "In a 2023 review, devices kept 80% efficiency during a four-year outdoor test."
    assert semantic_problem("A 2023 review found devices lasted 4 years outdoors.", src, src, src) is None
    # a real unit change is still caught
    assert semantic_problem("Devices lasted 4 months outdoors.", src, src, src) == "unit_mismatch:4 month"

def test_number_attachments_keep_same_number_apart():
    from app.verification.text import number_attachments
    m = number_attachments(
        "The enzyme retained 80% of its activity after 30 minutes at 60 °C but lost all activity at 80 °C.")
    assert ("80", ("unit", "%")) in m and ("80", ("unit", "c")) in m
    assert "reta" in m[("80", ("unit", "%"))] and "reta" not in m[("80", ("unit", "c"))]
    assert "lost" in m[("80", ("unit", "c"))] and "lost" not in m[("80", ("unit", "%"))]
    # the attachment word itself ("weeks") is not a neighbour of its own number
    m = number_attachments("Stable for 12 weeks at 4 °C")
    assert m[("12", ("unit", "week"))] == {"stab"}
    assert m[("4", ("unit", "c"))] == {"week"}


def test_association_problem_catches_swaps_and_passes_true_claims():
    from app.verification.text import association_problem
    src = "Nausea occurred in 14% of the treated group and in 6% of the placebo group."
    assert association_problem("Nausea occurred in 14% of the placebo group",
                               "Nausea occurred in 14% of the treated group", src, src) == "number_association:14 plac"
    enz = "The enzyme retained 80% of its activity after 30 minutes at 60 °C but lost all activity at 80 °C."
    assert association_problem("The enzyme retained 80% of its activity after 30 minutes at 80 °C",
                               "retained 80% of its activity after 30 minutes at 60 °C", enz, enz) == "number_association:80 minu"
    assert association_problem("The enzyme retained activity at 80 °C",
                               "lost all activity at 80 °C", enz, enz) == "number_association:80 enzy"
    assert association_problem("All activity was lost at 80 °C",
                               "lost all activity at 80 °C", enz, enz) is None
    assert association_problem("The enzyme kept 80% of its activity after 30 minutes at 60 °C",
                               "retained 80% of its activity after 30 minutes at 60 °C", enz, enz) is None


def test_causal_upgrade_needs_a_causal_verb_in_the_source():
    from app.verification.text import semantic_problem
    src = "Addition of 5 mM calcium chloride improved thermal stability."
    assert semantic_problem("Calcium chloride caused thermal stability",
                             "Addition of 5 mM calcium chloride improved thermal stability",
                             src, src) == "causal_upgrade"
    src2 = "Storage above 8 °C led to a 5% potency loss within two weeks."
    assert semantic_problem("Storage above 8 °C caused a 5% potency loss within two weeks",
                            "Storage above 8 °C led to a 5% potency loss within two weeks",
                            src2, src2) is None
