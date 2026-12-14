"""Text helpers for deterministic verification: normalisation, tokens, numbers."""
import re
import unicodedata

_CHAR_MAP = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", "−": "-",
    "­": None,            # soft hyphen
    " ": " ",
})


def normalize(text: str) -> str:
    """NFKC, tidy quotes/dashes, re-join words hyphenated across line breaks,
    collapse whitespace. Applied identically to quotes and source text."""
    t = unicodedata.normalize("NFKC", text).translate(_CHAR_MAP)
    t = re.sub(r"-\s*\n\s*(?=[a-z])", "", t)
    # PDF fonts often extract the degree sign as a control character ("190<0x02>C"): read it as a degree
    # sign between a number and C/F/K, and drop any other stray control characters.
    t = re.sub(r"(?<=\d)[\x00-\x08\x0b\x0c\x0e-\x1f]\s*(?=[CFK]\b)", "°", t)
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", t)
    return re.sub(r"\s+", " ", t).strip()


_WORD = re.compile(r"[^\W\d_]+|\d+(?:[.,]\d+)*")


def tokens(text: str) -> list[str]:
    """Lower-cased word and number tokens (punctuation dropped)."""
    return [m.group().lower() for m in _WORD.finditer(text)]


# ---- numbers ---------------------------------------------------------------

# Digits not glued to letters before them (so H1N1, CD4, IL6 are ignored).
_NUM = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)*(?![.,]?\d)")

_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
         "seventy": 70, "eighty": 80, "ninety": 90}
_COMPOUND = re.compile(
    rf"\b({'|'.join(_TENS)})[- ]({'|'.join(k for k in _ONES if 0 < _ONES[k] < 10)})\b")
_SINGLE = re.compile(rf"\b({'|'.join([*_ONES, *_TENS])})\b")


def canon_num(s: str) -> str:
    """'4.0' -> '4', '1,000' -> '1000', '0,5' -> '0.5' (so spellings compare equal)."""
    s = s.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+", s) else s.replace(",", ".")
    try:
        return format(float(s), "g")
    except ValueError:
        return s


def numbers_in(text: str, *, skip_one: bool = False) -> set[str]:
    """Canonical numbers in text, including spelled-out ones ('twelve' -> '12').
    skip_one: ignore the word 'one' (usually a pronoun in claim text)."""
    t = normalize(text)
    found = {canon_num(m.group()) for m in _NUM.finditer(t)}
    low = t.lower()
    for m in _COMPOUND.finditer(low):
        found.add(str(_TENS[m.group(1)] + _ONES[m.group(2)]))
    low = _COMPOUND.sub(" ", low)
    for m in _SINGLE.finditer(low):
        w = m.group(1)
        if skip_one and w == "one":
            continue
        found.add(str(_ONES.get(w, _TENS.get(w))))
    return found


# ---- lexical support -----------------------------------------------------------

_STOP = frozenset("""
that this with from were have been being which their there these those than then
into over under when what where while also such more most some only other both
each very can could would should will shall about after before between during
within without through against among across per via using used use based
""".split())


def stems(text: str) -> set[str]:
    """4-letter stems of content words ('stable'/'stability' -> 'stab')."""
    return {t[:4] for t in tokens(normalize(text))
            if len(t) >= 4 and t not in _STOP and not t[0].isdigit()}


def support(claim_text: str, evidence: str) -> float:
    """Share of the claim's content-word stems that occur in the cited text.
    A crude check that a real quote is not being used for an unrelated claim."""
    cs = stems(claim_text)
    return 1.0 if not cs else len(cs & stems(evidence)) / len(cs)


# ---- sentence context and semantic guards ---------------------------------------------------------

_NUMWORDS = frozenset([*_ONES, *_TENS, "hundred", "thousand", "million", "billion"])
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])")


def sentences(text: str) -> list[str]:
    return [s for s in _SENT.split(normalize(text)) if s.strip()]


def context_of(quote_segments: list[str], chunk_texts: list[str]) -> str:
    """The sentence(s) of the cited chunks that contain the quote. A quote is often a fragment;
    the claim is judged against its whole sentence, not just the fragment."""
    keep: list[str] = []
    for seg in quote_segments:
        qt = set(tokens(normalize(seg).lower()))
        if not qt:
            continue
        best, best_f = None, 0.0
        for ct in chunk_texts:
            for s in sentences(ct):
                f = len(qt & set(tokens(s.lower()))) / len(qt)
                if f > best_f:
                    best, best_f = s, f
        if best is not None and best_f >= 0.6 and best not in keep:
            keep.append(best)
    return " ".join(keep)


