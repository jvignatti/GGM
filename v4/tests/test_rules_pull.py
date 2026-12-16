import pytest

INV, QTR, GRANT = "invoice", "qtr", "grant"


def rec(status, **kw):
    return {"status": status, "has_full": kw.get("has_full", True),
            "has_history": kw.get("has_history", False), "following": kw.get("following", False),
            "frozen": kw.get("frozen", False)}


CASES = [
    # (kind, prior record, new status, renamed, expected)
    (INV, None, "Invoice in Process", False, set()),
    (INV, None, "Program Coordinator In Review", False, {"full", "history"}),
    (INV, rec("Invoice in Process", has_full=False), "Invoice Submitted", False, {"full", "history"}),
    (INV, rec("Invoice in Process", has_full=False), "Program Coordinator In Review", False, {"full", "history"}),
    (INV, rec("Program Coordinator In Review"), "Program Administrator In Review", False, set()),
    (INV, rec("Program Administrator In Review"), "Accounts Payable Processing", False, set()),
    (INV, rec("Program Coordinator In Review"), "Invoice Modifications Required", False, {"full", "history"}),
    (INV, rec("Invoice Modifications Required", following=True), "Invoice Modifications Submitted", False, {"full", "history"}),
    (INV, rec("Program Coordinator In Review", following=True), "Program Administrator In Review", False, {"full", "history"}),
    # reaching paid rereads the amounts: a full read taken earlier may hold draft figures
    (INV, rec("Accounts Payable Processing"), "Payment Processed", False, {"full", "history"}),
    (INV, rec("Accounts Payable Processing", has_full=False), "Payment Processed", False, {"full", "history"}),
    (INV, None, "Payment Processed", False, {"full", "history"}),
    (INV, rec("Payment Processed", has_history=True, frozen=True), "Payment Processed", False, set()),
    (INV, rec("Program Coordinator In Review"), "Program Coordinator In Review", False, set()),
    (QTR, None, "Progress Report In Process", False, set()),
    (QTR, rec("Progress Report In Process", has_full=False), "Progress Report in Review", False, {"full", "history"}),
    (QTR, rec("Progress Report in Review"), "Progress Report Modifications Required", False, {"full", "history"}),
    (QTR, rec("Progress Report in Review"), "Progress Report Complete", False, {"full", "history"}),
    (GRANT, None, "Application In Review", False, {"history", "full"}),
    (GRANT, rec("Application In Review"), "Review Complete", False, {"history"}),
    (GRANT, rec("Review Complete"), "Agreement Executed", False, {"history", "full"}),
    (GRANT, rec("Agreement Executed"), "Amendment Request In Process", False, {"history"}),
    (GRANT, rec("Agreement Executed"), "Agreement Executed", True, {"history", "full"}),
    (GRANT, rec("Agreement Executed"), "Agreement Executed", False, set()),
    (GRANT, rec("Review Complete"), "Delinquent", False, {"history"}),
]


@pytest.mark.parametrize("kind,prior,status,renamed,expected", CASES)
def test_decide_pull(m, kind, prior, status, renamed, expected):
    assert m.decide_pull(kind, prior, status, renamed) == expected


def test_unknown_status_raises(m):
    with pytest.raises(ValueError, match="unknown"):
        m.decide_pull(INV, None, "Invoice Teleported")


def test_following_set_on_regression_and_cleared_when_done(m):
    r = rec("Program Coordinator In Review")
    m.mark_following(r, INV, "Invoice Modifications Required")
    assert r["following"] is True
    m.mark_following(r, INV, "Payment Processed")
    assert r["following"] is False


def test_status_match_is_case_insensitive(m):
    assert m.decide_pull(QTR, None, "progress report IN REVIEW") == {"full", "history"}
