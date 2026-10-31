import pytest

G = "AAAAAAAA-0000-0000-0000-000000000001"


def test_rename_keeps_one_record(m):
    store = {}
    for number in ("EDUC-2026-T-00003", "EDUC-2026-T-00003-GR2007", "EDUC-2026-T-00003-GR2007-1"):
        m.upsert_doc(store, G, "grant", number, "Application In Review", None)
    assert list(store) == [G.lower()]
    rec = store[G.lower()]
    assert rec["number"] == "EDUC-2026-T-00003-GR2007-1"
    assert rec["number_history"] == ["EDUC-2026-T-00003", "EDUC-2026-T-00003-GR2007",
                                     "EDUC-2026-T-00003-GR2007-1"]


def test_refetch_keeps_unrequested_parts(m):
    store = {}
    m.upsert_doc(store, G, "invoice", "INV-1", "Invoice Submitted",
                 {"history": [{"seq": 1}], "pulled_at": "t1"})
    m.upsert_doc(store, G, "invoice", "INV-1", "Program Coordinator In Review",
                 {"fields": {"A": "1"}, "blocks": [], "attachments": 2, "pulled_at": "t2"})
    rec = store[G.lower()]
    assert rec["history"] == [{"seq": 1}] and rec["fields"] == {"A": "1"} and rec["attachments"] == 2
    assert rec["has_full"] and rec["has_history"]


def test_unknown_keys_preserved(m):
    store = {}
    m.upsert_doc(store, G, "invoice", "INV-1", "Invoice Submitted", None)
    store[G.lower()]["following"] = True
    m.upsert_doc(store, G, "invoice", "INV-1", "Program Coordinator In Review", None)
    assert store[G.lower()]["following"] is True


def test_frozen_on_done_with_history(m):
    store = {}
    m.upsert_doc(store, G, "invoice", "INV-1", "Payment Processed", None)
    assert not store[G.lower()]["frozen"]          # done, but history not captured yet
    m.upsert_doc(store, G, "invoice", "INV-1", "Payment Processed", {"history": [{"seq": 1}]})
    assert store[G.lower()]["frozen"]


def test_grants_never_freeze(m):
    store = {}
    m.upsert_doc(store, G, "grant", "G-1", "Agreement Executed", {"history": [{"seq": 1}]})
    assert not store[G.lower()]["frozen"]


def test_store_never_shrinks(m, tmp_path):
    path = tmp_path / "doc_store.json"
    m.save_store(path, {"a": {}, "b": {}})
    with pytest.raises(ValueError, match="shrink"):
        m.save_store(path, {"a": {}})
    assert m.load_store(path) == {"a": {}, "b": {}}


def test_load_missing_store_is_empty(m, tmp_path):
    assert m.load_store(tmp_path / "nope.json") == {}


def test_guid_from_url(m):
    url = "https://grants.vermont.gov/DocumentFramework?documentGUID=00B94696-AD9B-4DD1-AA0F-A52BA6E94985&sym=X"
    assert m.guid_from_url(url) == "00b94696-ad9b-4dd1-aa0f-a52ba6e94985"
