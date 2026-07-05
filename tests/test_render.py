"""Render layer: pure model -> HTML string. No browser, no I/O."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from logopsy.correlate import correlate
from logopsy.models import (
    AutopsyCluster,
    AutopsyReport,
    CorrelationResult,
    LogLevel,
    LogRecord,
    SourceCapabilities,
    TimeWindow,
)
from logopsy.render import (
    _card,
    _esc,
    _findings_html,
    _flatline,
    _page,
    _raw_evidence,
    _rollup_html,
    _sources_strip,
    _status_class,
    render_autopsy,
    render_correlation,
)


# ── Task 1 ────────────────────────────────────────────────────────────────


def test_esc_escapes_html_special_chars():
    assert _esc('<script>"a"&b') == "&lt;script&gt;&quot;a&quot;&amp;b"


def test_page_is_standalone_dark_document():
    html = _page(title="X", masthead="<h1>m</h1>", body="<main>b</main>")
    assert html.lstrip().startswith("<!doctype html>")
    assert "<title>X</title>" in html
    assert "</html>" in html.rstrip()
    # dark is the default palette: body carries no 'light' class
    assert 'class="light"' not in html
    assert "<main>b</main>" in html


# ── Task 2 ────────────────────────────────────────────────────────────────


def _err(ts_sec: int, msg: str, level=LogLevel.ERROR):
    return LogRecord(
        timestamp=datetime(2026, 6, 30, 16, 3, ts_sec, tzinfo=timezone.utc),
        service="svc", level=level, message=msg,
    )


def test_flatline_places_beats_on_baseline_with_level_class():
    win = TimeWindow(
        start=datetime(2026, 6, 30, 16, 3, 0, tzinfo=timezone.utc),
        end=datetime(2026, 6, 30, 16, 3, 10, tzinfo=timezone.utc),
    )
    svg = _flatline([_err(5, "boom")], win)
    assert "<svg" in svg and 'cy="27"' in svg          # beats sit on the flat baseline
    assert 'class="error"' in svg                        # level-colored
    assert 'data-msg="boom"' in svg


def test_flatline_escapes_message_in_data_attr():
    win = TimeWindow(
        start=datetime(2026, 6, 30, 16, 3, 0, tzinfo=timezone.utc),
        end=datetime(2026, 6, 30, 16, 3, 10, tzinfo=timezone.utc),
    )
    svg = _flatline([_err(5, '<x>"q"')], win)
    assert "<x>" not in svg and "&lt;x&gt;" in svg


def test_flatline_empty_returns_baseline_only():
    win = TimeWindow.last(15)
    svg = _flatline([], win)
    assert "<svg" in svg and "beat" not in svg


# ── Task 3 ────────────────────────────────────────────────────────────────


def test_findings_html_renders_each_finding_and_escapes():
    out = _findings_html(["IBM creds missing", "<b>x</b>"])
    assert out.count('class="finding"') == 2
    assert "&lt;b&gt;x&lt;/b&gt;" in out


def test_rollup_html_lists_services_with_counts():
    out = _rollup_html({"api-gateway": 4, "svc-orders": 38})
    assert "api-gateway" in out and "(4)" in out and "(38)" in out


def test_raw_evidence_lists_lines_with_level_class_and_count():
    out = _raw_evidence([_err(5, "boom")])
    assert "<details" in out and "1 line" in out
    assert "lv-error" in out and "boom" in out


def test_raw_evidence_empty_returns_blank():
    assert _raw_evidence([]) == ""


# ── Task 4 ────────────────────────────────────────────────────────────────


def test_status_class_maps_http_and_errors():
    assert _status_class(504, True) == ("warn", "s-critical", "Critical")
    assert _status_class(500, True) == ("failed", "s-failed", "Failed")
    assert _status_class(None, False) == ("warn", "s-critical", "Critical")
    assert _status_class(None, True) == ("failed", "s-failed", "Failed")


def test_sources_strip_marks_configured_and_unconfigured():
    caps = [
        SourceCapabilities(name="datadog", configured=True),
        SourceCapabilities(name="loki", configured=False, detail="no creds"),
    ]
    out = _sources_strip(caps)
    assert 'class="src on"' in out and "datadog" in out
    assert 'class="src off"' in out and "loki" in out and "no creds" in out


def test_card_renders_endpoint_status_findings_and_deeplink():
    html = _card(
        no="Cluster 01", endpoint_verb="POST", endpoint_path="/x",
        status_http="HTTP 500", status=500, has_errors=True,
        meta="id tx ABC · 3 tests affected",
        findings=["bad creds"], services={"svc": 4},
        errors=[], window=TimeWindow.last(15),
        tests_line="tests: a.spec", deep_link="https://dd/x",
    )
    assert "s-failed" in html and "POST" in html and "/x" in html
    assert "bad creds" in html
    assert 'href="https://dd/x"' in html


# ── Task 5 ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_render_correlation_is_standalone_html_with_findings(registry_with_fake):
    reg, _ = registry_with_fake
    result = await correlate(reg, tx_id="TX1", window=TimeWindow.last())
    caps = [s.capabilities() for s in reg.all()]
    html = render_correlation(result, sources=caps)
    assert html.lstrip().startswith("<!doctype html>")
    assert "IBM API Gateway creds missing" in html      # real finding
    assert "TX1" in html                                  # correlation id in meta
    assert 'href="https://fake.example/logs"' in html    # deep-link from fake source
    assert 'class="src on"' in html                       # source-health strip


# ── Task 6 ────────────────────────────────────────────────────────────────


def test_render_autopsy_renders_one_card_per_cluster():
    report = AutopsyReport(
        generatedAt="2026-06-30T16:04:11Z", clusterCount=2,
        clusters=[
            AutopsyCluster(method="POST", url="/orders/submit", status=500, txId="TXA"),
            AutopsyCluster(method="GET", url="/balance", status=504, traceId="TR1"),
        ],
    )
    # correlations aligned to clusters; None means "not enriched / no id"
    corrs = [
        CorrelationResult(correlation_id="TXA", id_kind="tx_id", window=TimeWindow.last(),
                          findings=["bad creds"], merged_services={"svc": 4}),
        None,
    ]
    html = render_autopsy(report, corrs, sources=[])
    assert html.count('<section class="case') == 2
    assert "/orders/submit" in html and "bad creds" in html
    assert "s-failed" in html and "s-critical" in html   # 500 -> failed, 504 -> critical


def test_card_without_findings_shows_placeholder_not_empty_block():
    from logopsy.models import AutopsyCluster, AutopsyReport
    from logopsy.render import render_autopsy

    report = AutopsyReport(
        generatedAt="2026-07-05T10:00:00.000Z", clusterCount=1,
        clusters=[AutopsyCluster(method="GET", url="/offers", status=504, txId="TX2")],
    )
    html = render_autopsy(report, [None], sources=[])
    assert "no findings derived" in html


def test_card_singular_test_affected():
    from logopsy.models import AutopsyCluster, AutopsyReport, AutopsyTest
    from logopsy.render import render_autopsy

    report = AutopsyReport(
        generatedAt="2026-07-05T10:00:00.000Z", clusterCount=1,
        clusters=[AutopsyCluster(method="GET", url="/offers", status=504, txId="TX2",
                                 tests=[AutopsyTest(test="one")])],
    )
    html = render_autopsy(report, [None], sources=[])
    assert "1 test affected" in html
    assert "1 tests affected" not in html
