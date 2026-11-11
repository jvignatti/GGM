from datetime import date

import pytest

EXEC = date(2026, 1, 5)
AMEND = [(date(2026, 3, 27), date(2026, 6, 11))]

RUTLAND = [{"seq": i + 1, "status": s, "at": at, "person": "P", "notes": ""} for i, (s, at) in enumerate([
    ("Application in Process", "5/30/2025 7:59:24 AM"),
    ("Application Submitted", "6/18/2025 9:58:36 AM"),
    ("Application In Review", "6/18/2025 9:58:37 AM"),
    ("Agreement Executed", "1/5/2026 2:56:34 PM"),
    ("Amendment Request In Process", "3/27/2026 11:52:44 AM"),
    ("Amendment Request Submitted", "3/30/2026 1:14:47 PM"),
    ("Agreement Executed", "6/11/2026 11:03:09 AM"),
])]


@pytest.mark.parametrize("period_end,freezes,expected", [
    (date(2025, 10, 31), [], date(2026, 2, 4)),        # ended before execution: 30-day catch-up
    (date(2026, 1, 31), [], date(2026, 2, 7)),         # normal: the 7th of the next month
    (date(2026, 3, 31), AMEND, date(2026, 7, 7)),      # due Apr 7 fell inside the freeze
    (date(2026, 3, 31), [(date(2026, 3, 27), None)], None),   # amendment still open
    (date(2026, 6, 30), AMEND, date(2026, 7, 7)),      # due after the freeze: unaffected
])
def test_invoice_due(m, period_end, freezes, expected):
    assert m.invoice_due(period_end, EXEC, freezes) == expected


def test_invoice_not_due_before_execution(m):
    assert m.invoice_due(date(2025, 10, 31), None, []) is None


def test_qtr_due(m):
    assert m.qtr_due(date(2025, 12, 31), date(2025, 10, 1), []) == date(2026, 1, 7)


def test_freezes_from_history(m):
    assert m.freezes_from_history(RUTLAND) == AMEND


def test_cycle_times_rutland(m):
    assert m.cycle_times(RUTLAND) == {"started": "2025-05-30", "submitted": "2025-06-18",
                                      "executed": "2026-01-05", "days_submit_to_execute": 201}


def test_held_days_and_resubmission(m):
    steps = [{"status": "Invoice Submitted", "at": "9/1/2026 9:00:00 AM"},
             {"status": "Invoice Modifications Required", "at": "9/3/2026 9:00:00 AM"}]
    assert m.held_days(steps, date(2026, 9, 13)) == 10
    steps.append({"status": "Invoice Modifications Submitted", "at": "9/5/2026 9:00:00 AM"})
    assert m.held_days(steps, date(2026, 9, 13)) == 0


@pytest.mark.parametrize("today,tier", [
    (date(2027, 6, 24), "7"), (date(2027, 6, 20), "15"), (date(2027, 6, 5), "30"),
    (date(2027, 5, 20), "45"), (date(2027, 5, 1), None), (date(2027, 7, 2), "expired"),
])
def test_insurance_tier(m, today, tier):
    assert m.insurance_tier(date(2027, 7, 1), today) == tier


def test_awaiting_payment(m):
    assert not m.is_awaiting_payment("Program Coordinator In Review")
    assert m.is_awaiting_payment("Program Administrator In Review")
    assert m.is_awaiting_payment("Accounts Payable Processing")
    assert not m.is_awaiting_payment("Payment Processed")


@pytest.mark.parametrize("number,expected", [
    ("EE-INV-Jul-2026-Woodstock-00217", date(2026, 7, 31)),
    ("EDUC-INV-Feb-2028-X-00001", date(2028, 2, 29)),
    # the year in an invoice number is the FISCAL year: Oct-Dec belong to the previous calendar year
    ("EE-INV-Oct-2025-Chittenden-00003", date(2024, 10, 31)),
    ("EDUC-INV-Dec-2026-X-00001", date(2025, 12, 31)),
    ("EDUC-INV-Sep-2026-VTSAS-00319", date(2026, 9, 30)),
    ("EDUC-QTR1-2026-WindhamCSD-00071", date(2025, 12, 31)),
    ("DRE-QTR3-2026-VTDPS-00002", date(2026, 6, 30)),
    ("EE-QTR5-2025-Woodstock-00108", date(2025, 9, 30)),
])
def test_period_end_from_number(m, number, expected):
    assert m.period_end(number) == expected


