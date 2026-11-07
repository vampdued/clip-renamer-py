"""Gates for the vendored SVG icon set and the icon renderer.

The artwork lives on disk (``design_system/icons/lucide/*.svg``) rather than in
Python string literals, so these tests are what guarantee the shipped files are
complete, loadable, and reachable from the registry the UI actually uses.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from design_system import icons  # noqa: E402


def test_icon_directory_resolves():
    """The vendored artwork must be findable from the source tree."""
    root = icons._resolve_icon_dir()
    assert root is not None
    assert os.path.isdir(root)
    assert os.path.basename(root) == "lucide"


def test_every_registry_file_loads():
    """Each registry entry came from a real file, and no file failed to parse."""
    root = icons._resolve_icon_dir()
    assert root is not None
    on_disk = {name[: -len(".svg")] for name in os.listdir(root) if name.endswith(".svg")}
    assert on_disk == set(icons.SVG_REGISTRY)
    assert len(on_disk) > 40

    for name, svg in icons.SVG_REGISTRY.items():
        assert svg.startswith("<svg"), f"{name}.svg does not start with <svg"
        assert svg.rstrip().endswith("</svg>"), f"{name}.svg is not closed"
        assert "currentColor" in svg, f"{name}.svg is not theme-tintable"
        if "stroke-width" in svg:
            assert 'stroke-width="2"' in svg, f"{name}.svg is not on the 2-unit reference weight"


def test_aliases_resolve_to_registered_glyphs():
    """Every alias must point at a glyph that exists, or the fallback is dead."""
    missing = {alias: target for alias, target in icons.ICON_ALIASES.items() if target not in icons.SVG_REGISTRY}
    assert missing == {}
