"""A page's `review_sections`: the date a recorded walk or claim check gives one of its `## ` sections.

The fpgas.online docs copy some sections of these pages (tools/sync_repos.py there) and show each with its review
date; a section's own date wins over the page's. docs/diagrams/review.py `sections()` reads the key; these tests hold
its form, and every page in the repository to it, so a key the docs would refuse stops here first.
"""

import datetime
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "docs"))
from diagrams import review  # noqa: E402

RECORD = "https://github.com/fpgas-online/fpgas.online-test-designs/issues/455"
BODY = "# Page\n\n## Installing\n\nsteps\n\n```text\n## not a heading\n```\n\n## Other\n"


def page(front):
    return f"---\n{front}---\n\n{BODY}"


def test_a_page_with_no_front_matter_has_no_section_dates():
    assert review.sections(BODY, "p.md") == {}


def test_a_section_date_reads_as_its_date_and_record():
    text = page(f"review_sections:\n  Installing:\n    date: 2026-12-25\n    record: {RECORD}\n")
    assert review.sections(text, "p.md") == {"Installing": {"date": datetime.date(2026, 12, 25), "record": RECORD}}


@pytest.mark.parametrize(
    ("front", "words"),
    [
        ("review_sections:\n  Missing:\n    date: 2026-12-25\n    record: R\n", "no `## Missing` heading"),
        ("review_sections:\n  not a heading:\n    date: 2026-12-25\n    record: R\n", "no `## not a heading`"),
        ("review_sections:\n  Installing:\n    date: 25 Dec 2026\n    record: R\n", "not a date"),
        ("review_sections:\n  Installing:\n    date: 2026-12-25T10:00:00\n    record: R\n", "not a date"),
        ("review_sections:\n  Installing:\n    date: 2999-01-01\n    record: R\n", "in the future"),
        ("review_sections:\n  Installing:\n    date: 2026-12-25\n", "date and a record"),
        ("review_sections:\n  Installing:\n    date: 2026-12-25\n    record: R\n    covers: x\n", "date and a record"),
        ("review_sections:\n  Installing: 2026-12-25\n", "date and a record"),
        ("review_sections:\n  Installing:\n    date: 2026-12-25\n    record: /etc/passwd\n", "record"),
        ("review_sections:\n  Installing:\n    date: 2026-12-25\n    record: https://example.com/x\n", "record"),
        ("review_sections: [Installing]\n", "a mapping"),
        ("review: 2026-12-25\n", "only review_sections"),
        ("review_sections:\n  Installing:\n    date: 2026-12-25\n  Installing:\n    date: 2026-12-24\n", "twice"),
        ("review_sections: {\n", "YAML"),
    ],
)
def test_a_key_the_docs_would_refuse_stops_here(front, words):
    front = front.replace("record: R\n", f"record: {RECORD}\n")
    with pytest.raises(ValueError, match=r"p\.md") as e:
        review.sections(page(front), "p.md")
    assert words in str(e.value)


def test_front_matter_must_be_closed():
    with pytest.raises(ValueError, match="no closing ---"):
        review.sections("---\nreview_sections: {}\n# Page\n", "p.md")


@pytest.mark.parametrize("path", sorted(p.relative_to(REPO) for p in (REPO / "docs").rglob("*.md")), ids=str)
def test_every_page_in_the_repository_reads(path):
    review.sections((REPO / path).read_text(), str(path))


def dated(heading="Installing"):
    return f"---\nreview_sections:\n  {heading}:\n    date: 2026-12-25\n    record: {RECORD}\n---\n\n"


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ("````\n## Installing\n```\nstill code\n````\n", "no `## Installing`"),  # ```` is not closed by ```
        ("```\n## Installing\n```py\nstill code\n```\n", "no `## Installing`"),  # a closing fence has nothing after it
        ("1. step\n\n    ```\n    ## Installing\n    ```\n", "no `## Installing`"),  # an indented fence is a fence
        ("## Installing\n\n## Installing\n", "there 2 times"),
    ],
)
def test_headings_are_found_as_the_docs_find_them(body, words):
    with pytest.raises(ValueError, match=r"p\.md") as e:
        review.sections(dated() + body, "p.md")
    assert words in str(e.value)


def test_a_heading_after_a_backtick_line_that_is_no_fence_counts():
    review.sections(dated() + "```a`b\n## Installing\n", "p.md")


def test_two_spaces_after_the_hashes_is_not_the_heading():
    with pytest.raises(ValueError, match="no `## Installing`"):
        review.sections(dated() + "##  Installing\n", "p.md")


@pytest.mark.parametrize(
    ("front", "words"),
    [
        ("42\n", "not a mapping"),
        ("2026-12-25\n", "not a mapping"),
        ("text\n", "not a mapping"),
        ("review_sections:\n  2026:\n    date: 2026-12-25\n", "quote 2026"),
        ("? [a]\n: 1\n? [a]\n: 2\n", "every key is text"),
    ],
)
def test_odd_front_matter_is_refused_naming_the_page(front, words):
    with pytest.raises(ValueError, match=r"p\.md") as e:
        review.sections(page(front), "p.md")
    assert words in str(e.value)


def test_windows_line_ends_are_refused():
    with pytest.raises(ValueError, match="Windows line end"):
        review.sections("---\r\nreview_sections: {}\r\n---\r\n", "p.md")


def test_the_fence_reading_is_the_docs_own():
    """The docs' in_code(), as fpgas.online-docs tools/sync_repos.py has it, on the cases its rule names."""
    lines = ["```", "## a", "```", "```a`b", "## b", "~~~~", "~~~", "x", "~~~~", "## c"]
    assert review.in_code(lines) == [True, True, True, False, False, True, True, True, True, False]
