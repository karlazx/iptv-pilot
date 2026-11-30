"""Find literal terms in adjacent pieces of an existing transcript."""

import re
from datetime import timedelta

from iptv_pilot.common.chinese import simplified
from iptv_pilot.common.live import segments_text
from iptv_pilot.watch import rules

CONTEXT_SECONDS = 8


def normalize(text):
    return simplified(rules.normalize(text))


def term_pattern(forms):
    # ASCII words should not match inside unrelated Latin words, while names
    # in unsegmented Han text can match within a sentence.
    patterns = []
    for value in forms:
        if not value:
            continue
        left = r"(?<![a-z0-9])" if value[0].isascii() and value[0].isalnum() else ""
        right = r"(?![a-z0-9])" if value[-1].isascii() and value[-1].isalnum() else ""
        patterns.append(left + re.escape(value) + right)
    return "|".join(patterns)


def terms_for(rule, terms):
    result = {}
    for name in rule["keywords"]:
        value = normalize(name)
        result.setdefault(f"text:{value}", (name, {value}))
    for term_id in rule["term_ids"]:
        term = terms.get(term_id)
        if term and term.get("channel_id") in (None, rule["channel_id"]):
            name = term["name"]
            value = normalize(name)
            _, forms = result.setdefault(f"text:{value}", (name, {value}))
            forms.update(normalize(alias) for alias in term["aliases"])
    return result


def hits(rule, terms, previous, current):
    """Yield matching transcript spans with the existing recording offsets."""
    if not current:
        return
    boundary = current[0]["start"]
    context = [s for s in previous if boundary - CONTEXT_SECONDS <= s["end"] <= boundary + 0.5]
    combined = [(False, row) for row in context] + [(True, row) for row in current]
    pieces = []
    text = ""
    for is_current, row in combined:
        value = normalize(row["text"])
        if not value:
            continue
        separate = not row.get("word") or row["text"][:1].isspace()
        if text and separate and not rules.HAN_GAP.search(f"{text[-1]} {value[0]}"):
            text += " "
        start = len(text)
        text += value
        pieces.append((start, len(text), is_current, row))

    exclude = term_pattern(normalize(word) for word in rule["exclude"])
    if exclude and re.search(exclude, text):
        return
    for key, (name, forms) in terms_for(rule, terms).items():
        forms = sorted(forms, key=lambda form: (-len(form), form))
        pattern = term_pattern(forms)
        if not pattern:
            continue
        for match in re.finditer(pattern, text):
            span = [piece for piece in pieces if piece[0] < match.end() and piece[1] > match.start()]
            if not any(piece[2] for piece in span):
                continue
            first, last = span[0][3], span[-1][3]
            yield {
                "term_key": key, "term": name,
                "offset": first["start"], "end_offset": last["end"],
                "text": segments_text([item[3] for item in span]),
                "verification_forms": forms,
            }


def recorded_matches(event, segments):
    """Recheck the recording around the original position using formal transcript text."""
    first = event["offset"] - CONTEXT_SECONDS
    last = event["end_offset"] + CONTEXT_SECONDS
    nearby = [row for row in segments if row["end"] > first and row["start"] < last]
    text = normalize(segments_text(nearby))
    pattern = term_pattern(normalize(form) for form in event["verification_forms"])
    return bool(pattern and re.search(pattern, text))


def evidence_time(capture_started_at, match):
    return capture_started_at + timedelta(seconds=match["offset"])
