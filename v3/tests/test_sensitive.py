def _names(blocks):
    return {f["name"] for b in blocks for f in b["fields"]}


def test_drops_identifiers_and_salary_people(m, fixture):
    blocks = m.drop_sensitive(m.parse_mod_summary(fixture("modsum_grant.html"))["blocks"])
    names = _names(blocks)
    assert not names & {"txtUEINumber", "Name", "Title", "HourlyRate", "HourWorkedprWeek", "FICA"}
    assert {"lblFedSalaries", "SalariesTotal", "ddlOrganizationAOs", "pctIndirectCost"} <= names


def test_invoice_uei_dropped_buckets_kept(m, fixture):
    blocks = m.drop_sensitive(m.parse_mod_summary(fixture("modsum_invoice_ee.html"))["blocks"])
    names = _names(blocks)
    assert "EUINumber" not in names
    assert {"AdjBgtSalariesDUI", "Comments", "FundSourceBudget2"} <= names


def test_identifier_names_from_live_forms(m):
    for name in ("txtUEINumber", "GranteeIdentifierUEI", "EUINumber", "VendorNumber",
                 "FEIN", "DUNS Number", "STARS Vendor Number"):
        assert m.SENSITIVE_NAME_RE.search(name), name
    for name in ("Reimbursement", "IndirectRate", "BgtSalariesDUI", "GranteeName", "ProteinCount"):
        assert not m.SENSITIVE_NAME_RE.search(name), name