def test_compliance_lists(m):
    grants = [{"guid": "g1", "number": "EE-2026-Town-00001-GR1", "organization": "Town",
               "program": "EE", "status": "Delinquent", "history": [], "contacts": {"Project Director": "Pat"}},
              {"guid": "g2", "number": "EE-2026-Town2-00002-GR2", "organization": "Town2", "program": "EE",
               "status": "Agreement Executed", "history": RUTLAND[3:4], "contacts": {}}]
    invoices = [
        {"number": "EE-INV-Jul-2026-Town2-00010", "guid": "", "organization": "Town2", "status": "Invoice in Process",
         "status_date": "08/01/26", "history": []},
        {"number": "EE-INV-Aug-2026-Town2-00011", "guid": "i2", "organization": "Town2",
         "status": "Invoice Modifications Required", "status_date": "09/03/26",
         "history": [{"status": "Invoice Modifications Required", "at": "9/3/2026 9:00:00 AM"}]},
        {"number": "EE-INV-Sep-2026-Town2-00012", "guid": "i3", "organization": "Town2",
         "status": "Program Coordinator In Review", "status_date": "10/02/26",
         "history": [{"status": "Program Coordinator In Review", "at": "10/2/2026 9:00:00 AM"}]},
    ]
    orgs = [{"guid": "o1", "name": "Town2", "insurance": {"policies": [
        {"type": "Auto", "expires": "11/20/2026"}, {"type": "WC", "expires": "07/01/2027"}]}}]
    c = m.build_compliance(grants, invoices, [], orgs, date(2026, 11, 2))
    assert [x["number"] for x in c["late"]] == ["EE-INV-Jul-2026-Town2-00010"]
    assert c["late"][0]["due"] == "2026-08-07" and c["late"][0]["days"] == 87
    assert c["sent_back"][0]["number"] == "EE-INV-Aug-2026-Town2-00011" and c["sent_back"][0]["days"] == 60
    assert c["waiting_shso"][0]["reason"] == "Program Coordinator In Review"
    assert c["delinquent"][0]["contacts"] == {"Project Director": "Pat"}
    assert [(x["reason"], x["days"]) for x in c["insurance"]] == [("Auto expires in 18 days (30-day notice)", 18)]
    assert invoices[2]["due"] == "2026-10-07" and invoices[2]["awaiting_payment"] is False


def test_doc_grant_key_uses_fiscal_year(m):
    # the number's year is the fiscal year for every month, Oct-Dec included
    assert m._doc_grant_key("EE-INV-Oct-2025-Chittenden-00003") == m._grant_key("EE", "Chittenden", "2025")
    assert m._doc_grant_key("EE-INV-Jul-2026-Town-00001") == m._grant_key("EE", "Town", "2026")


def test_october_invoice_uses_its_own_fiscal_years_grant(m):
    # FY2025 grant executed 2024-11-15; FY2026 grant executed 2025-12-01. An Oct-2025 invoice
    # (period Oct 2024) belongs to FY2025: catch-up from 2024-11-15, not from the FY2026 execution.
    ex = lambda d: [{"status": "Agreement Executed", "at": d}]
    grants = [{"guid": "a", "number": "EE-2025-Town-00001-GR1", "program": "EE", "status": "Agreement Executed",
               "history": ex("11/15/2024 9:00:00 AM"), "contacts": {}},
              {"guid": "b", "number": "EE-2026-Town-00002-GR2", "program": "EE", "status": "Agreement Executed",
               "history": ex("12/1/2025 9:00:00 AM"), "contacts": {}}]
    inv = [{"number": "EE-INV-Oct-2025-Town-00003", "guid": "i", "organization": "Town",
            "status": "Payment Processed", "status_date": "", "history": []}]
    m.build_compliance(grants, inv, [], [], date(2026, 11, 2))
    assert inv[0]["due"] == "2024-12-15"


def test_parent_grant_from_side_panel_wins(m):
    ex = [{"status": "Agreement Executed", "at": "1/2/2026 9:00:00 AM"}]
    grants = [{"guid": "b", "number": "EE-2026-Town-00002-GR2", "program": "EE", "status": "Agreement Executed",
               "history": ex, "contacts": {}}]
    # number says FY2025, GEARS' side panel says it belongs to the FY2026 grant
    inv = [{"number": "EE-INV-Nov-2025-Town-00004", "guid": "i", "organization": "Town", "status": "Payment Processed",
            "status_date": "", "history": [], "parent_grant": "EE-2026-Town-00002-GR2"}]
    m.build_compliance(grants, inv, [], [], date(2026, 11, 2))
    assert inv[0]["due"] is not None


def test_freeze_ending_early_in_month_resumes_on_the_7th(m):
    assert m.invoice_due(date(2026, 3, 31), EXEC, [(date(2026, 3, 27), date(2026, 6, 3))]) == date(2026, 6, 7)
