"""Review board 2026-12-04 (two independent external reviews): each fix pinned by a test."""
import json
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

VIEWS = Path(__file__).resolve().parent.parent / "views"


# ── money: never an invented figure (D-26 / D-28) ─────────────────────────────
def test_blocked_invoices_and_no_report_row_is_unknown_not_zero(m):
    g = {"program": "EDUC", "fields": {}}
    inv = [{"number": "EDUC-INV-Jan-2026-V-00001", "status": "Payment Processed", "buckets": {}}]
    money = m.grant_money(g, inv, [], [])
    assert money["claimed"] is None and money["claimed_source"] == ""
    assert money["match_provided"] is None


def test_no_submitted_invoice_claims_nothing_from_invoices(m):
    money = m.grant_money({"program": "EE", "fields": {}}, [], [{"EA": "x", "Total Monthly": 500.0,
                                                                 "Total Monthly Match": 0.0}], [])
    assert money["claimed"] == 0 and money["claimed_source"] == "invoices"
    assert [f["code"] for f in money["flags"]] == ["fr_without_invoices"]


def test_claim_is_federal_share_only_and_known_subtotal_kept(m):
    g = {"program": "EDUC", "fields": {}}
    inv = [{"number": "EDUC-INV-Jan-2026-V-00001", "status": "Payment Processed",
            "buckets": {"FedShare": {"current": 100.0}}},
           {"number": "EDUC-INV-Feb-2026-V-00002", "status": "Payment Processed",
            "buckets": {"Total": {"current": 125.0}}}]          # total only (may include match): unreadable
    money = m.grant_money(g, inv, [{"EA": "x", "Total Monthly": 400.0, "Total Monthly Match": 0.0}], [])
    assert money["claimed_source"] == "financial report" and money["claimed"] == 400.0
    assert money["claimed_known_invoices"] == 100.0 and money["invoices_unreadable"] == 1


def test_blank_bucket_cell_is_no_value(m):
    b = m.invoice_buckets({"lblCPEFedShare": "", "monCPETotalDRE": "$533.53"})
    assert "FedShare" not in b


# ── links (D-27 / D-30) ──────────────────────────────────────────────────────
def test_gr_amendment_file_must_be_named_grant_amendment(m):
    html = ('<a href="/IGXUtility/GetFile?f=b">Budget Amendment.pdf</a>'
            '<a href="/IGXUtility/GetFile?f=g">Grant Agreement.pdf</a>')
    got = m.parse_form_links(html, "EE-2026-Town-00001-GR1-1")
    assert "amendment_pdfs" not in got and got["agreement_pdf"].endswith("f=g")


def test_empty_side_panel_keeps_stored_children(m):
    store = {}
    m.upsert_doc(store, "g", "grant", "EE-2026-T-00001-GR1", "Agreement Executed",
                 {"children": {"invoices": [{"number": "EE-INV-Oct-2026-T-00001"}], "qtrs": []}})
    m.upsert_doc(store, "g", "grant", "EE-2026-T-00001-GR1", "Agreement Executed",
                 {"children": {"invoices": [], "qtrs": []}})
    assert store["g"]["children"]["invoices"][0]["number"] == "EE-INV-Oct-2026-T-00001"


def test_repeated_grant_number_field_gives_one_link(m):
    assert m._last_text(["EE-2026-B-00026-GR2012", "EE-2026-B-00026-GR2012"]) == "EE-2026-B-00026-GR2012"
    assert m._last_text("") == ""


# ── insurance schedule (D-33) ────────────────────────────────────────────────
def test_orgs_due_daily_near_expiry_monthly_all(m):
    now = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
    today = now.astimezone().date()
    soon = (today + timedelta(days=20)).strftime("%m/%d/%Y")
    later = (today + timedelta(days=200)).strftime("%m/%d/%Y")
    yesterday = (now - timedelta(days=1)).isoformat()
    orgs = {
        "near": {"checked_at": yesterday, "insurance": {"policies": [{"type": "Auto", "expires": soon}]}},
        "near_today": {"checked_at": now.isoformat(), "insurance": {"policies": [{"type": "Auto", "expires": soon}]}},
        "far": {"checked_at": yesterday, "insurance": {"policies": [{"type": "Auto", "expires": later}]}},
        "stale": {"checked_at": (now - timedelta(days=31)).isoformat(), "insurance": {"policies": []}},
        "vlct_near": {"checked_at": yesterday, "insurance": {"vlct": True, "policies": [{"type": "A", "expires": soon}]}},
        "denied": {"checked_at": None, "insurance": {}},
    }
    due = m.orgs_due(orgs, {"denied": ["Application Denied"]}, now)
    assert sorted(due) == ["near", "stale"]


# ── robustness ───────────────────────────────────────────────────────────────
def test_empty_attachments_table_counts_zero(m):
    html = '<table><tbody><tr><td colspan="3">No records found</td></tr></tbody></table>'
    assert m.count_attachments(html)["count"] == 0


