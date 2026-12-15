"""The docs site and the WASM demos agree on what they share (without building the site)."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_docs import TOKENS, view_token_copies  # noqa: E402
from export_wasm_demo import DEMOS, EXAMPLES, PUBLIC_URL_LINE, with_public_url  # noqa: E402


def test_every_studio_view_has_the_current_brand_tokens():
    copies = view_token_copies()
    assert copies, "no Studio view keeps a src/tokens.css"
    for copy in copies:
        assert copy.read_bytes() == TOKENS.read_bytes(), (
            f"{copy.relative_to(ROOT)} differs from {TOKENS.relative_to(ROOT)}: "
            "run scripts/build_docs.py (it refreshes the copies)"
        )


@pytest.mark.parametrize("name", sorted(DEMOS))
def test_demo_notebooks_and_views_exist(name):
    demo = DEMOS[name]
    notebook = EXAMPLES / demo.notebook
    assert notebook.is_file()
    if demo.studio_view:
        view = EXAMPLES / "studio" / notebook.stem / demo.studio_view
        assert (view / "view.toml").is_file(), f"no Studio view at {view.relative_to(ROOT)}"
        # a Studio export writes the public/ URL into this line
        assert notebook.read_text().count(PUBLIC_URL_LINE) == 1


def test_with_public_url_sets_the_line():
    source = (EXAMPLES / "08_earthquakes.py").read_text()
    out = with_public_url(source, "https://example.org/studio/08_earthquakes/public")
    assert PUBLIC_URL_LINE not in out
    assert "    PUBLIC_URL = 'https://example.org/studio/08_earthquakes/public'\n" in out
    with pytest.raises(SystemExit):
        with_public_url("no such line", "https://example.org/")


def test_palette_order_matches_the_studio_views():
    # a Studio view writes the palette choice back as an index: 0 light, 1 dark
    palettes = tomllib.loads((ROOT / "zensical.toml").read_text())["project"]["theme"]["palette"]
    assert [p["scheme"] for p in palettes] == ["default", "slate"]


def test_gallery_config_and_index_agree():
    # docs/gallery.toml loads and the committed gallery.json is what gallery.py writes
    from gallery import INDEX, index_json, load_examples

    examples = load_examples()
    assert examples, "docs/gallery.toml lists no examples"
    text, _skipped = index_json(examples)
    assert INDEX.read_text() == text, "gallery.json is stale: run scripts/gallery.py --index-only"


def test_gallery_links_resolve_to_docs_pages():
    from gallery import Example, resolve_link

    def link(value):
        return resolve_link(Example("x", "08_earthquakes.py", "t", "b", link=value))[0]

    assert link("examples/vessels/dashboard.md") == "examples/vessels/dashboard/"
    assert link("examples/index.md") == "examples/"
    assert link("https://example.org/x") == "https://example.org/x"
    assert link(None).endswith("/blob/main/examples/08_earthquakes.py")
