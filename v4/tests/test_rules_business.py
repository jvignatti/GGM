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
        {"number": "EE-INV-Jul-2026-Town2-00010", "guid": "", "organization": "Town2", "parent_grant": "EE-2026-Town2-00002-GR2", "status": "Invoice in Process",
         "status_date": "08/01/26", "history": []},
        {"number": "EE-INV-Aug-2026-Town2-00011", "guid": "i2", "organization": "Town2", "parent_grant": "EE-2026-Town2-00002-GR2",
         "status": "Invoice Modifications Required", "status_date": "09/03/26",
         "history": [{"status": "Invoice Modifications Required", "at": "9/3/2026 9:00:00 AM"}]},
        {"number": "EE-INV-Sep-2026-Town2-00012", "guid": "i3", "organization": "Town2", "parent_grant": "EE-2026-Town2-00002-GR2",
         "status": "Program Coordinator In Review", "status_date": "10/02/26",
         "history": [{"status": "Program Coordinator In Review", "at": "10/2/2026 9:00:00 AM"}]},
    ]
    orgs = [{"guid": "o1", "name": "Town2", "insurance": {"policies": [
        {"type": "Auto", "expires": "11/20/2026"}, {"type": "WC", "expires": "07/01/2027"}]}}]
    c = m.build_compliance(grants, invoices, [], orgs, date(2026, 11, 2))
    docs = [x for x in c["late"] if x["reason"] != "not in GEARS"]   # never-created documents: next test
    assert [x["number"] for x in docs] == ["EE-INV-Jul-2026-Town2-00010"]
    assert docs[0]["due"] == "2026-08-07" and docs[0]["days"] == 87 and docs[0]["fy"] == "2026"
    assert c["sent_back"][0]["number"] == "EE-INV-Aug-2026-Town2-00011" and c["sent_back"][0]["days"] == 60
    assert c["waiting_shso"][0]["reason"] == "Program Coordinator In Review"
    assert c["delinquent"][0]["contacts"] == {"Project Director": "Pat"}
    assert [(x["reason"], x["days"]) for x in c["insurance"]] == [("Auto expires in 18 days (30-day notice)", 18)]
    assert invoices[2]["due"] == "2026-10-07" and invoices[2]["awaiting_payment"] is False


def test_doc_grant_key_uses_fiscal_year(m):
    # the number's year is the fiscal year for every month, Oct-Dec included
    assert m._doc_grant_key("EE-INV-Oct-2025-Chittenden-00003") == m._grant_key("EE", "Chittenden", "2025")
    assert m._doc_grant_key("EE-INV-Jul-2026-Town-00001") == m._grant_key("EE", "Town", "2026")
    assert m._doc_grant_key("EE-INV-Ext-2026-Town-00275") == m._grant_key("EE", "Town", "2026")


def test_october_invoice_uses_its_own_fiscal_years_grant(m):
    # FY2025 grant executed 2024-11-15; FY2026 grant executed 2025-12-01. An Oct-2025 invoice
    # (period Oct 2024) belongs to FY2025: catch-up from 2024-11-15, not from the FY2026 execution.
    ex = lambda d: [{"status": "Agreement Executed", "at": d}]
    grants = [{"guid": "a", "number": "EE-2025-Town-00001-GR1", "program": "EE", "status": "Agreement Executed",
               "history": ex("11/15/2024 9:00:00 AM"), "contacts": {}},
              {"guid": "b", "number": "EE-2026-Town-00002-GR2", "program": "EE", "status": "Agreement Executed",
               "history": ex("12/1/2025 9:00:00 AM"), "contacts": {}}]
    inv = [{"number": "EE-INV-Oct-2025-Town-00003", "guid": "i", "organization": "Town",
            "parent_grant": "EE-2025-Town-00001-GR1",
            "status": "Payment Processed", "status_date": "", "history": []}]
    m.build_compliance(grants, inv, [], [], date(2026, 11, 2))
    assert inv[0]["due"] == "2024-12-15"


# D-27: a report GEARS links to no grant is never assigned by its number. It is listed
# under parent_unknown with the grants it could belong to, and those grants' period is not called late.
def test_unlinked_report_is_never_guessed(m):
    ex = [{"status": "Agreement Executed", "at": "11/15/2025 9:00:00 AM"}]
    grants = [{"guid": "a", "number": "EDUC-2026-Town-00001-GR1", "program": "EDUC", "status": "Agreement Executed",
               "history": ex, "contacts": {}},
              {"guid": "b", "number": "EDUC-2026-Town-00002-GR2", "program": "EDUC", "status": "Agreement Executed",
               "history": ex, "contacts": {}}]
    q = [{"number": "EDUC-QTR5-2026-Town-00100", "guid": "q", "organization": "Town", "parent_grant": "",
          "status": "Progress Report Complete", "status_date": "", "history": []}]
    c = m.build_compliance(grants, [], q, [], date(2026, 12, 2))
    assert q[0]["due"] is None
    assert c["parent_unknown"][0]["number"] == "EDUC-QTR5-2026-Town-00100"
    assert c["parent_unknown"][0]["candidates"] == ["EDUC-2026-Town-00001-GR1", "EDUC-2026-Town-00002-GR2"]
    late = [x["number"] for x in c["late"] if x.get("period") == "QTR5"]
    assert late == []   # needs review, not late, for either candidate


