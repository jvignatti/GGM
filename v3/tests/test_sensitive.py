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


# 2026-11-11 audit: EDUC application salary tables carry PersonName / PersonTitle
# in a block that has no HourlyRate field, so the marker rule above never fired and
# 89 grants were published with staff names. Names and titles go regardless of block.
def _blocks(*names):
    return [{"title": "Salaries", "fields": [{"name": n, "value": "x"} for n in names]}]


def test_salary_people_dropped_without_rate_marker(m):
    names = _names(m.drop_sensitive(_blocks("PersonName", "PersonTitle", "PersonNameOP", "PersonTitleDUI",
                                             "HourlyRateDRE", "SalariesCost", "HourlyRateTotal", "lblFedSalaries")))
    assert not names & {"PersonName", "PersonTitle", "PersonNameOP", "PersonTitleDUI", "HourlyRateDRE"}
    assert {"SalariesCost", "HourlyRateTotal", "lblFedSalaries"} <= names


def test_publish_scrub_drops_person_fields_at_any_depth(m):
    ds = {"grants": [{"fields": {"PersonName": ["A", "B"], "PersonTitleOP": ["Officer"], "HourlyRate": "$30",
                                 "HourlyRateTotal": "$450", "PersonnelTotalOP": "$1", "lblProjectDirector": "Pat"}}]}
    out = m.scrub_sensitive(ds)["grants"][0]["fields"]
    assert set(out) == {"HourlyRateTotal", "PersonnelTotalOP", "lblProjectDirector"}