def content_stems(text: str) -> set[str]:
    return {s for s in stems(text) if not any(w.startswith(s) for w in _NUMWORDS if len(w) >= 4 and w[:4] == s)}


_NEG = re.compile(r"\b(?:not|no|never|cannot|without|neither|nor|none)\b|n['’]t\b", re.I)
_HARD_NEG = re.compile(r"\b(?:not|never|cannot)\b|n['’]t\b", re.I)
# Opposite pairs: a claim using one side while the source uses only the other has reversed the finding.
_ANTONYMS = (("increas", "decreas"), ("increas", "reduc"), ("rise", "fall"), ("rose", "fell"), ("elevat", "reduc"),
             ("above", "below"), ("higher", "lower"), ("greater", "less"), ("greater", "fewer"), ("more", "less"),
             ("more", "fewer"), ("faster", "slower"), ("longer", "shorter"), ("improv", "worsen"), ("improv", "declin"),
             ("exceed", "below"), ("gain", "loss"), ("increas", "declin"), ("up", "down"))
_QUANT = frozenset({"all", "every", "always", "never", "only", "completely", "entirely", "universally",
                    "guaranteed", "any", "each", "whole"})
# Causal verbs: a claim that upgrades "improved"/"associated" to "caused" is asserting more than the source.
_CAUSAL = re.compile(
    r"\bcaus\w*\b|\bled to\b|\bleads to\b|\bresult(?:ed|ing) in\b|\bproduc(?:e|es|ed|ing)\b|"
    r"\btrigger\w*\b|\binduc(?:e|es|ed|ing)\b|\bbrought about\b|\bgave rise to\b", re.I)
_UNIT_STOP = frozenset("of and to at in for with the a an was were is are or than by on from that as versus vs per "
                       "after before during within over under between among into onto upon about around approximately "
                       "mean median total".split())
_PAIR = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)*)\s*(°\s*[CFKcfk]\b|%|[A-Za-zµμ]+(?:/[A-Za-zµμ]+)?)")
_TEMP = {"c": "c", "celsius": "c", "degc": "c", "f": "f", "fahrenheit": "f", "k": "k", "kelvin": "k"}


def _digitize(text: str) -> str:
    low = normalize(text).lower()
    low = _COMPOUND.sub(lambda m: str(_TENS[m.group(1)] + _ONES[m.group(2)]), low)
    return _SINGLE.sub(lambda m: str(_ONES.get(m.group(1), _TENS.get(m.group(1)))), low)


# Measurement units only. A word after a number that is not one ("2023 review", "1 daughter", "20 patients") is a
# label or a count, not a unit; numbers themselves are checked separately (strict_numbers), so nothing is lost.
_UNITS = frozenset("""
% c f k s sec second min minute h hr hour d day wk week mo month yr year ms us µs ns
g mg ug µg μg ng pg kg kda da mol mmol umol µmol μmol nmol pmol m mm um µm μm nm pm cm km
l ml ul µl μl nl dl mm m molar ppm ppb ppt wt vol v mv kv a ma µa w mw kw mwh kwh wh j kj mj ev kev mev cal kcal
pa kpa mpa gpa bar mbar atm psi torr hz khz mhz ghz rpm rcf iu u mah ah ohm kohm db lux cd gy sv bq ci kbp bp mb gb kb
""".split())


def _unit(u: str) -> str | None:
    u = u.lower().replace("°", "").replace(" ", "")
    if u in _UNIT_STOP or not u:
        return None
    u = _TEMP.get(u, u)
    u = u[:-1] if len(u) > 3 and u.endswith("s") else u          # years -> year, hours -> hour
    parts = u.split("/")
    return u if all(p in _UNITS for p in parts if p) and any(parts) else None


def number_units(text: str) -> set[tuple[str, str]]:
    """{(number, unit)} for numbers directly followed by a unit; spelled numbers are digitised."""
    out = set()
    # "4-year", "10-mg" read like "4 year", "10 mg"
    for m in _PAIR.finditer(re.sub(r"(?<=\d)-(?=[a-zµμ])", " ", _digitize(text))):
        u = _unit(m.group(2))
        if u:
            out.add((canon_num(m.group(1)), u))
    return out


_WORDTOK = re.compile(r"\d+(?:[.,]\d+)*|[a-zµμ]+")


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") else w


