"""Browser build: every deploy must reach the user's browser, never a cached older converter."""
import json
import re

from scripts import build_site


def test_build_id_is_stable_and_short():
    a = build_site.build_id()
    assert re.fullmatch(r"[0-9a-f]{10}", a)
    assert build_site.build_id() == a


def test_index_points_at_versioned_code():
    bid = build_site.build_id()
    config = {"build": bid, "pythonApp": f"py/pdf_ofx.zip?v={bid}"}
    html = build_site.index_html(config, "")
    assert f'<script src="app.js?v={bid}"></script>' in html
    assert f"({bid})" in html  # build shown next to the version number
    cfg = json.loads(re.search(r"window\.PDFOFX_CONFIG = (\{.*?\});</script>", html).group(1))
    assert cfg["build"] == bid


def test_page_checks_for_newer_deploy():
    js = (build_site.ROOT / "site" / "app.js").read_text(encoding="utf-8")
    assert 'fetch("version.json", {cache: "no-store"})' in js
    assert "location.reload()" in js
