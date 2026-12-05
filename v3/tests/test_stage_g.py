import builtins
import json
from pathlib import Path

import pytest

CONTRACT_KEYS = {"schema", "generated", "cycle", "grants", "invoices", "qtrs", "orgs", "financial",
                 "supervisors", "scores", "fain", "legacy", "changes", "compliance"}
INV_GUID = "aaaaaaaa-0000-0000-0000-000000000009"
GRANT_GUID = "gggggggg-0000-0000-0000-000000000001"


def inputs(m, fixture):
    inv_blocks = m.drop_sensitive(m.parse_mod_summary(fixture("modsum_invoice_ee.html"))["blocks"])
    qtr_blocks = m.parse_mod_summary(fixture("modsum_qtr_educ.html"))["blocks"]
    store = {}
    m.upsert_doc(store, INV_GUID, "invoice", "EE-INV-Jul-2026-TestTown-00099", "Payment Processed",
                 {"fields": m.fields_to_dict(inv_blocks), "blocks": inv_blocks, "attachments": 3,
                  "history": m.parse_status_history(fixture("status_history.html"))["steps"], "pulled_at": "t"})
    m.upsert_doc(store, "qqqqqqqq-0000-0000-0000-000000000001", "qtr", "EDUC-QTR3-2026-TestTown-00071",
                 "Progress Report Complete", {"fields": m.fields_to_dict(qtr_blocks), "blocks": qtr_blocks,
                                              "attachments": 0, "pulled_at": "t"})
    m.upsert_doc(store, GRANT_GUID, "grant", "EE-2026-TestTown-00002-GR9002", "Agreement Executed",
                 {"fields": {"lblApvTotal": "$25,000.00"}, "blocks": [], "attachments": 4, "pulled_at": "t"})
    return {
        "status_rows": [
            {"Grantee": "Town of Testville", "Application ID": "EE-INV-Jul-2026-TestTown-00099",
             "Status": "Payment Processed", "Status Date": "10/01/26"},
            {"Grantee": "Town of Testville", "Application ID": "EE-INV-Aug-2026-TestTown-00100",
             "Status": "Invoice in Process", "Status Date": "10/02/26"},
            {"Grantee": "Town of Testville", "Application ID": "EDUC-QTR3-2026-TestTown-00071",
             "Status": "Progress Report Complete", "Status Date": "09/09/26"},
            {"Grantee": "Town of Testville", "Application ID": "EE-2026-TestTown-00002-GR9002",
             "Status": "Agreement Executed", "Status Date": "01/05/26", "Project Director": "Pat Example",
             "PD Email": "pat@example.org"},
        ],
        "register": [{"Grant Number": "EE-2026-TestTown-00002-GR9002", "Organization": "Town of Testville",
                      "Grant Name": "Enforcement Equipment 2026", "Status": "Agreement Executed",
                      "Sub Code": "2026", "Status Date": "1/5/2026", "Landing Page": "https://x",
                      "Document GUID": GRANT_GUID.upper(), "Org GUID": "OOOO", "Project Title": "Patrols"}],
        "store": store,
        "orgs": {"oooo": {"org": {"name": "Town of Testville", "city": "Montpelier", "zip": "05602"},
                          "insurance": {"year": "2027", "policies": []}, "checked_at": "t"},
                 "pppp": {"org": {"name": "Vermont Department of Health", "city": "Burlington"},
                          "insurance": {"year": "", "policies": []}, "checked_at": "t"}},
        "reports": {}, "legacy": {"grants": [{"Grant Number": "OLD-1"}]}, "changes": [], "cycle": {"state": "ok"},
    }


def test_contract_keys(m, fixture):
    ds = m.build_dataset(**inputs(m, fixture))
    assert set(ds) == CONTRACT_KEYS and ds["schema"] == 2


