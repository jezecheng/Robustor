"""Conservative source-fragment joins, without changing a Prompt or guessing IDs."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
import re
from typing import Any

NEXT = re.compile(r"\s*[（(]续下页[）)]\s*$")
PREVIOUS = re.compile(r"^\s*[（(]接上页[）)]\s*")


def continuation_flags(raw: dict[str, Any]) -> tuple[bool, bool]:
    stem = str(raw.get("stem") or raw.get("stem_latex") or "")
    flag = raw.get("continuation")
    return (raw.get("continues") is True or flag == "continues_next_page" or bool(NEXT.search(stem)),
            raw.get("continued") is True or flag == "continues_previous_page" or bool(PREVIOUS.search(stem)))


def join_stems(before: str, after: str) -> str:
    left = NEXT.sub("", before).rstrip()
    right = PREVIOUS.sub("", after).lstrip()
    if not left:
        return right
    if not right or right in left:
        return left
    if left in right:
        return right  # English's unchanged Prompt may return a complete merged passage.
    if re.search(r"[=+\-*/]\\?\$\$$", left) and right.startswith("$$"):
        # An equation cut at a page boundary: remove only the artificial closing/
        # reopening delimiters, retaining both printed halves and every unit.
        return left[:-2] + right[2:]
    return left + "\n" + right


def _children(value: dict) -> list[dict]:
    return [child for child in value.get("parts", value.get("sub_questions", [])) or [] if isinstance(child, dict)]


def join_children(before: list[dict], after: list[dict]) -> list[dict]:
    result = deepcopy(before)
    left_counts = Counter(str(child.get("number") or "") for child in before)
    right_counts = Counter(str(child.get("number") or "") for child in after)
    for child in after:
        number = str(child.get("number") or "")
        if number and left_counts[number] == right_counts[number] == 1:
            old = next(item for item in result if str(item.get("number") or "") == number)
            merged = {**old, **deepcopy(child)}
            merged["stem"] = join_stems(str(old.get("stem") or ""), str(child.get("stem") or ""))
            nested = join_children(_children(old), _children(child))
            if nested:
                merged["sub_questions"] = nested
                merged.pop("parts", None)
            old.update(merged)
        else:
            # Duplicate/unknown labels remain separate source candidates. Never
            # select by array position or throw away one of their printed texts.
            result.append(deepcopy(child))
    return result


def join_fragments(before: dict, after: dict, *, page: int) -> dict:
    result = {**before, **deepcopy(after)}
    result["source_key"], result["problem_id"] = before["source_key"], before["problem_id"]
    result["stem"] = join_stems(str(before.get("stem") or ""), str(after.get("stem") or ""))
    result["sub_questions"] = join_children(_children(before), _children(after))
    result.pop("parts", None)
    result["page_end"] = page
    result["has_figure"] = bool(before.get("has_figure") or after.get("has_figure"))
    for key in ("title", "letter", "figure_desc"):
        result[key] = after.get(key) or before.get(key)
    for key in ("figure_ids", "source_pages", "review_notes"):
        result[key] = list(dict.fromkeys([*(before.get(key) or []), *(after.get(key) or [])]))
    fragments = before.get("raw_fragments") or [before.get("raw") or deepcopy(before)]
    result["raw_fragments"] = [*fragments, after.get("raw") or deepcopy(after)]
    return result


_TOP_LABEL = re.compile(r"(?m)^[ \t]*([（(]([1-9]\d?)[）)])[ \t]*")
_CIRCLED = re.compile(r"(?m)^[ \t]*([①②③④⑤⑥⑦⑧⑨⑩])[ \t]*")


def printed_parts(stem: str) -> list[dict[str, Any]]:
    """Adapt only explicit line-leading, unique 1..N printed small questions.

    Raw text remains the canonical full stem. This supplies identities/answer
    scopes, not a new interpretation of inline condition lists or math options.
    """
    matches = list(_TOP_LABEL.finditer(stem))
    if len(matches) < 2 or [int(match[2]) for match in matches] != list(range(1, len(matches) + 1)):
        return []
    result = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(stem)
        text = stem[match.end():end].rstrip()
        child = {"number": match[1], "stem": text, "options": []}
        nested = list(_CIRCLED.finditer(text))
        if len(nested) >= 2 and [item[1] for item in nested] == list("①②③④⑤⑥⑦⑧⑨⑩"[:len(nested)]):
            child["sub_questions"] = [{"number": item[1], "stem": text[item.end():nested[pos + 1].start() if pos + 1 < len(nested) else len(text)].rstrip(),
                                       "options": []} for pos, item in enumerate(nested)]
        result.append(child)
    return result