def test_link_to_an_earlier_grant_number_counts(m):
    # GEARS renumbers a grant on signature/amendment; a report linked to the earlier number is linked
    ex = [{"status": "Agreement Executed", "at": "11/15/2025 9:00:00 AM"}]
    grants = [{"guid": "a", "number": "EE-2026-Town-00001-GR1-1", "number_history": ["EE-2026-Town-00001-GR1"],
               "program": "EE", "status": "Agreement Executed", "history": ex, "contacts": {}}]
    inv = [{"number": "EE-INV-Jan-2026-Town-00005", "guid": "i", "organization": "Town",
            "parent_grant": "EE-2026-Town-00001-GR1", "status": "Payment Processed", "status_date": "", "history": []}]
    c = m.build_compliance(grants, inv, [], [], date(2026, 12, 2))
    assert inv[0]["due"] == "2026-02-07" and c["parent_unknown"] == []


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


def test_vlct_insured_org_gets_no_insurance_notice(m):
    pol = [{"type": "Auto", "expires": "11/20/2026"}]
    orgs = [{"guid": "o1", "name": "Town of A", "insurance": {"vlct": True, "policies": pol}},
            {"guid": "o2", "name": "Town of B", "insurance": {"vlct": False, "policies": pol}},
            {"guid": "o3", "name": "Town of C", "insurance": {"policies": pol}}]
    c = m.build_compliance([], [], [], orgs, date(2026, 11, 2))
    assert [x["org"] for x in c["insurance"]] == ["Town of B", "Town of C"]


def test_org_refresh_skips_vlct_and_denied_only(m):
    vlct = {"insurance": {"vlct": True, "policies": []}}
    plain = {"insurance": {"vlct": False, "policies": []}}
    assert m.org_needs_no_refresh(vlct, ["Agreement Executed"]) is True
    assert m.org_needs_no_refresh(plain, ["Application Denied", "Application Denied"]) is True
    assert m.org_needs_no_refresh(plain, ["Application Denied", "Agreement Executed"]) is False
    assert m.org_needs_no_refresh(plain, []) is False          # not in the register: keep the normal rule


def test_blocked_retry_skips_denied(m):
    from datetime import datetime, timezone
    old = {"at": "2026-01-01T00:00:00+00:00"}
    store = {"a": {"detail_blocked": old, "status": "Application Denied", "number": "A"},
             "b": {"detail_blocked": old, "status": "Review Complete", "number": "B"}}
    assert [d["id"] for d in m.blocked_due(store, datetime(2026, 11, 30, tzinfo=timezone.utc))] == ["B"]


def test_missing_documents_are_late_but_ext_never(m):
    """A required invoice month / quarterly report with no document in GEARS is late once past due;
    a month that has a document, in any status, is not repeated; Ext is optional."""
    hist = [{"status": "Agreement Executed", "at": "10/15/2025 9:00:00 AM"}]
    grants = [{"guid": "g1", "number": "EE-2026-Town-00001-GR1", "organization": "Town", "program": "EE",
               "status": "Agreement Executed", "history": hist},
              {"guid": "g9", "number": "EE-2026-Den-00009-GR9", "organization": "Den", "program": "EE",
               "status": "Application Denied", "history": hist}]
    months = ["Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul"]
    invoices = [{"number": f"EE-INV-{mo}-2026-Town-000{i:02d}", "guid": f"i{i}", "organization": "Town",
                 "status": "Payment Processed", "history": [], "parent_grant": "EE-2026-Town-00001-GR1"}
                for i, mo in enumerate(months)]
    qtrs = [{"number": "EE-QTR1-2026-Town-00001", "guid": "q1", "organization": "Town",
             "status": "Progress Report Complete", "history": [], "parent_grant": "EE-2026-Town-00001-GR1"}]
    c = m.build_compliance(grants, invoices, qtrs, [], date(2026, 11, 30))
    missing = sorted(x["period"] for x in c["late"] if x["reason"] == "not in GEARS")
    assert missing == sorted(["Aug", "Sep", "QTR2", "QTR3", "QTR4", "QTR5"])
    one = next(x for x in c["late"] if x.get("period") == "Aug")
    assert one["due"] == "2026-09-07" and one["days"] == 84 and one["fy"] == "2026"
    assert one["key"] == "missing|g1|Aug" and one["grant"] == "EE-2026-Town-00001-GR1"
    assert not any("Den" in x["number"] for x in c["late"])      # denied applications: nothing is due


