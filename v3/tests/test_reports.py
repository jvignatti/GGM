import pytest


def test_org_details_report_is_never_scraped(m):
    names = {n for _, n in m.CYCLE_REPORTS + m.URL_REPORTS + m.ANNUAL_REPORTS}
    assert "Organization Details Report" not in names


def test_no_absolute_user_paths(m):
    src = (m.V3_ROOT / "scripts" / "master_scrape_v3.py").read_text(encoding="utf-8")
    assert "C:\\Users" not in src and "SHSO\\scripts" not in src


def test_grid_keeps_document_links(m, fixture):
    _, rows, total = m.parse_kendo_grid(fixture("aot_invoices_grid.html"))
    assert total == 2
    assert rows[0]["Document URL"].startswith("https://grants.vermont.gov/DocumentFramework?documentGUID=")
    assert rows[0]["Invoice Number"] == "EDUC-INV-Apr-2025-TestTown-00103"


def test_aot_monitoring_columns_are_aligned(m):
    row = {"Report Number": "EDUC-QTR2-2025-X-00048", "Organization": "Progress Report Complete",
           "Status": "2025"}
    with pytest.raises(ValueError, match="column"):
        m.check_aot_alignment("AOT MonitoringReporting 2025", [row])


def test_aot_aligned_rows_pass(m):
    row = {"Report Number": "EDUC-QTR2-2025-X-00048", "Organization": "Town of Testville",
           "Status": "Progress Report Complete"}
    m.check_aot_alignment("AOT MonitoringReporting 2025", [row])


def test_fain_vendor_columns_dropped(m):
    rows = [{"Application ID": "X", "UEI/DUNS Number": "U", "STARS Vendor Number": "S",
             "Vision Vendor ID": "V", "EA/SUBJOB 1": "NH25405D-014"}]
    out = m.drop_report_columns("FAIN Report", rows)
    assert out == [{"Application ID": "X", "EA/SUBJOB 1": "NH25405D-014"}]
