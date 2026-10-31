def test_mod_summary_blocks(m, fixture):
    d = m.parse_mod_summary(fixture("modsum_grant.html"))
    assert d["doc"] == "EDUC-2026-TestTown-00001-GR9001-1"
    assert len(d["blocks"]) == 3
    assert d["blocks"][0]["saved"] == "6/10/2025 8:40:08 AM"
    assert d["blocks"][0]["fields"][0] == {"name": "ddlOrganizationAOs", "value": "Alex Example",
                                           "f": 1, "r": 1, "s": 1, "p": 1}


def test_qtr_measures(m, fixture):
    d = m.fields_to_dict(m.parse_mod_summary(fixture("modsum_qtr_educ.html"))["blocks"])
    assert d["CurrentTotal"] == ["710", "54", "8"]
    assert d["Comment"] == "Teens and adults."


def test_status_history(m, fixture):
    h = m.parse_status_history(fixture("status_history.html"))
    assert h["doc"] == "EDUC-INV-Aug-2026-TestTown-00290"
    assert [s["status"] for s in h["steps"]][-1] == "Payment Processed"
    assert h["steps"][3] == {"seq": 4, "status": "Program Administrator In Review",
                             "at": "9/28/2026 2:55:39 PM", "person": "Test Admin", "notes": ""}


def test_attachments_count_only(m, fixture):
    assert m.count_attachments(fixture("attachments.html")) == {
        "doc": "EDUC-INV-Aug-2026-TestTown-00290", "count": 3}


def test_org_page(m, fixture):
    assert m.parse_org_page(fixture("org_page.html")) == {
        "name": "Town of Testville", "phone": "802-555-0100", "address": "PO Box 1",
        "address2": "", "city": "Testville", "zip": "05999"}


def test_insurance_dates(m, fixture):
    ins = m.parse_insurance(fixture("insurance.html"))
    assert ins["year"] == "2027"
    assert len(ins["policies"]) == 6
    assert {"type": "Auto", "amount": "1,000,000.00", "effective": "07/01/2026",
            "expires": "07/01/2027"} in ins["policies"]
    assert {"type": "WC", "amount": "500,000.00", "effective": "01/01/2026",
            "expires": "01/01/2027"} in ins["policies"]
    assert "COI" not in str(ins)