def number_words(text: str) -> set[tuple[str, str]]:
    """{(number, word)} for numbers followed by a word that is not a measurement unit ("240 children")."""
    out = set()
    for m in _PAIR.finditer(re.sub(r"(?<=\d)-(?=[a-zµμ])", " ", _digitize(text))):
        w = m.group(2).lower()
        if w not in _UNIT_STOP and not _unit(w) and w.isalpha():
            out.add((canon_num(m.group(1)), _stem(w)))
    return out


def number_neighbours(text: str, span: int = 3) -> dict[str, set[str]]:
    """number -> stems of the words within `span` tokens of each place it occurs."""
    toks = _WORDTOK.findall(re.sub(r"(?<=\d)-(?=[a-zµμ])", " ", _digitize(text)))
    out: dict[str, set[str]] = {}
    for i, t in enumerate(toks):
        if t[0].isdigit():
            words = {_stem(x) for x in toks[max(0, i - span): i + span + 1] if not x[0].isdigit()}
            out.setdefault(canon_num(t), set()).update(words)
    return out


# Contrastive conjunctions divide one sentence into two findings (see number_attachments).
_CLAUSE_SPLIT = frozenset({"but", "however", "whereas", "although", "though"})


def _attachment(toks: list[str], i: int) -> tuple[str, str] | None:
    """Unit ("%", "c", "mg") or following word ("patients", "weeks") for the number at toks[i]."""
    if i + 1 >= len(toks) or not toks[i + 1].isalpha():
        return None
    nxt = toks[i + 1]
    if nxt in ("pct", "percent", "percentage"):
        return ("unit", "%")
    u = _unit(nxt)
    if u:
        return ("unit", u)
    if nxt in _UNIT_STOP:
        return None
    return ("word", _stem(nxt))


def _number_tokens(text: str) -> list[str]:
    t = re.sub(r"(\d)\s*%", r"\1 pct", _digitize(text))
    t = re.sub(r"(?<=\d)-(?=[a-zµμ])", " ", t)
    return _WORDTOK.findall(t)


def number_attachments(text: str, span: int = 3) -> dict[tuple[str, tuple[str, str] | None], set[str]]:
    """(number, attachment) -> content-word stems within `span` tokens of each occurrence.
    The attachment keeps the same number used two ways apart ("80%" vs "80 °C"); spelled-out
    numbers are digitised and "%" reads as a unit. The attachment word itself ("weeks" in
    "12 weeks") is not a neighbour: it would otherwise match any other number of weeks.
    Windows never cross a sentence or a contrastive conjunction ("retained ... at 60 °C but
    lost ... at 80 °C"): a word belongs to the clause its number is in, not to the number
    across the "but" or in the next sentence."""
    out: dict[tuple[str, tuple[str, str] | None], set[str]] = {}
    for sent in sentences(text):
        toks = _number_tokens(sent)
        start = 0
        for i, tok in enumerate([*toks, ""]):
            if tok in _CLAUSE_SPLIT or i == len(toks):
                _attachments_in(toks[start:i], span, out)
                start = i + 1
    return out


# Glue words between a number and its label ("14% of the treated group", "80% of its activity"):
# they carry no meaning and must not push the label out of the number's window.
_GLUE = frozenset({"pct", "of", "the", "a", "an", "its", "in", "at", "to"})


def _window(toks: list[str], i: int, span: int) -> list[int]:
    """Indices up to `span` non-glue tokens either side of i, stopping before the next number:
    a word past another number belongs to that number, not this one ("tolerated" past 25 °C
    is not about 4 °C)."""
    idx = []
    for step in (-1, 1):
        count, j = 0, i + step
        while 0 <= j < len(toks) and count < span:
            if toks[j][0].isdigit():
                break
            if toks[j] not in _GLUE:
                count += 1
                idx.append(j)
            j += step
    return idx


def _attachments_in(toks: list[str], span: int,
                    out: dict[tuple[str, tuple[str, str] | None], set[str]]) -> None:
    for i, tok in enumerate(toks):
        if not tok[0].isdigit():
            continue
        att = _attachment(toks, i)
        win = " ".join(toks[j] for j in _window(toks, i, span)
                       if toks[j].isalpha() and not (att is not None and j == i + 1))
        out.setdefault((canon_num(tok), att), set()).update(stems(win))


def _merge_maps(dst: dict, src: dict) -> None:
    for k, v in src.items():
        dst.setdefault(k, set()).update(v)


