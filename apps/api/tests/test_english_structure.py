from app.ingest.structure import flatten_problem


def test_flatten_english_parent_and_children_into_one_problem():
    stem = flatten_problem(
        {
            "letter": "A",
            "title": "The True Value of Work",
            "stem": "Shared passage with blanks 21–22.\nWords: A. grow B. work",
            "sub_questions": [
                {
                    "number": "21",
                    "stem": "Choose the correct word.",
                    "options": ["A. equal", "B. equals", "C. equalled"],
                }
            ],
        }
    )

    assert stem.startswith("(A)\n\nThe True Value of Work\n\nShared passage")
    assert "Words: A. grow B. work" in stem
    assert "21. Choose the correct word.\nA. equal\nB. equals\nC. equalled" in stem


def test_flatten_keeps_legacy_plain_stems_unchanged():
    assert flatten_problem({"stem": "A standalone question."}) == "A standalone question."
