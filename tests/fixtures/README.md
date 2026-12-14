# Test Fixtures

Binary EPUB fixtures are generated deterministically by the test suite and demo
scripts rather than committed as opaque files.

- `tests/epub_factory.py` builds EPUB 2/3 containers from synthetic XHTML.
- Tests create fixtures under pytest's temporary directory.
- `scripts/make_demo_epubs.py` creates synthetic demo EPUBs under
  `workspace/demo_epubs` or the selected output directory.
- `scripts/run_demo.py` builds a complete synthetic CLI audit workspace.

This keeps fixture provenance readable in source control and avoids hiding parser
behavior in binary blobs.