def test_unlinked_documents_cover_grants_sharing_a_key(m):
    """Two EDUC grants for one org and FY; two QTR5 reports with no GEARS parent link: neither grant
    is reported as missing its QTR5 (matched by elimination)."""
    hist = [{"status": "Agreement Executed", "at": "10/15/2025 9:00:00 AM"}]
    grants = [{"guid": f"g{i}", "number": f"EDUC-2026-Rut-0000{i}-GR{i}", "organization": "Rut", "program": "EDUC",
               "status": "Agreement Executed", "history": hist} for i in (1, 2)]
    qtrs = [{"number": f"EDUC-QTR5-2026-Rut-0010{i}", "guid": f"q{i}", "organization": "Rut",
             "status": "Progress Report Complete", "history": [], "parent_grant": ""} for i in (1, 2)]
    c = m.build_compliance(grants, [], qtrs, [], date(2026, 11, 30))
    assert not [x for x in c["late"] if x.get("period") == "QTR5"]


# D-28: spent comes from the grant's own submitted invoices; the Financial Report is a
# cross-check. GR2030: the report lists the 402 line under two account codes at twice the real amount.
def _inv(num, status, fed, cash=0.0, ink=0.0, req=0.0):
    return {"number": num, "status": status, "buckets": {"FedShare": {"current": fed}, "CashMatch": {"current": cash},
            "InKindMatch": {"current": ink}, "MatchAmt": {"current": req}}}


def test_grant_money_from_invoices_and_flags(m):
    g = {"program": "EE", "fields": {"AllFundsTotalCumulative": "$191,855.00", "lblApvProgramTotal": "$191,855.00",
                                     "lblOPDUIMatch": "$47,963.75", "lblApvProgramTotalMatch": "$239,818.75"}}
    inv = [_inv("EE-INV-Aug-2026-W-00252", "Payment Processed", 20720.32, req=5180.08),
           _inv("EE-INV-Sep-2026-W-00273", "Payment Processed", 21172.16, ink=100.0, req=5293.04),
           _inv("EE-INV-Oct-2026-W-00300", "Invoice in Process", 999.0)]          # not submitted: not claimed
    row = lambda ea, sep: {"EA": ea, "Monthly September": f"{sep:,.2f}", "Total Monthly": sep, "Total Monthly Match": 0.0}
    fr = [row("NH26402-122", 29061.32), row("NH26402-123", 29061.32), row("NH26164-122", 12831.16)]
    money = m.grant_money(g, inv, fr, [])
    assert money["award"] == 191855.0 and money["award_source"] == "agreement (cumulative total)"
    assert money["match_committed"] == 47963.75 and money["total_project"] == 239818.75
    assert money["claimed"] == 41892.48 and money["claimed_source"] == "invoices"
    assert money["claimed_by_month"]["Sep"] == 21172.16 and money["claimed_by_month"]["Oct"] == 0
    assert money["match_provided"] == 100.0 and money["match_required"] == 10473.12
    codes = {f["code"] for f in money["flags"]}
    assert codes == {"fr_mismatch", "fr_duplicate_rows", "match_fr_mismatch"}
    assert [f["eas"] for f in money["flags"] if f["code"] == "fr_duplicate_rows"] == [["NH26402-122", "NH26402-123"]]


@pytest.mark.parametrize("gap, flagged", [(0.99, False), (1.00, True), (1.01, True)])
def test_a_gap_of_exactly_one_dollar_is_flagged(m, gap, flagged):
    """Whatever order the invoices come in: adding them as floats put an exact $1.00 gap on either side of the limit."""
    inv = [_inv(f"EDUC-INV-{mon}-2026-T-0000{i}", "Payment Processed", fed)
           for i, (mon, fed) in enumerate([("Oct", 0.1), ("Nov", 0.2), ("Dec", 1000.3), ("Jan", 4314.53)])]
    for order in (inv, inv[::-1]):
        total = round(0.1 + 0.2 + 1000.3 + 4314.53 + gap, 2)
        fr = [{"EA": "NH26402-100", "Total Monthly": total, "Total Monthly Match": 0.0}]
        codes = {f["code"] for f in m.grant_money({"program": "EDUC", "fields": {}}, order, fr, [])["flags"]}
        assert ("fr_mismatch" in codes) is flagged


def test_grant_money_blocked_invoices_use_report_and_say_so(m):
    g = {"program": "EDUC", "fields": {}}
    inv = [{"number": "EDUC-INV-Jan-2026-V-00001", "status": "Payment Processed", "buckets": {}}]
    money = m.grant_money(g, inv, [{"EA": "x", "Total Monthly": 500.0, "Total Monthly Match": 0.0}], [])
    assert money["claimed"] == 500.0 and money["claimed_source"] == "financial report"
    assert money["flags"][0]["code"] == "invoices_unreadable" and money["claimed_by_month"] is None


def test_grant_money_flags_inconsistent_agreement(m):
    g = {"program": "EE", "fields": {"lblApvProgramTotal": "$71,000.00", "lblOPDUIMatch": "$22,737.50",
                                     "lblApvProgramTotalMatch": "$113,687.50"}}
    money = m.grant_money(g, [], [], [])
    assert [f["code"] for f in money["flags"]] == ["fields_inconsistent"]
    assert money["award"] == 71000.0 and money["award_source"] == "agreement (approved federal total)"


def test_amount_parser_commas_and_versions(m):
    assert m.amount(["$1,000.00", "$1,234,567.89"]) == 1234567.89
    assert m.amount("(1,250.00)") == -1250.0
    assert m.amount("") is None and m.amount("N/A") is None
