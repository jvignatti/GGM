def test_module_imports_and_fixture_loads(m, fixture):
    assert hasattr(m, "parse_kendo_grid")
    assert "docAuxNavTopperLink" in fixture("status_history.html")
