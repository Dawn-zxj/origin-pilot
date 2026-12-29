from origin_com_automation.capabilities import capability_report


def test_capabilities_distinguish_verified_unverified_and_unsupported_features():
    report = capability_report("10.1.0.178")

    assert report["graph.scatter"]["status"] == "verified"
    assert report["graph.ternary"]["status"] == "supported_unverified"
    assert report["session.force_quit"]["status"] == "unsupported"
    assert report["graph.scatter"]["detected_origin"] == "10.1.0.178"


def test_capabilities_filter_by_domain_without_losing_status_metadata():
    report = capability_report("10.1.0.178", domain="matrix")

    assert report
    assert all(name.startswith("matrix.") for name in report)
    assert all("status" in item and "notes" in item for item in report.values())


def test_capabilities_expose_verified_editable_native_defaults():
    report = capability_report("10.1.0.178")

    assert report["data.linked_local_import"]["status"] == "verified"
    assert report["worksheet.origin_formula"]["status"] == "verified"
    assert report["analysis.native_default_fitlr"]["status"] == "verified"
    assert report["analysis.python_explicit"]["status"] == "verified"
    assert "non-recalculating" in report["analysis.python_explicit"]["notes"]


def test_legacy_and_current_version_gates_agree():
    for version in ["9.8.0.200", "OriginPro 2021 (9.8.0.200)", None]:
        report = capability_report(version)
        for key in ("image.import", "image.export_convert", "graph.export_svg"):
            assert report[key]["status"] == "unsupported"
            assert report[key]["version_gate_applied"]
    for version in ("9.85", "9.9", "9.9.0.225", "10.0", "10.2"):
        report = capability_report(version)
        assert report["image.import"]["status"] == "supported_unverified"
        assert report["graph.export_svg"]["status"] == "supported_unverified"
    for version in (None, "9.8", "10.3"):
        scatter = capability_report(version)["graph.scatter"]
        assert scatter["status"] == "supported_unverified"
        assert scatter["verified_on"] == "10.1.0.178"
        assert scatter["instance_tested"] is False
    assert capability_report("10.1.0.178")["graph.apply_template"]["status"] == "unsupported"