def test_change_log_blank_lines_are_skipped(m, tmp_path, monkeypatch):
    log = tmp_path / "change_log.jsonl"
    log.write_text('{"to": "2026-12-01T00:00:00+00:00", "id": "a"}\n\n{bad\n', encoding="utf-8")
    monkeypatch.setattr(m, "CHANGE_LOG", log)
    assert [e["id"] for e in m._recent_changes(datetime(2026, 12, 2, tzinfo=timezone.utc))] == ["a"]


def test_two_publishes_never_share_a_file(m, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "API_DIR", tmp_path)
    a = m.publish_dataset({"schema": 2, "generated": "1", "grants": []}, {"x": True})["file"]
    b = m.publish_dataset({"schema": 2, "generated": "2", "grants": []}, {"x": True})["file"]
    assert a != b and json.loads((tmp_path / a).read_text())["generated"] == "1"


def test_run_record_written(m, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "RUNS_DIR", tmp_path)
    m.start_run("update")
    m.count_page("report")
    path = m.finish_run({"state": "ok"})
    rec = json.loads(path.read_text())
    assert rec["mode"] == "update" and rec["pages"] == {"report": 1} and rec["state"] == "ok"
    assert "update" in (tmp_path / "runs.log").read_text()
    m.RUN.clear()


# ── Python / browser rule parity (both reviews: no automated check existed) ──
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_browser_rules_match_pipeline(m, tmp_path):
    ex = [{"status": "Agreement Executed", "at": "11/15/2025 9:00:00 AM"}]
    grants = [{"guid": "a", "number": "EE-2026-Town-00001-GR1", "program": "EE", "status": "Agreement Executed",
               "organization": "Town", "history": ex, "contacts": {}, "number_history": ["EE-2026-Town-00001-GR1"]},
              {"guid": "b", "number": "EDUC-2026-Town-00002-GR2", "program": "EDUC", "status": "Agreement Executed",
               "organization": "Town", "history": ex, "contacts": {}, "number_history": []},
              {"guid": "c", "number": "EDUC-2026-Town-00003-GR3", "program": "EDUC", "status": "Agreement Executed",
               "organization": "Town", "history": ex, "contacts": {}, "number_history": []}]
    invoices = [{"number": "EE-INV-Jan-2026-Town-00010", "guid": "i1", "organization": "Town",
                 "parent_grant": "EE-2026-Town-00001-GR1", "status": "Invoice in Process", "status_date": "02/01/26",
                 "history": []},
                {"number": "EE-INV-Ext-2026-Town-00011", "guid": "i2", "organization": "Town",
                 "parent_grant": "", "status": "Payment Processed", "status_date": "", "history": []}]
    qtrs = [{"number": "EDUC-QTR5-2026-Town-00100", "guid": "q", "organization": "Town", "parent_grant": "",
             "status": "Progress Report Complete", "status_date": "", "history": []}]
    today = date(2026, 12, 2)
    py = {"grants": json.loads(json.dumps(grants)), "invoices": json.loads(json.dumps(invoices)),
          "qtrs": json.loads(json.dumps(qtrs))}
    comp = m.build_compliance(py["grants"], py["invoices"], py["qtrs"], [], today)
    d = {"schema": 2, "grants": grants, "invoices": invoices, "qtrs": qtrs, "orgs": [], "legacy": {},
         "compliance": {"review": []}}
    (tmp_path / "d.json").write_text(json.dumps(d))
    js = f"""
const fs=require('fs'),vm=require('vm');const s={{}};
const ctx={{localStorage:{{getItem:k=>s[k]??null,setItem:(k,v)=>s[k]=v,removeItem:k=>delete s[k]}},console,Date,Math,JSON,
  addEventListener(){{}},dispatchEvent(){{}},CustomEvent:function(){{}}}};ctx.window=ctx;vm.createContext(ctx);
vm.runInContext(fs.readFileSync({json.dumps(str(VIEWS / 'settings.js'))},'utf8'),ctx);
const d=JSON.parse(fs.readFileSync({json.dumps(str(tmp_path / 'd.json'))},'utf8'));const G=ctx.GGM;
G.rules.apply(d,G.settings.merge({{scope:{{includeDenied:1}}}}),new Date(Date.UTC(2026,11,2)));
const out={{}};for(const k of Object.keys(d.compliance))out[k]=d.compliance[k].map(x=>[x.key,x.due,x.days]).sort();
out._due=d.invoices.map(i=>i.due).concat(d.qtrs.map(q=>q.due));console.log(JSON.stringify(out));
"""
    (tmp_path / "p.js").write_text(js)
    res = subprocess.run(["node", str(tmp_path / "p.js")], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    got = json.loads(res.stdout)
    for k, v in comp.items():
        assert got[k] == sorted([[x["key"], x["due"], x["days"]] for x in v]), k
    assert got["_due"] == [i["due"] for i in py["invoices"]] + [q["due"] for q in py["qtrs"]]
