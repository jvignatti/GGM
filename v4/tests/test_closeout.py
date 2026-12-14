"""FY closeout: funding lines, STARS saves, letters. Synthetic values only."""
import csv
import http.client
import io
import json
import threading
import zipfile
from datetime import date

import pytest

from ggm import closeout, server

FY = "2026"


def fr(doc, ea, fed, match):
    return {"Document Name": doc, "EA": ea, "Grant Number": doc.split("-")[-1], "Organization": "Org A & B",
            "Project Title": "Test <Project>", "Total Monthly": fed, "Total Monthly Match": match}


DATASET = {"schema": 2, "financial": [
    fr("EDUC-2026-ORGA-00001-GR0001", "NH26402-001", 1000.0, 250.0),
    fr("EDUC-2026-ORGA-00001-GR0001", "NH26402-001", 10.0, 0.0),        # same line twice: summed
    fr("EDUC-2026-ORGA-00001-GR0001 ", "NH26405D-002", "500.00", 0),    # trailing space, string amount
    fr("TRCC-2026-ORGB-00002-MU0002", "NH26405C-007", 300.5, 0.0),
    fr("EE-2026-ORGC-00003-GR0003", "NH26402-003", 99.0, 0.0),          # other program
    fr("EDUC-2025-ORGA-00004-GR0004", "NH25402-004", 77.0, 0.0),        # other year
]}
K1, K2, K3 = "EDUC-2026-ORGA-00001-GR0001|NH26402-001", "EDUC-2026-ORGA-00001-GR0001|NH26405D-002", "TRCC-2026-ORGB-00002-MU0002|NH26405C-007"


def publish(dirs):
    api = dirs / "api"
    api.mkdir(exist_ok=True)
    (api / "ggm_data_2026-12-09.json").write_text(json.dumps(DATASET), encoding="utf-8")
    (api / "manifest.json").write_text(json.dumps({"current": "ggm_data_2026-12-09.json"}), encoding="utf-8")


def test_funding_lines_filter_and_sum():
    lines = {x["key"]: x for x in closeout.funding_lines(DATASET, FY, ["EDUC", "TRCC"])}
    assert set(lines) == {K1, K2, K3}
    assert lines[K1]["gears_fed"] == 1010.0 and lines[K1]["gears_match"] == 250.0
    assert lines[K2]["gears_fed"] == 500.0 and lines[K3]["program"] == "TRCC"


def test_compare_status_to_the_cent():
    line = {"gears_fed": 1000.0, "gears_match": 0.0}
    assert closeout.compare(line, None)["status"] == "missing STARS"
    assert closeout.compare(line, {"fed": 1000.0, "match": None})["status"] == "missing STARS"
    assert closeout.compare(line, {"fed": 1000.0, "match": 0.0})["status"] == "ok"
    c = closeout.compare(line, {"fed": 999.99, "match": 0.0})
    assert c["status"] == "differs" and c["diff_fed"] == 0.01


