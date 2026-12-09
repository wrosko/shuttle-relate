from shuttle.text import content_tokens, dates_in, numbers_in


def test_numbers_skip_date_parts_and_read_number_words():
    assert numbers_in("Top 5 customers since 2025-03-01 with over 2.5 seats") == (5, 2.5)
    assert numbers_in("the three biggest") == (3,)


def test_content_tokens_keep_quoted_phrases_first_and_drop_stopwords():
    tokens = content_tokens('Which movies mention "Real World" and Keanu?')
    assert tokens[0] == "Real World"
    assert "Keanu" in tokens and "Which" not in tokens and "and" not in tokens


def test_dates_give_the_day_and_the_exclusive_end():
    found = {c.iso: c.description for c in dates_in("between 2025-10-01 and 2025-12-31")}
    assert list(found) == ["2025-10-01", "2025-10-02", "2025-12-31", "2026-01-01"]
    assert "exclusive end" in found["2026-01-01"]


def test_months_quarters_and_years_give_their_span():
    assert [c.iso for c in dates_in("tickets in October 2025")] == ["2025-10-01", "2025-11-01"]
    assert [c.iso for c in dates_in("Q4 2025 deployments")] == ["2025-10-01", "2026-01-01"]
    assert [c.iso for c in dates_in("since Dec 2024")] == ["2024-12-01", "2025-01-01"]
    assert [c.iso for c in dates_in("incidents in 2026")] == ["2026-01-01", "2027-01-01"]
    assert [c.iso for c in dates_in("on 1 January 2025")] == ["2025-01-01", "2025-01-02"]


def test_relative_dates_and_impossible_dates_give_nothing():
    assert dates_in("what happened last month?") == ()
    assert dates_in("on 2025-02-31") == ()
