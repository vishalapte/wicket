"""``case-table.json``: the code points Python's case rules take for each character, which
`wicket.search` reads at import, held equal to what the running Python builds."""

import unicodedata
from importlib import resources

from wicket import casetable, search


def test_the_case_table_is_what_this_python_builds() -> None:
    """A Python whose Unicode version moves a case rule fails here until ``make
    case-table`` rewrites the file; the search reads the file, never a scan."""
    built = casetable.build()
    stale = f"rewrite it with `make case-table` (Unicode {unicodedata.unidata_version})"
    text = resources.files("wicket").joinpath(casetable.TABLE_FILENAME).read_text()
    assert text == casetable.render(built), stale
    assert casetable.read() == built == (search.LOWERED_BY, search.SAME_UPPER), stale