def test_invoice_buckets_ee(m, fixture):
    ds = m.build_dataset(**inputs(m, fixture))
    inv = next(i for i in ds["invoices"] if i["number"] == "EE-INV-Jul-2026-TestTown-00099")
    assert inv["buckets"]["SalariesDUI"] == {"bgt": 10800.0, "adj": -200.0, "prior": 1774.94,
                                             "current": 497.62, "balance": 8327.44}
    assert inv["comments"] == "July looks fine 8/1/26 TP."
    assert inv["submitted_by"] == "Test Grantee"
    assert inv["attachments"] == 3 and inv["guid"] == INV_GUID
    assert inv["parent_grant"] == "EE-2026-TestTown-00002-GR9002"


def test_unpulled_invoice_still_listed(m, fixture):
    ds = m.build_dataset(**inputs(m, fixture))
    inv = next(i for i in ds["invoices"] if i["number"] == "EE-INV-Aug-2026-TestTown-00100")
    assert inv["status"] == "Invoice in Process" and inv["buckets"] == {} and inv["guid"] == ""


def test_qtr_measures(m, fixture):
    q = m.build_dataset(**inputs(m, fixture))["qtrs"][0]
    assert q["measures"][0] == {"goal": "500", "previous": "384", "this_quarter": "326",
                                "current_total": "710", "type": "Outcome"}


def test_grant_record(m, fixture):
    g = m.build_dataset(**inputs(m, fixture))["grants"][0]
    assert g["guid"] == GRANT_GUID and g["program"] == "EE" and g["agreement_type"] == "GR"
    assert g["contacts"]["Project Director"] == "Pat Example"
    assert g["fields"]["lblApvTotal"] == "$25,000.00" and g["org_guid"] == "oooo"


def test_orgs_county_and_statewide(m, fixture):
    orgs = {o["guid"]: o for o in m.build_dataset(**inputs(m, fixture))["orgs"]}
    assert orgs["oooo"]["county"] == "Washington"
    assert orgs["pppp"]["county"] == "Statewide"


def test_stage_g_reads_nothing_outside_v3(m, fixture, tmp_path, monkeypatch):
    for name, rel in [("V3_ROOT", ""), ("OUTPUT_DIR", "data"), ("API_DIR", "api"),
                      ("DOC_STORE", "data/doc_store.json"), ("ORG_STORE", "data/org_store.json"),
                      ("CHANGE_LOG", "data/change_log.jsonl"), ("CYCLE_STATUS", "data/cycle_status.json"),
                      ("LEGACY_JSON", "data/legacy/old_gears_data.json")]:
        monkeypatch.setattr(m, name, tmp_path / rel if rel else tmp_path)
    (tmp_path / "data").mkdir()
    # the core inputs Stage G requires (review F-04): one row each
    (tmp_path / "data" / "Application Status Report SHSO.csv").write_text(
        "Grantee,Application ID,Status,Status Date\nTown,EE-2026-Town-00001-GR1,Agreement Executed,01/01/26\n",
        encoding="utf-8")
    (tmp_path / "data" / "SHSO Financial Report.csv").write_text(
        "Document Name,Grant Number,EA,Total Monthly\nEE-2026-Town-00001-GR1,GR1,NH1,0\n", encoding="utf-8")
    (tmp_path / "data" / "grant_register.csv").write_text(
        "Grant Number,Organization,Grant Name,Status,Sub Code,Status Date,Landing Page,Document GUID,Org GUID\n"
        "EE-2026-Town-00001-GR1,Town,EE 2026,Agreement Executed,2026,01/01/26,u,g1,o1\n", encoding="utf-8")
    real_open = builtins.open
    allowed = [str(tmp_path), str(Path(m.__file__).resolve().parent)]

    def guarded(file, *a, **k):
        if isinstance(file, (str, Path)) and not any(str(Path(file).resolve()).startswith(p) for p in allowed):
            raise AssertionError(f"Stage G opened {file}")
        return real_open(file, *a, **k)
    monkeypatch.setattr(builtins, "open", guarded)
    report = m.run_stage_g({})
    manifest = json.loads((tmp_path / "api" / "manifest.json").read_text())
    assert manifest["schema"] == 2 and report["published"] is True