def test_save_merges_logs_and_refuses_a_stale_base(dirs):
    s1 = closeout.save(FY, {"base": None, "stars": {K1: {"fed": 1010, "match": 250}}, "signer": {"name": "N", "title": "T"}}, "u1")
    assert s1["stars"][K1]["fed"] == 1010.0 and s1["stars"][K1]["by"] == "u1" and s1["signer"] == {"name": "N", "title": "T"}
    with pytest.raises(closeout.Conflict):
        closeout.save(FY, {"base": None, "stars": {K2: {"fed": 1, "match": 0}}}, "u2")
    s2 = closeout.save(FY, {"base": s1["updated_at"], "stars": {K1: {"fed": None, "match": None}, K2: {"fed": 500, "match": 0}}}, "u2")
    assert K1 not in s2["stars"] and s2["stars"][K2]["by"] == "u2"
    with pytest.raises(ValueError):
        closeout.save(FY, {"base": s2["updated_at"], "stars": {K3: {"fed": "300", "match": 0}}}, "u2")
    with pytest.raises(ValueError):
        closeout.save(FY, {"base": s2["updated_at"], "stars": {"no-bar": {"fed": 1, "match": 0}}}, "u2")
    log = [json.loads(x) for x in (dirs / "closeout" / f"FY{FY}.log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e["by"] for e in log] == ["u1", "u2"] and any(c["field"] == "signer" for c in log[0]["changes"])
    assert closeout.load(FY)["stars"] == s2["stars"]


def letter_text(z, name):
    xml = zipfile.ZipFile(io.BytesIO(z.read(name))).read("word/document.xml").decode("utf-8")
    return "".join(closeout.html.unescape(t) for _, t, _ in closeout.TEXT_NODE.findall(xml))


def test_one_letter_per_grant_only_when_every_source_has_stars(dirs):
    closeout.save(FY, {"base": None, "signer": {"name": "N", "title": "T"},
                       "stars": {K1: {"fed": 1010, "match": 250}, K3: {"fed": 300, "match": 0}}}, "u1")
    data, counts = closeout.letters(FY, ["EDUC", "TRCC"], date(2026, 12, 9), "u1", dataset=DATASET)
    # GR0001 has two sources and one lacks STARS amounts: no letter; MU0002 differs by 0.50: letter, flagged
    assert counts == {"grants": 2, "lines": 3, "letters": 1, "ok": 0, "differs": 1, "missing STARS": 1}
    z = zipfile.ZipFile(io.BytesIO(data))
    assert [n for n in z.namelist() if n.endswith(".docx")] == ["FY26 Closeout Letter TRCC-2026-ORGB-00002-MU0002.docx"]
    text = letter_text(z, "FY26 Closeout Letter TRCC-2026-ORGB-00002-MU0002.docx")
    for part in ("December 9, 2026", "Org A & B", "Test <Project>", "$300.00", "NH26405C-007", "Oct 1, 2025, to Sept 30, 2026"):
        assert part in text
    assert not closeout.LEFTOVER.search(text)
    rows = list(csv.DictReader(io.StringIO(z.read("FY26 closeout summary.csv").decode("utf-8-sig"))))
    by = {r["EA"]: r for r in rows}
    assert by["NH26405C-007"]["Status"] == "differs" and by["NH26405C-007"]["Difference Fed"] == "0.50"
    assert by["NH26405D-002"]["Status"] == "missing STARS" and by["NH26405D-002"]["Letter"] == ""
    assert by["Grant total (2 sources)"]["STARS Fed Total"] == "" and by["Grant total (2 sources)"]["Status"] == "missing STARS"
    assert json.loads((dirs / "closeout" / f"FY{FY}.log.jsonl").read_text(encoding="utf-8").splitlines()[-1])["action"] == "letters"


def test_multi_source_grant_letter_states_the_totals_and_every_ea(dirs):
    s = closeout.save(FY, {"base": None, "signer": {"name": "N", "title": "T"},
                           "stars": {K1: {"fed": 1010, "match": 250}, K2: {"fed": 499.5, "match": 0}}}, "u1")
    data, counts = closeout.letters(FY, ["EDUC"], date(2026, 12, 9), "u1", dataset=DATASET)
    assert counts["letters"] == 1 and counts["differs"] == 1 and s["stars"][K2]["fed"] == 499.5
    z = zipfile.ZipFile(io.BytesIO(data))
    text = letter_text(z, "FY26 Closeout Letter EDUC-2026-ORGA-00001-GR0001.docx")
    assert "$1,509.50" in text and "$ 250.00" in text and "NH26402-001, NH26405D-002" in text
    total = [r for r in csv.DictReader(io.StringIO(z.read("FY26 closeout summary.csv").decode("utf-8-sig"))) if r["EA"].startswith("Grant total")][0]
    assert total["GEARS Total Reimbursed"] == "1510.00" and total["STARS Fed Total"] == "1509.50" and total["Difference Fed"] == "0.50"


def test_amended_grant_is_one_grant_under_its_latest_name():
    lines = closeout.funding_lines({"financial": [fr("EDUC-2026-ORGD-00005-GR0005", "NH26402-005", 1, 0),
                                                  fr("EDUC-2026-ORGD-00005-GR0005-1", "NH26405D-005", 2, 0)]}, FY)
    groups = closeout.by_grant(lines)
    assert list(groups) == ["EDUC-2026-ORGD-00005-GR0005"] and len(groups["EDUC-2026-ORGD-00005-GR0005"]) == 2


def test_letters_need_a_signer_and_a_program(dirs):
    with pytest.raises(ValueError, match="signer"):
        closeout.letters(FY, ["EDUC"], date(2026, 12, 9), "u1", dataset=DATASET)
    closeout.save(FY, {"base": None, "signer": {"name": "N", "title": "T"}}, "u1")
    with pytest.raises(ValueError, match="program"):
        closeout.letters(FY, ["XX"], date(2026, 12, 9), "u1", dataset=DATASET)


def docx(body: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<w:document><w:body><w:p>{body}</w:p></w:body></w:document>')
    return buf.getvalue()


def test_fill_matches_tokens_split_across_runs_and_refuses_unknown_ones():
    split = '<w:r><w:t>EA: </w:t></w:r><w:r><w:t>{</w:t></w:r><w:r><w:t>EA</w:t></w:r><w:r><w:t>} (Oct 1, ####, to ####)</w:t></w:r>'
    out = zipfile.ZipFile(io.BytesIO(closeout.fill(docx(split), {"{EA}": "NH26402-001"}, [2025, 2026]))).read("word/document.xml").decode()
    texts = "".join(t for _, t, _ in closeout.TEXT_NODE.findall(out))
    assert texts == "EA: NH26402-001 (Oct 1, 2025, to 2026)"
    with pytest.raises(ValueError, match="Unknown"):
        closeout.fill(docx("<w:r><w:t>{Unknown}</w:t></w:r>"), {"{EA}": "x"}, [2025, 2026])


def test_shipped_template_fills_completely():
    values = {tok: "v" for tok in ("{today’s date}", "{today's date}", "{Document Name}", "{EA}", "{Grant Number}", "{Project Title}",
                                   "{Organization}", "{STARS Fed Total}", "{STARS Match}", "{XX}", "{##}",
                                   "{Name enter at GGM}", "{Title enter at GGM}")}
    closeout.fill(closeout.TEMPLATE.read_bytes(), values, [2025, 2026])   # raises on any unfilled placeholder


@pytest.fixture
def srv(dirs, monkeypatch):
    for name in ("RUNS", "LOCK", "STAGED"):
        monkeypatch.setattr(server, name, dirs / name)
    publish(dirs)
    httpd = server.Server(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def req(port, method, path, body=None, guard=True):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", **({"X-GGM-Request": "1"} if guard else {})}
    conn.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=headers)
    r = conn.getresponse()
    out = (r.status, r.getheader("Content-Type"), r.read())
    conn.close()
    return out


def test_closeout_endpoints(srv):
    status, _, raw = req(srv, "GET", f"/closeout/{FY}")
    assert status == 200 and json.loads(raw)["stars"] == {}
    assert req(srv, "POST", f"/closeout/{FY}", {"base": None}, guard=False)[0] == 403
    status, _, raw = req(srv, "POST", f"/closeout/{FY}", {"base": None, "signer": {"name": "N", "title": "T"},
                                                          "stars": {K1: {"fed": 1010, "match": 250}, K2: {"fed": 500, "match": 0}}})
    assert status == 200 and json.loads(raw)["stars"][K1]["by"] == "127.0.0.1"
    assert req(srv, "POST", f"/closeout/{FY}", {"base": None, "stars": {}})[0] == 409
    status, ctype, raw = req(srv, "POST", f"/closeout/{FY}/letters", {"programs": ["EDUC"], "date": "2026-12-09"})
    assert status == 200 and ctype == "application/zip" and len([n for n in zipfile.ZipFile(io.BytesIO(raw)).namelist() if n.endswith(".docx")]) == 1
    assert req(srv, "POST", f"/closeout/{FY}/letters", {"programs": [], "date": "2026-12-09"})[0] == 400
    assert req(srv, "GET", f"/closeout/{FY}/letters")[0] == 405
    assert req(srv, "GET", "/closeout/20x6")[0] == 404


def xlsx(rows):
    """A minimal workbook: row 1 header as shared strings, numbers as plain cells, one formula cell."""
    strings, sheet = [], []
    def s(text):
        strings.append(text); return len(strings) - 1
    for i, row in enumerate(rows, start=1):
        cells = []
        for j, v in enumerate(row):
            ref = f"{'ABCDEFG'[j]}{i}"
            if v is None:
                continue
            if isinstance(v, str) and v.startswith("="):
                cells.append(f'<c r="{ref}"><f>{v[1:]}</f><v>12.5</v></c>')     # formula: the saved value is read
            elif isinstance(v, str):
                cells.append(f'<c r="{ref}" t="s"><v>{s(v)}</v></c>')
            else:
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
        sheet.append(f'<row r="{i}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                                      '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                                 '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{closeout.html.escape(t)}</t></si>" for t in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(sheet)}</sheetData></worksheet>')
    return buf.getvalue()


HEAD = ["Document Name", "EA", "Total Reimbursed", "STARS Fed Total ", "STARS Match"]   # trailing space, as in the workbook


def test_stars_file_xlsx_and_csv():
    rows = [["Report title"], HEAD,
            ["EDUC-2026-ORGA-00001-GR0001", "NH26402-001", 1010, 1010, 250],
            ["EDUC-2026-ORGA-00001-GR0001", "NH26405D-002", 500, "=C4", None],      # formula fed; blank match
            ["TRCC-2026-ORGB-00002-MU0002", "NH26405C-007", 300, None, None],       # no STARS amounts
            ["EDUC-2025-OLD-00009-GR0009", "NH25402-009", 1, 1, 1],                 # other year
            ["EE-2026-ORGC-00003-GR0003", "NH26402-003", 1, "n/a", 0],               # not an amount
            ["EDUC-2026-ORGE-00006-GR0006", "NH26402-006", 1, 5, 0],
            ["EDUC-2026-ORGE-00006-GR0006", "NH26402-006", 1, 6, 0]]                # repeated line
    r = closeout.read_stars_file("stars.xlsx", xlsx(rows), FY)
    assert r["values"] == {K1: {"fed": 1010.0, "match": 250.0}, K2: {"fed": 12.5}}
    assert r["rows"] == 4 and len(r["skipped"]) == 3
    assert any("not FY2026" in x["reason"] for x in r["skipped"]) and any("not an amount" in x["reason"] for x in r["skipped"])
    assert sum("neither row loaded" in x["reason"] for x in r["skipped"]) == 1
    text = "Document Name,EA,STARS Fed Total,STARS Match\n" + "EDUC-2026-ORGA-00001-GR0001,NH26402-001,\"$1,010.00\",0\n"
    assert closeout.read_stars_file("s.csv", text.encode("utf-8-sig"), FY)["values"] == {K1: {"fed": 1010.0, "match": 0.0}}


def test_stars_file_refuses_what_it_cannot_read():
    with pytest.raises(ValueError, match="columns"):
        closeout.read_stars_file("s.csv", b"Grant,Amount\nX,1\n", FY)
    with pytest.raises(ValueError, match="could not be read"):
        closeout.read_stars_file("s.xlsx", b"not a zip", FY)
    with pytest.raises(ValueError, match="4 MB"):
        closeout.read_stars_file("s.csv", b"x" * (closeout.MAX_FILE + 1), FY)


def test_stars_file_endpoint_and_the_save_names_its_source(srv, dirs):
    import base64
    body = {"name": "stars.csv", "data": base64.b64encode(b"Document Name,EA,STARS Fed Total,STARS Match\n"
                                                          b"EDUC-2026-ORGA-00001-GR0001,NH26402-001,1010,250\n").decode()}
    status, _, raw = req(srv, "POST", f"/closeout/{FY}/stars-file", body)
    assert status == 200 and json.loads(raw)["values"] == {K1: {"fed": 1010.0, "match": 250.0}}
    assert req(srv, "POST", f"/closeout/{FY}/stars-file", {"name": "x.csv", "data": "%%%"})[0] == 400
    assert not (dirs / "closeout" / f"FY{FY}.json").exists()          # reading a file stores nothing
    req(srv, "POST", f"/closeout/{FY}", {"base": None, "stars": {K1: {"fed": 1010, "match": 250}}, "source": "file stars.csv"})
    log = json.loads((dirs / "closeout" / f"FY{FY}.log.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert log["source"] == "file stars.csv"