def association_problem(claim: str, quote: str, context: str,
                         chunk_text: str | list[str]) -> str | None:
    """A number reattached to the wrong group or condition: a word sitting next to a number in the
    claim sits next to a DIFFERENT number with the same unit, or the same number with a different
    unit, in the cited chunks, and never next to this number+unit in the quoted evidence. Catches
    swapped group percentages ("6% treated" when the source says 6% placebo), a duration moved to
    the wrong temperature ("30 minutes at 80 °C" when the source says 30 minutes at 60 °C), and a
    verb moved to the temperature where the source says the opposite ("retained at 80 °C" when the
    source says "retained 80%" but "lost all activity at 80 °C"). A word the source attaches to the
    same number+unit, or to no number at all (paraphrase), is never flagged. Only measurements
    (unit attachments: %, °C, mg, ...) are checked: a following word ("240 patients") is a label
    the unit checks already police, and a bare designator ("6061-T6") is not a quantity at all.
    Quote, context and each chunk are mapped separately, so a window never crosses from one
    passage into the next."""
    claim_map = number_attachments(claim)
    ev_map: dict = {}
    for part in (quote, context):
        _merge_maps(ev_map, number_attachments(part))
    src_map: dict = {}
    texts = [chunk_text] if isinstance(chunk_text, str) else chunk_text
    for t in texts:
        _merge_maps(src_map, number_attachments(t))
    for (n, att), words in sorted(claim_map.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        if att is None or att[0] != "unit":
            continue
        quoted = ev_map.get((n, att), set())
        for w in sorted(words):
            if w in quoted:
                continue
            for (m, att2), swords in src_map.items():
                if (m, att2) == (n, att) or w not in swords:
                    continue
                if att2 is None or att2[0] != "unit":
                    continue
                if m == n or att2 == att:
                    return f"number_association:{n} {w}"
    return None


def semantic_problem(claim: str, quote: str, context: str, chunk_text: str | list[str]) -> str | None:
    """Cheap, deterministic checks for the ways a TRUE quote is most often turned into a false claim.
    Returns a purge reason or None. Intentionally conservative: when in doubt, purge.
    `chunk_text` is one cited chunk's text or the list of them; the association check maps each
    chunk separately so a window never crosses from one chunk into the next."""
    texts = [chunk_text] if isinstance(chunk_text, str) else chunk_text
    joined = " ".join(texts)
    ev = f"{quote} {context}"
    # 1. negation: a claim that negates something the source does not, or drops the source's negation
    if (_NEG.search(claim) and not _NEG.search(ev)) or (_HARD_NEG.search(quote) and not _NEG.search(claim)):
        return "negation_mismatch"
    # 2. direction: increase/decrease, above/below ... reversed relative to the source
    cw, ew = set(tokens(claim.lower())), set(tokens(ev.lower()))
    for x, y in _ANTONYMS:
        for a_, b_ in ((x, y), (y, x)):
            claim_a = any(t.startswith(a_) for t in cw)
            ev_a = any(t.startswith(a_) for t in ew)
            ev_b = any(t.startswith(b_) for t in ew)
            if claim_a and not ev_a and ev_b:
                return "direction_mismatch"
    # 3. units: every number the claim attaches a unit to must carry that unit in the source
    src = number_units(joined)
    for n, u in sorted(number_units(claim)):
        if (n, u) not in src:
            return f"unit_mismatch:{n} {u}"
    # 3b. counts and labels ("240 children", "1 daughter"): where the source has the same number, the claim's word must
    # appear near it there. Catches "240 children" when the source says "240 adults"; "a 2023 review" passes "a review
    # (2023)". A number the source lacks is rejected elsewhere (strict_numbers).
    near = number_neighbours(joined)
    for n, w in sorted(number_words(claim)):
        if n in near and w not in near[n]:
            return f"unit_mismatch:{n} {w}"
    # 4. absolute words the source does not use
    q = {t for t in tokens(claim.lower()) if t in _QUANT} - set(tokens(ev.lower()))
    if q:
        return f"unsupported_quantifier:{sorted(q)[0]}"
    # 5. number association: a word next to a number in the claim that the source attaches elsewhere
    problem = association_problem(claim, quote, context, texts)
    if problem:
        return problem
    # 6. causal upgrade: "caused" needs a causal verb in the source, not just improvement/association
    if _CAUSAL.search(claim) and not _CAUSAL.search(ev):
        return "causal_upgrade"
    return None