def test_publish_gated_on_failed_stage(m, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "API_DIR", tmp_path)
    m.publish_dataset({"schema": 2, "generated": "t1", "grants": []}, {"a": True})
    m.publish_dataset({"schema": 2, "generated": "t2", "grants": []}, {"a": False})
    assert json.loads((tmp_path / "manifest.json").read_text())["generated"] == "t1"


# 2026-11-11 audit: the DRE Financial Reimbursement form names its cells
# lblBgt<Cat>DRE / monAdjBgt<Cat>DRE / lblPE<Cat>DRE / monCPE<Cat>DRE / lblBal<Cat>DRE
# (plus lbl*FedShare). The bare EDUC/EE pattern missed all of them, so 133 readable
# DRE invoices published with buckets == {} and every view showed "—" for DRE.
def test_invoice_buckets_dre(m):
    fields = {"lblBgtSalariesDRE": "$57,130.00", "monAdjBgtSalariesDRE": "$0.00", "lblPESalariesDRE": "$5,786.89",
              "monCPESalariesDRE": "$463.94", "lblBalSalariesDRE": "$50,879.17",
              "lblBgtTotalDRE": "$72,599.50", "monCPETotalDRE": "$533.53",
              "lblBgtFedShare": "$72,599.50", "lblCPEFedShare": "$533.53", "lblBalFedShare": "$66,279.08",
              "lblGrantPayment": "$533.53", "lblPeriodBegin": "01/01/2025", "txtBSP": "3"}
    b = m.invoice_buckets(fields)
    assert b["SalariesDRE"] == {"bgt": 57130.0, "adj": 0.0, "prior": 5786.89, "current": 463.94, "balance": 50879.17}
    assert b["TotalDRE"] == {"bgt": 72599.5, "current": 533.53}
    assert b["FedShare"] == {"bgt": 72599.5, "current": 533.53, "balance": 66279.08}
    assert "GrantPayment" not in b and "PeriodBegin" not in b


# Review P1 (2026-11-30): a failed run wrote the same dated file the manifest still
# named, so the morning's good data was replaced by the afternoon's failed build.
def test_failed_publish_keeps_current_file(m, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "API_DIR", tmp_path)
    m.publish_dataset({"schema": 2, "generated": "good", "grants": []}, {"a": True})
    m.publish_dataset({"schema": 2, "generated": "bad", "grants": []}, {"a": False})
    current = json.loads((tmp_path / "manifest.json").read_text())["current"]
    assert json.loads((tmp_path / current).read_text())["generated"] == "good"


def test_rotation_never_deletes_current(m, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "API_DIR", tmp_path)
    m.publish_dataset({"schema": 2, "generated": "good", "grants": []}, {"a": True})
    for i in range(m.KEEP_DATED_FILES + 2):
        m.publish_dataset({"schema": 2, "generated": f"bad{i}", "grants": []}, {"a": False})
    current = json.loads((tmp_path / "manifest.json").read_text())["current"]
    assert (tmp_path / current).exists()


# Review F-04 / P10: a build whose core inputs are missing writes its file but never becomes current.
def test_stage_g_missing_inputs_not_published(m, tmp_path, monkeypatch):
    for name, rel in [("V3_ROOT", ""), ("OUTPUT_DIR", "data"), ("API_DIR", "api"),
                      ("DOC_STORE", "data/doc_store.json"), ("ORG_STORE", "data/org_store.json"),
                      ("CHANGE_LOG", "data/change_log.jsonl"), ("CYCLE_STATUS", "data/cycle_status.json"),
                      ("LEGACY_JSON", "data/legacy/old_gears_data.json")]:
        monkeypatch.setattr(m, name, tmp_path / rel if rel else tmp_path)
    (tmp_path / "data").mkdir()
    report = m.run_stage_g({})
    assert report["published"] is False and not (tmp_path / "api" / "manifest.json").exists()
