import argparse, hashlib, json, math, re, subprocess, sys, time, urllib.error, urllib.parse, \
    urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
from ratelimit import UA, brief, configure, get_json as get, stats as http_stats

SCHEMA = "1d.10"
LEAD_SOURCE = "action=query prop=extracts|info exintro explaintext, keyed on pageid"
MAX_VERIFY_ROUNDS = 3
ANCHOR_FIELD = {"date": "year", "attribution": "attribution", "property": "property_cue"}
SPAN_FIELD = {"date": "year_span", "attribution": "attribution_span",
              "property": "property_span"}
API = "https://en.wikipedia.org/w/api.php"
ANCHOR_TYPES = ("date", "attribution", "property")
RESERVE_FACTORS = {"date": 1.5, "attribution": 1.5, "property": 2.0}

MIN_WORDS, MAX_WORDS = 6, 60

YEAR_RE = (r"\b(?:1[0-9]{3}|20[0-2][0-9])s?\b"
           r"|\b(?:[1-9][0-9]?(?:st|nd|rd|th))[-\s]century\b"
           r"|\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
           r"eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|"
           r"eighteenth|nineteenth|twentieth)[-\s]century\b")

_CUE = (r"named\s+after|named\s+for|discovered\s+by|invented\s+by|proposed\s+by|"
        r"formulated\s+by|introduced\s+by|developed\s+by|described\s+by|written\s+by|"
        r"composed\s+by|painted\s+by|built\s+by|signed\s+by|founded\s+by|proved\s+by|"
        r"conjectured\s+by|coined\s+by|designed\s+by|devised\s+by|established\s+by|"
        r"created\s+by|published\s+by|commissioned\s+by|"
        r"attributed\s+to|credited\s+to|\bby\b")
CUE_RE = re.compile(rf"\b(?:{_CUE})\s+")

NOT_AGENT_RE = re.compile(
    r"\b(?:followed|bordered|surrounded|accompanied|characteri[sz]ed|inspired|affected|"
    r"covered|replaced|separated|divided|marked|dominated|influenced|preceded|succeeded|"
    r"flanked|crossed|traversed|limited|bounded|caused|measured|made|accounted|"
    r"outnumbered|offset|balanced|joined|linked|connected|powered|driven|fu?elled|fueled|"
    r"operated|heated|cooled|lit|fed|supplied|protected|threatened|hit|struck|damaged|"
    r"destroyed|defined|determined|given|governed|represented|denoted|known|used|"
    r"reduced|increased|raised|lowered|multiplied|indicated|shown|explained|served|"
    r"owned)\s+(?:by|after)\s*$", re.I)

_PARTICLES = {"van", "von", "de", "der", "den", "da", "di", "du", "del", "della", "la",
              "le", "of", "the", "bin", "ibn", "al", "y", "ter", "zu", "de'", "d'", "dei",
              "degli", "delle", "do", "dos", "das"}
_DETERMINERS = {"the", "a", "an", "this", "that", "these", "those", "its", "his", "her",
                "their", "our", "several", "many", "some"}
_LINK_WORDS = {"and", "or", "in", "on", "at", "of", "for", "with", "during", "from", "to",
               "as", "who", "whom", "whose", "which", "that", "while", "when", "after",
               "before", "but", "nor", "is", "was", "were", "are", "has", "had", "have",
               "near", "into", "than", "by", "between", "under", "over", "around"}
_TRAIL = ".,;:)\"”’"
_HONORIFICS = {"Dr", "Prof", "Professor", "Mr", "Mrs", "Ms", "Count", "Countess"}
_INITIAL = re.compile(r"[A-Z]\.")
_NAME_TOKEN = re.compile(r"[A-Z][\w’'\-–.&]*")


def _name_token(tok):
    t = tok.rstrip(_TRAIL).lstrip("(\"“‘")
    return bool(_NAME_TOKEN.fullmatch(t)) and t.lower() not in _DETERMINERS


def _ends_name(tok):
    return tok[-1] in _TRAIL and not _INITIAL.fullmatch(tok)


def _read_name(toks, i):
    out, j = [], i
    while j < len(toks):
        t = toks[j]
        if out and t[:1] in "([":
            break
        if _name_token(t):
            out.append(t)
            j += 1
            if _ends_name(t):
                return " ".join(out).rstrip(_TRAIL).lstrip("(\"“‘"), j, True
            continue
        if out and t.lower() in _PARTICLES and j + 1 < len(toks) and _name_token(toks[j + 1]) \
                and not re.match(r"(?:January|February|March|April|May|June|July|August|"
                                 r"September|October|November|December)\b", toks[j + 1]):
            out.append(t)
            j += 1
            continue
        break
    return " ".join(out).lstrip("(\"“‘"), j, False


def _read_agent(s, pos):
    toks, offs = [], []
    for mm in re.finditer(r"\S+", s[pos:]):
        toks.append(mm.group(0))
        offs.append(pos + mm.start())

    def located(k, name):
        st = offs[k] + (len(toks[k]) - len(toks[k].lstrip("(\"“‘")))
        return name, st, st + len(name)

    i = 0
    while i < min(4, len(toks)) and toks[i][:1].islower() and not _ends_name(toks[i]):
        i += 1
    while i < len(toks) - 1 and toks[i].rstrip(".,") in _HONORIFICS:
        i += 1
    if i >= len(toks) or not _name_token(toks[i]) or toks[i].rstrip(".,") in _HONORIFICS:
        return None
    name, j, ended = _read_name(toks, i)
    if not name:
        return None
    if ended or j >= len(toks):
        return located(i, name)
    nxt = toks[j]
    if nxt.lower().rstrip(_TRAIL) in _LINK_WORDS or not nxt[:1].isalpha():
        return located(i, name)
    if nxt[:1].islower():
        for k in range(j, min(j + 4, len(toks))):
            if _name_token(toks[k]):
                name2, _, _ = _read_name(toks, k)
                if name2:
                    return located(k, name2)
                break
            if not toks[k][:1].islower() or _ends_name(toks[k]):
                break
        if len(name.split()) >= 2:
            return located(i, name)
        return None
    return located(i, name)

NAMES_RE = (r"\b[A-Z][a-zA-Z’'-]+"
            r"(?:\s+(?:of|de|van|von|der|the)\s+[A-Z][a-zA-Z’'-]+"
            r"|\s+[A-Z][a-zA-Z’'-]+)*")

PROPERTY_RE = (
    r"\b(?:increase|decrease|lengthen|shorten|accelerate|slow|amplif|dampen|"
    r"promote|inhibit|suppress|activate|deactivate|stimulate|block|"
    r"transport|carr(?:y|ies|ied)|store|secrete|bind|catalys|catalyz|"
    r"regulat|encode|convert|synthesi[sz]|metaboli[sz]|"
    r"emit|absorb|reflect|refract|scatter|orbit|rotat|decay|"
    r"prevent|trigger|induce|reverse)(?:e|es|ed|ing|s)?\b"
    r"|\b\d+(?:[.,]\d+)?\s*(?:km|m|cm|mm|nm|kg|g|mg|ms|min|hours?|days?|years?|"
    r"degrees?|percent|%|K|eV|keV|MeV|Hz|kHz|MHz|GHz|AU|ly|pc|bar|atm)\b")

SPACY_MODEL = "en_core_web_sm"
_NLP = None


def nlp():
    global _NLP
    if _NLP is None:
        try:
            import spacy
        except ImportError:
            sys.exit("phase 1D needs spaCy and en_core_web_sm: pip install -r requirements.txt")
        _NLP = spacy.load(SPACY_MODEL)
    return _NLP


def nlp_versions():
    m = nlp().meta
    import spacy
    return {"python": sys.version.split()[0], "spacy": spacy.__version__,
            "model": f"{m.get('lang')}_{m.get('name')}", "model_version": m.get("version")}


_MEASURE_WORDS = {
    "diameter", "radius", "length", "width", "breadth", "height", "depth", "thickness",
    "altitude", "elevation", "distance", "size", "area", "volume", "mass", "weight",
    "temperature", "frequency", "wavelength", "speed", "velocity", "span", "wingspan",
    "circumference", "perimeter", "capacity", "density", "pressure", "energy", "power",
    "voltage", "luminosity", "dimension", "dimensions", "aperture", "perihelion", "aphelion",
    "long", "wide", "high", "tall", "deep", "thick", "across", "broad",
    "measure", "weigh", "span", "stretch", "extend"}
_TIME_MEASURE_WORDS = {"half-life", "lifetime", "lifespan", "orbit", "rotation"}
_PERIOD_KINDS = {"orbital", "orbit", "rotation", "rotational", "sidereal", "synodic"}
_TIME_UNIT = re.compile(r"(?:ms|min|hours?|days?|years?)$", re.I)
_TEMPORAL_HEADS = {"ago", "after", "before", "later", "earlier", "old", "age", "within",
                   "since", "until", "lasting", "last", "aged"}
_DIM_BEFORE = re.compile(r"\d\s*[x×]\s*$")
_DIM_AFTER = re.compile(r"^\s*[x×]\s*\d")
_AGENT_ENTS = {"PERSON", "NORP", "ORG", "GPE"}

_PHYSICAL_VERBS = {"reflect", "refract", "scatter"}
_PHYSICAL_ARGS = {
    "light", "sunlight", "radiation", "wave", "sound", "signal", "beam", "ray", "photon",
    "electron", "neutron", "proton", "particle", "x-ray", "ultraviolet", "infrared",
    "microwave", "energy", "heat", "laser", "wavelength", "radio", "echo", "colour", "color"}
_CARRY_FIGURATIVE = {"title", "name", "salary", "label", "subtitle", "caption", "inscription",
                     "imprint", "topology", "structure", "meaning", "connotation", "weight",
                     "penalty", "sentence", "rank", "price", "stigma", "message"}
_FORECAST = {"expect", "predict", "forecast", "project", "anticipate"}
_EVIDENTIAL = {"show", "know", "think", "find", "believe", "consider", "say", "report",
               "suggest", "appear", "seem", "expect", "estimate", "propose", "claim",
               "demonstrate", "hypothesize", "argue", "predict"}
_ACRONYM = re.compile(r"^\S*(?:\s+[\w\-–]+){0,2}\s*\(\s*[A-Z][A-Za-z0-9\-]*[A-Z][A-Za-z0-9\-]*\s*[),;]")


def _lemma(t):
    return (t.lemma_ or t.text).lower()


def _ancestors(t, n):
    out, h = [], t
    for _ in range(n):
        if h.head is h:
            break
        h = h.head
        out.append(h)
    return out


def _clause_verb(t):
    h = t
    while h.dep_ in ("xcomp", "advcl", "conj", "pcomp") and h.head is not h \
            and h.head.pos_ in ("VERB", "AUX"):
        h = h.head
    return h


def _is_episodic(verb, doc):
    past = verb.tag_ == "VBD" or any(
        c.dep_ in ("aux", "auxpass") and c.tag_ == "VBD" for c in verb.children)
    perfect = any(c.dep_ == "aux" and _lemma(c) == "have" for c in verb.children)
    if not (past or perfect):
        return False
    if any(e.label_ == "DATE" for e in doc.ents):
        return True
    for c in verb.children:
        if c.dep_ in ("nsubj", "nsubjpass") and (c.ent_type_ in _AGENT_ENTS or any(
                g.dep_ in ("amod", "compound") and g.ent_type_ in _AGENT_ENTS
                for g in c.children)):
            return True
    return False


def _check_quantity(doc, span, m):
    unit = span[-1]
    near = [unit] + _ancestors(unit, 2) + [c for c in unit.children]
    if any(_lemma(t) in _TEMPORAL_HEADS for t in near):
        return "temporal_quantity"
    context = [unit] + _ancestors(unit, 3)
    for t in list(context):
        context += [g for c in t.children if c.dep_ == "prep" for g in c.children
                    if g.dep_ == "pobj"]
        if _lemma(t) == "be":
            for c in t.children:
                if c.dep_ in ("nsubj", "nsubjpass"):
                    context += [c] + [g for g in c.children if g.dep_ in ("compound", "amod")]
    context += [c for t in list(context) for c in t.children if c.dep_ in ("amod", "compound")]
    words = {_lemma(t) for t in context} | {t.text.lower() for t in context}
    if re.fullmatch(r"\d+[Kk]", m.group(0)):
        return "isotope_or_symbol"
    if _TIME_UNIT.search(unit.text):
        if not (words & _TIME_MEASURE_WORDS or ("period" in words and words & _PERIOD_KINDS)):
            return "temporal_quantity"
    elif not (words & (_MEASURE_WORDS | _TIME_MEASURE_WORDS)
              or _DIM_BEFORE.search(doc.text[max(0, m.start() - 12):m.start()])
              or _DIM_AFTER.search(doc.text[m.end():m.end() + 12])):
        return "no_measured_attribute"
    verb = next((a for a in _ancestors(unit, 6) if a.pos_ in ("VERB", "AUX")), None) \
        or next((t for t in doc if t.tag_ == "VBD"), None)
    if verb is not None and _is_episodic(verb, doc):
        return "episodic"
    return None


def _physical_args(t):
    args = [c for c in t.children if c.dep_ in ("dobj", "obj", "nsubj", "nsubjpass")]
    if t.dep_ in ("relcl", "acl") and t.head.pos_ in ("NOUN", "PROPN"):
        args.append(t.head)
    out = set()
    for a in args:
        for x in [a] + [c for c in a.children if c.dep_ in ("compound", "conj", "amod")]:
            out.add(_lemma(x))
    return out


def _purpose_of_past_action(t):
    def infinitival(x):
        return x.dep_ == "xcomp" or any(c.dep_ == "aux" and c.lower_ == "to"
                                        for c in x.children)

    def finite(x):
        return x.pos_ in ("VERB", "AUX") and (
            x.tag_ in ("VBD", "VBZ", "VBP") or any(
                c.dep_ in ("aux", "auxpass") and c.tag_ in ("VBD", "VBZ", "VBP", "MD")
                for c in x.children))

    purpose, gov = infinitival(t), None
    for a in t.ancestors:
        if finite(a):
            gov = a
            break
        purpose = purpose or (a.pos_ == "VERB" and infinitival(a))
    if not purpose or gov is None or _lemma(gov) in _EVIDENTIAL:
        return False
    return gov.tag_ == "VBD" or any(c.dep_ in ("aux", "auxpass") and c.tag_ == "VBD"
                                    for c in gov.children)


def _check_function(doc, span, m):
    t = span[0]
    if t.pos_ != "VERB":
        return f"not_a_verb:{t.pos_}"
    if _ACRONYM.search(doc.text[m.end():m.end() + 60]):
        return "naming_term"
    if t.tag_ == "VBN" and not any(c.dep_ in ("dobj", "obj") for c in t.children) and any(
            c.dep_ == "prep" and c.lower_ in ("to", "as") and any(
                g.dep_ == "pobj" and (g.pos_ == "PROPN" or g.text.isupper())
                for g in c.children) for c in t.children):
        return "naming_term"
    if _lemma(t) in ("shorten", "abbreviate") and t.tag_ == "VBN" and any(
            c.dep_ == "prep" and c.lower_ in ("from", "to", "as") for c in t.children):
        return "naming_term"
    if any(_lemma(a) in _FORECAST for a in [t] + _ancestors(t, 3) if a.pos_ == "VERB"):
        return "forecast"
    if t.text[:1].isupper() and t.i != span.sent.start:
        return "title_or_name"
    if t.ent_type_ in ("WORK_OF_ART", "ORG", "PERSON", "LAW", "EVENT"):
        return "title_or_name"
    if any(c.dep_ == "prt" for c in t.children):
        return "phrasal_verb"
    nxt = t.nbor(1) if t.i + 1 < len(doc) else None
    if (t.dep_ in ("amod", "compound") and t.tag_ in ("VBG", "VBN")) or (
            t.tag_ in ("VBG", "VBN") and nxt is not None and nxt.pos_ in ("NOUN", "ADJ")
            and not any(c.dep_ in ("dobj", "obj") for c in t.children)):
        return "participle_modifier"
    if t.tag_ == "VBG" and t.dep_ in ("xcomp", "amod", "conj") and (
            t.head.pos_ == "ADJ" or (t.head.tag_ == "VBN" and t.head.i == t.i - 1)):
        return "participle_modifier"
    if t.tag_ == "VBG" and t.i == span.sent.start:
        return "no_subject_gerund"
    if t.tag_ == "VBG" and any(c.dep_ == "aux" and _lemma(c) == "be" for c in t.children) \
            and not any(c.dep_ in ("dobj", "obj") for c in t.children):
        return "adjectival_participle"
    if t.tag_ in ("VBG", "VBN") and not any(
            c.dep_ in ("dobj", "obj", "agent", "ccomp", "xcomp", "dative") or
            (c.dep_ == "prep" and c.lower_ in ("to", "into", "by", "onto", "from"))
            for c in t.children):
        return "agentless_participle"
    if _is_episodic(_clause_verb(t), doc):
        return "episodic"
    if _purpose_of_past_action(t):
        return "purpose_of_past_action"
    lem = _lemma(t)
    if lem in _PHYSICAL_VERBS and not _physical_args(t) & _PHYSICAL_ARGS:
        return "semantic_selectional_restriction"
    if lem == "carry" and _physical_args(t) & _CARRY_FIGURATIVE:
        return "semantic_selectional_restriction"
    if lem == "absorb" and any(
            c.dep_ == "prep" and c.lower_ == "into" and any(
                g.dep_ == "pobj" and (g.ent_type_ in _AGENT_ENTS or g.pos_ == "PROPN")
                for g in c.children) for c in t.children):
        return "semantic_selectional_restriction"
    return None


_CONV_PRIMARY = re.compile(
    r"([−\-]?\d[\d,.]*(?:\s*°\s*[CF]\b|(?:\s+|-)(?:[A-Za-z]+\s+)?[A-Za-z]+\.?))\s*\(\s*$")
_CONV_AFTER = re.compile(r"^\s*(\([^()]*\d[^()]*\))")


def _quantity_subject(unit):
    v = next((a for a in _ancestors(unit, 10) if a.pos_ in ("VERB", "AUX")), None)
    subj = _subject(v) if v is not None else None
    if subj is None:
        n = next((a for a in _ancestors(unit, 4) if a.pos_ in ("NOUN", "PROPN")), None)
        subj = _noun_referent(n) if n is not None else None
    return subj


_QRANGE_BEFORE = re.compile(r"\d[\d,.]*(?:\s*[A-Za-z°%]+)?\s*(?:[–—\-]|\s(?:to|until)\s)\s*$")
_QRANGE_AFTER = re.compile(r"^(?:\s*/\s*[A-Za-z]+)?\s*(?:[–—\-]|\s(?:to|until)\s)\s*\d")


def _quantity_range(s, m):
    before, after = s[:m.start()], s[m.end():]
    if _QRANGE_BEFORE.search(before) or _QRANGE_AFTER.match(after):
        return True
    return bool(re.search(r"\bbetween\s+[\d,.]+(?:\s*[A-Za-z°%]+)?\s+and\s*$", before)
                or (re.search(r"\bbetween\s*$", before) and re.match(r"^\s+and\s+\d", after)))


_RAISING = {"tend", "seem", "appear", "happen", "prove", "continue"}


def _clause_host_not_topic(t, topic):
    h = t
    while h.dep_ == "conj" and h.head is not h and h.head.pos_ in ("VERB", "AUX"):
        h = h.head
    if not any(c.dep_ == "aux" and c.lower_ == "to" for c in h.children):
        return False
    if h.dep_ == "xcomp" and _lemma(h.head) in _RAISING:
        return False
    return not _about_topic(_subject(h), topic)


def find_property(s, topic=None, doc=None):
    cands = list(re.finditer(PROPERTY_RE, s, re.I))
    if not cands:
        return None, []
    if doc is None:
        doc = nlp()(s)
    rejected = []
    for m in cands:
        span = doc.char_span(m.start(), m.end(), alignment_mode="expand")
        if span is None or not len(span):
            rejected.append([m.group(0), "no_token_alignment"])
            continue
        quantitative = m.group(0)[:1].isdigit()
        if quantitative and _quantity_range(s, m):
            rejected.append([m.group(0), "range_out_of_scope"])
            continue
        why = (_check_quantity if quantitative else _check_function)(doc, span, m)
        if not why and topic is not None:
            t0 = span[0]
            if _in_title_or_quote(doc, m.start(), topic) or (
                    not quantitative and t0.lower_ in topic.title.lower().split()
                    and any(_lemma(x) in topic or x.lower_ in topic
                            for x in doc[t0.i + 1:t0.i + 4])):
                why = "in_title_or_quote"
            elif quantitative:
                if _other_entity(_quantity_subject(span[-1]), topic):
                    why = "subject_other_entity"
            elif _other_entity(_subject(t0), topic):
                why = "subject_other_entity"
            elif _clause_host_not_topic(t0, topic):
                why = "purpose_subject_not_topic"
            elif t0.dep_ == "acl" and not any(c.dep_ in ("nsubj", "nsubjpass")
                                              for c in t0.children) \
                    and not _about_topic(t0.head, topic):
                why = "modifier_of_other_entity"
        if why:
            rejected.append([m.group(0), why])
            continue
        cue, a, b, conv = m.group(0), m.start(), m.end(), None
        if quantitative:
            unit_tail = re.match(r"/[A-Za-z]+\b", s[b:])
            if unit_tail:
                b += unit_tail.end()
                cue = s[a:b]
            pm = _CONV_PRIMARY.search(s[:a])
            if pm:
                close = s.find(")", b)
                conv = [pm.end(1), close + 1 if close >= 0 else b]
                cue, a, b = pm.group(1), pm.start(1), pm.end(1)
            else:
                cm = _CONV_AFTER.match(s[b:])
                if cm:
                    conv = [b + cm.start(1), b + cm.end(1)]
        return {"cue": cue, "match": m.group(0), "span": [a, b], "conversion": conv,
                "subtype": "quantitative" if quantitative else "functional"}, rejected
    return None, rejected


_CREATE_VERBS = {
    "discover", "invent", "propose", "formulate", "introduce", "develop", "describe",
    "write", "compose", "paint", "build", "sign", "found", "prove", "conjecture", "coin",
    "design", "devise", "establish", "create", "publish", "commission", "author", "sculpt",
    "carve", "draw", "engrave", "illustrate", "direct", "produce", "manufacture",
    "construct", "synthesize", "synthesise", "isolate", "identify", "excavate", "translate",
    "conceive", "pioneer", "popularize", "popularise", "theorize", "theorise", "postulate",
    "patent", "compile", "choreograph", "record"}
_WORK_NOUNS = {
    "opera", "operetta", "painting", "symphony", "sculpture", "statue", "novel", "novella",
    "book", "poem", "play", "composition", "work", "series", "fresco", "film", "song",
    "album", "essay", "treatise", "collection", "sonata", "concerto", "mass", "cantata",
    "suite", "quartet", "quintet", "trio", "portrait", "drawing", "etching", "engraving",
    "mural", "story", "memoir", "writing", "monograph", "artwork", "oratorio", "ballet",
    "overture", "piece", "epic", "libretto", "manuscript", "photograph", "tapestry",
    "altarpiece", "triptych", "typeface", "font", "software", "program", "game", "theory",
    "hypothesis", "model", "method", "algorithm", "musical", "score", "anthology", "comic",
    "magazine", "textbook", "dictionary", "encyclopedia", "lecture", "dialogue", "satire",
    "publication", "report", "study", "standard", "language", "drug", "compound",
    "discovery", "invention"}
_ROLE_WORDS = {"Impressionist", "Expressionist", "Romantic", "Baroque", "Renaissance",
               "Jesuit", "Dominican", "Franciscan", "Benedictine", "Neoclassical",
               "Modernist", "Surrealist", "Cubist", "Mannerist", "Rococo", "Gothic"}
_NOT_AGENT_ENTS = {"NORP", "DATE", "TIME", "CARDINAL", "ORDINAL", "QUANTITY", "LANGUAGE",
                   "PERCENT", "MONEY"}
_PERIOD_WORDS = {"age", "period", "era", "epoch", "culture", "dynasty", "century",
                 "millennium", "reign"}
_MONTHS = ("January|February|March|April|May|June|July|August|September|October|"
           "November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec")

_TOPIC_STOP = {"the", "a", "an", "of", "in", "on", "and", "or", "for", "to", "with", "by",
               "at", "from", "as", "'s", "’s", "s", "de", "la", "le", "von", "van", "der",
               "type", "kind", "form", "part", "one", "term", "name", "group", "set",
               "class", "list", "number", "system", "process", "example"}
_PRONOUNS = {"it", "they", "this", "these", "its", "their", "itself", "themselves"}
_RELATIVE = {"which", "that", "who", "whom", "whose"}


class Topic(frozenset):
    title = ""


def topic_terms(title, extract):
    terms = set()
    base = re.sub(r"\s*\(.*?\)\s*$", "", title or "")
    for t in nlp()(base):
        if t.is_alpha and len(t.text) > 1:
            terms |= {t.lower_, _lemma(t)}
    first = next((x for x in split_sentences(extract or "") if x.strip()), "")
    if first:
        d = nlp()(first[:600])
        root = next((t for t in d if t.dep_ == "ROOT"), None)
        if root is not None:
            heads = [c for c in root.children if c.dep_ in ("nsubj", "nsubjpass", "attr")]
            for h in list(heads):
                heads += [g for c in h.children if c.dep_ == "prep" and c.lower_ == "of"
                          for g in c.children if g.dep_ == "pobj"]
                heads += [c for c in h.children if c.dep_ in ("compound", "conj")]
            for h in heads:
                if h.pos_ in ("NOUN", "PROPN") and h.is_alpha:
                    terms |= {h.lower_, _lemma(h)}
        terms |= {a.lower() for a in re.findall(r"\(\s*([A-Z][A-Za-z0-9\-]{1,12})\s*[;,)]",
                                                 first[:300])}
    t = Topic(terms - _TOPIC_STOP)
    t.title = re.sub(r"\s*\(.*?\)\s*$", "", title or "")
    return t


_OTHER_ENTS = {"PERSON", "ORG", "GPE", "NORP", "WORK_OF_ART", "LOC", "FAC", "EVENT",
               "PRODUCT", "LAW"}
_OTHER_WORDS = {"latter", "former", "he", "she", "him", "her", "his", "hers"}


def _other_entity(subj, topic):
    if subj is None or topic is None or _about_topic(subj, topic):
        return False
    if subj.lower_ in _OTHER_WORDS:
        return True
    return subj.pos_ == "PROPN" or subj.ent_type_ in _OTHER_ENTS


def _in_title_or_quote(doc, i, topic):
    text = doc.text
    if topic is not None and topic.title and len(topic.title) > 3:
        for mm in re.finditer(re.escape(topic.title), text, re.I):
            if mm.start() <= i < mm.end():
                return True
    for q in re.finditer(r"(?:^|(?<=[\s(]))[\"“‘'][^\"”’']{1,80}[\"”’']", text):
        if q.start() < i < q.end():
            return True
    return False


def _noun_referent(n):
    for _ in range(4):
        if n.dep_ == "attr" and _lemma(n.head) == "be":
            s = next((c for c in n.head.children if c.dep_ in ("nsubj", "nsubjpass")), None)
            if s is not None:
                return s
        if n.dep_ in ("appos", "conj") and n.head is not n:
            n = n.head
            continue
        break
    return n


def _subject(t):
    h = t
    if h.pos_ in ("NOUN", "PROPN"):
        return _noun_referent(h)
    for _ in range(6):
        s = next((c for c in h.children if c.dep_ in ("nsubj", "nsubjpass", "csubj")), None)
        if s is not None:
            if s.lower_ in _RELATIVE and h.dep_ in ("relcl", "acl"):
                return _noun_referent(h.head)
            return s
        if h.dep_ in ("relcl", "acl") and h.head.pos_ in ("NOUN", "PROPN"):
            return _noun_referent(h.head)
        if h.dep_ in ("xcomp", "advcl", "conj", "pcomp", "ccomp") and h.head is not h \
                and h.head.pos_ in ("VERB", "AUX", "NOUN", "PROPN"):
            h = h.head
            if h.pos_ in ("NOUN", "PROPN"):
                return _noun_referent(h)
            continue
        return None
    return None


def _about_topic(subj, topic, of_chain=False):
    if subj is None:
        return False
    if subj.lower_ in _PRONOUNS:
        return True
    title = getattr(topic, "title", "").lower()
    if title and len(subj.text) > 1 and subj.text.lower() in title:
        return True
    toks = [subj] + [c for c in subj.children if c.dep_ in ("compound", "poss", "amod", "nmod")]
    if of_chain:
        toks += [g for g in subj.subtree if g.pos_ in ("NOUN", "PROPN")]
    return any(x.lower_ in topic or _lemma(x) in topic for x in toks)


_UNIT_AFTER_YEAR = re.compile(
    r"^\s*-?\s*(?:m|km|cm|mm|ft|feet|foot|metres?|meters?|miles?|kilomet(?:re|er)s?|kg|"
    r"tonnes?|tons?|inhabitants|people|residents|km2|sq|hectares?|acres?|species|copies|"
    r"units|votes|members|pages|AU|ly|pc|K|°)\b", re.I)
_SCI_BEFORE = re.compile(r"(?:×|\d\s*x|\^|10−|10-)\s*$")
_ID_AFTER = re.compile(r"^\s?(?!(?:BC|BCE|CE|AD|AH|BP)\b)[A-Z]{1,2}\d*\b")
_ID_BEFORE = re.compile(r"[/#№]$")
_CITATION_BEFORE = re.compile(r"et\s+al\.?,?\s*\(?\s*$")
_LIFESPAN = re.compile(r"\((?:[^()]*?\b(?:born|b\.|died|d\.)\b[^()]*|[^()]*?\d{3,4}\s*[–-]\s*"
                       r"[^()]*?\d{3,4}[^()]*)\)")
_EVENT_NOUNS = {
    "earthquake", "strike", "treaty", "election", "elections", "war", "battle", "revolution",
    "crisis", "eruption", "flood", "conference", "pact", "agreement", "riot", "riots",
    "uprising", "massacre", "census", "storm", "hurricane", "cyclone", "tsunami",
    "expedition", "campaign", "act", "convention", "coup", "rebellion", "siege", "famine",
    "epidemic", "pandemic", "outbreak", "referendum", "summit", "congress", "council",
    "exhibition", "olympics", "games", "festival", "tour", "fire", "disaster", "accident",
    "explosion", "eclipse", "transit", "invasion", "offensive", "protests", "protest",
    "shooting", "bombing", "attack", "raid", "constitution", "reform", "reforms",
    "settlement", "merger", "crash", "panic", "recession", "depression", "drought",
    "heatwave", "wildfire", "landslide", "season", "cup", "championship", "mission"}
_DATE_CONTEXT = r"(?:\b(?:in|on|during|since|from|until|by|of|year)\s+|(?:{m})\.?\s+(?:\d{{1,2}},?\s+)?|\b\d{{1,2}}\s+(?:{m})\s+)"


def _year_in_name(s, m, doc=None):
    after = s[m.end():]
    before = s[:m.start()]
    nxt = re.match(rf"^\s+(?!(?:{_MONTHS})\b)([A-Z][\w'’\-–]*(?:\s+[A-Z][\w'’\-–]*)*)\s*(\w*)",
                   after)
    prev = re.search(r"(\S+)\s*$", before)
    prev_w = prev.group(1) if prev else ""
    if nxt and (not prev_w or prev_w in ("The", "the", "a", "an", "A", "An") or
                prev_w.endswith(":") or (prev_w[:1].isupper() and prev_w.lower() not in
                                          ("in", "on", "by", "since", "during", "from",
                                           "until", "after", "before", "of", "and", "or",
                                           "around", "circa", "c.", "ca."))):
        if doc is not None:
            tok = next((t for t in doc if t.idx == m.end() + (len(after) - len(after.lstrip()))),
                       None)
            if tok is not None and tok.ent_type_ in ("NORP", "LANGUAGE"):
                return None
        head = (nxt.group(2) or "").lower()
        return "event" if head in _EVENT_NOUNS else "name"
    ofm = re.search(r"(\w+)\s+of\s*$", before)
    if ofm and (ofm.group(1).lower() in _EVENT_NOUNS) and re.search(
            r"\b[A-Z]\w*[\s\-–]+(?:\w+\s+)?" + re.escape(ofm.group(1)) + r"\s+of\s*$", before):
        return "event"
    return None


_YR = r"(?:1[0-9]{3}|20[0-2][0-9])s?"
_RANGE_MOD = (r"(?:the\s+)?(?:(?:c\.|ca\.|circa|around|about|approximately)\s*)?"
              rf"(?:(?:{_MONTHS})\s+)?(?:(?:mid|early|late)[\s\-–]+)?")
_DATE_RANGE = [re.compile(x, re.I) for x in (
    rf"\b{_YR}\s*(?:[–—\-/]|\s(?:to|until|till|through)\s)\s*{_RANGE_MOD}{_YR}\b",
    rf"\b{_YR}[–—\-/]\d{{1,2}}\b(?![\s\-–]*(?:{_MONTHS}))",
    rf"\bbetween\s+{_RANGE_MOD}{_YR}\s+and\s+{_RANGE_MOD}{_YR}\b",
    rf"\bfrom\s+{_RANGE_MOD}{_YR}(?=\s+(?:to|until|till|through)\b)")]


def find_date(s, lead="", doc=None):
    best, rejected = None, []
    ranges = [(r.start(), r.end()) for rx in _DATE_RANGE for r in rx.finditer(s)]
    for m in re.finditer(YEAR_RE, s, re.I):
        y, a, b = m.group(0), m.start(), m.end()
        numeric = bool(re.fullmatch(r"\d{4}s?", y))
        if numeric and any(ra <= a and b <= rb for ra, rb in ranges) and not any(
                p.start() <= a < p.end() and re.search(r"[A-Z][\w.'’\-]*\s*$", s[:p.start()])
                for p in _LIFESPAN.finditer(s)):
            rejected.append([y, "range_out_of_scope"]); continue
        if numeric:
            if _UNIT_AFTER_YEAR.match(s[b:]):
                rejected.append([y, "measurement"]); continue
            if _SCI_BEFORE.search(s[max(0, a - 6):a]) or re.match(r"^\s*[×x]\s*10", s[b:]):
                rejected.append([y, "scientific_notation"]); continue
            if _ID_BEFORE.search(s[max(0, a - 1):a]) or _ID_AFTER.match(s[b:]):
                rejected.append([y, "identifier"]); continue
            if _CITATION_BEFORE.search(s[max(0, a - 12):a]):
                rejected.append([y, "citation"]); continue
        rank = 0
        if numeric:
            kind = _year_in_name(s, m, doc)
            if kind == "name":
                rejected.append([y, "year_in_name"]); continue
            if kind == "event":
                yy = re.escape(y)
                ctx = re.compile(_DATE_CONTEXT.format(m=_MONTHS) + yy + r"\b")
                rest = s[:a] + " " * len(y) + s[b:]
                if not (ctx.search(rest) or ctx.search(lead or "")):
                    rejected.append([y, "event_name_year_unconfirmed"]); continue
                rank = 2
            elif any(p.start() < a < p.end() for p in _LIFESPAN.finditer(s)):
                rank = 1
        if best is None or rank < best[0]:
            best = (rank, y, a, b)
        if rank == 0:
            break
    return (None if best is None else best[1:]), rejected


def _cue_predicate(doc, m):
    span = doc.char_span(m.start(), m.end(), alignment_mode="expand")
    if span is None or not len(span):
        return None
    cue = re.sub(r"\s+", " ", m.group(0).strip().lower())
    if cue.startswith(("named ", "attributed ", "credited ")):
        return span[0]
    by = span[-1]
    for t in reversed(doc[max(by.sent.start, by.i - 7):by.i]):
        if t.pos_ in ("VERB", "AUX") and t.tag_ != "VBN":
            break
        if t.pos_ == "NOUN" and (_lemma(t) in _WORK_NOUNS or t.lower_ in _WORK_NOUNS):
            if by.head.pos_ not in ("VERB", "AUX") and by.head.tag_ != "VBN":
                return t
            break
    h = by.head
    for _ in range(4):
        if h.pos_ in ("VERB", "AUX") or h.tag_ == "VBN":
            if _lemma(h) in _CREATE_VERBS:
                return h
            if h.tag_ == "VBG" and h.dep_ in ("advcl", "xcomp", "pcomp", "acl") \
                    and h.head is not h:
                h = h.head
                continue
            return None
        if h.pos_ in ("NOUN", "PROPN"):
            if _lemma(h) in _WORK_NOUNS or h.lower_ in _WORK_NOUNS:
                return h
            if h.dep_ == "pobj" and h.head.dep_ == "prep" and h.head.head is not h.head:
                h = h.head.head
                continue
            return None
        return None
    return None


def _refine_agent(doc, s, a, b, floor):
    span = doc.char_span(a, b, alignment_mode="expand")
    if span is None or not len(span):
        return None
    start, end = span.start_char, span.end_char
    for e in doc.ents:
        if e.label_ in ("PERSON", "ORG") and e.start_char < end and e.end_char > start \
                and e.start_char >= floor:
            start, end = min(start, e.start_char), max(end, e.end_char)
    for e in doc.ents:
        if e.label_ == "PERSON" and start <= e.start_char and e.end_char < end \
                and re.match(r" of (?:the )?[A-Z]", doc.text[e.end_char:end]):
            end = e.end_char
            break
    toks = [t for t in doc if start <= t.idx < end]
    while len(toks) > 1 and (toks[0].ent_type_ == "NORP" or toks[0].text in _ROLE_WORDS
                             or toks[0].lower_ in _DETERMINERS
                             or toks[0].text in _HONORIFICS or toks[0].text == "."):
        toks = toks[1:]
    if not toks:
        return None
    start = toks[0].idx
    text = s[start:end]
    text = re.split(r"\s*\(", text)[0].rstrip(_TRAIL + " ")
    if not text or not text[:1].isupper():
        return None
    head = [t for t in toks if t.idx < start + len(text)]
    if head and all(t.ent_type_ in _NOT_AGENT_ENTS for t in head):
        return None
    if any(t.lower_ in _PERIOD_WORDS for t in doc[toks[0].i:toks[0].i + 6]):
        return None
    return text, start, start + len(text)


def attribution_detail(s, topic=None, doc=None):
    rejected = []
    for m in CUE_RE.finditer(s):
        cue = m.group(0).strip()
        if NOT_AGENT_RE.search(s[max(0, m.start() - 30):m.end()]):
            rejected.append([cue, "not_agent_verb"]); continue
        if doc is None:
            doc = nlp()(s)
        pred = _cue_predicate(doc, m)
        if pred is None:
            rejected.append([cue, "relation_not_whitelisted"]); continue
        name = _read_agent(s, m.end())
        if name is None:
            rejected.append([cue, "no_name"]); continue
        ref = _refine_agent(doc, s, name[1], name[2], m.end())
        if ref is None:
            rejected.append([cue, "not_an_agent"]); continue
        if cue.lower().startswith(("attributed", "credited")) and not any(
                t.ent_type_ in ("PERSON", "ORG") for t in doc if ref[1] <= t.idx < ref[2]):
            rejected.append([cue, "not_an_agent"]); continue
        if topic is not None and _other_entity(_subject(pred), topic):
            rejected.append([cue, "subject_other_entity"]); continue
        return ref, rejected
    return None, rejected


def find_attribution(s, topic=None, doc=None):
    ref, _ = attribution_detail(s, topic, doc)
    return ref[0] if ref else None


_NAME_STOP = {
    "the", "a", "an", "it", "its", "this", "that", "these", "those", "they", "their",
    "he", "she", "his", "her", "there", "then", "thus", "however", "although", "while",
    "compared", "several", "many", "most", "some", "both", "each", "other", "another",
    "in", "on", "at", "by", "for", "from", "with", "after", "before", "during", "since",
    "because", "unlike", "like", "as", "when", "where", "if", "originally", "later",
    "today", "currently", "historically", "subsequently", "according", "based", "due",
    "despite", "besides", "one", "two", "three", "first", "second", "such",
}


def clean_names(names):
    out = []
    for n in names:
        toks = n.split()
        while toks and toks[0].lower() in _NAME_STOP:
            toks = toks[1:]
        cand = " ".join(toks)
        if len(cand) > 2 and cand.lower() not in _NAME_STOP and cand not in out:
            out.append(cand)
    return out


def lead_and_revid(pageid):
    params = {"action": "query", "format": "json", "pageids": str(pageid),
              "prop": "extracts|info", "exintro": "1", "explaintext": "1"}
    d, err = get(API + "?" + urllib.parse.urlencode(params))
    if err:
        return "", None, err
    pages = d.get("query", {}).get("pages", {})
    pg = next(iter(pages.values()), {})
    return pg.get("extract", "") or "", pg.get("lastrevid"), None


def current_revids(pageids):
    out, ids = {}, list(pageids)
    for i in range(0, len(ids), 50):
        params = {"action": "query", "format": "json", "prop": "info",
                  "pageids": "|".join(map(str, ids[i:i + 50]))}
        d, err = get(API + "?" + urllib.parse.urlencode(params))
        if err:
            return None, err
        for pg in d.get("query", {}).get("pages", {}).values():
            if "pageid" in pg:
                out[pg["pageid"]] = pg.get("lastrevid")
    return out, None


_ABBR = (r"No|Nos|Op|vs|v|St|Ste|Mt|Dr|Prof|Mr|Mrs|Ms|Jr|Sr|cf|al|ca|c|approx|Fig|Figs|"
         r"Vol|Ch|pp|p|ed|eds|trans|Inc|Ltd|Co|Corp|Univ|Dept|Gen|Col|Rev|Sgt|Capt|Lt|"
         r"Hon|Rt|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec|etc|a\.m|p\.m")
_PROTECT = re.compile(rf"(\b(?:{_ABBR})|\b[A-Z])\.(?=\s)")
_DOT = "\x00"

OPENS_DEPENDENT = re.compile(
    r"^(?:However|Nevertheless|Nonetheless|Therefore|Thus|Hence|Moreover|Furthermore|"
    r"In addition|Additionally|Also|Instead|Conversely|Meanwhile|Similarly|Consequently|"
    r"As a result|For example|For instance|In contrast|On the other hand|Indeed|Yet|But|"
    r"And|Or|So|Then)\b", re.I)


def split_sentences(text):
    out = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        masked = _PROTECT.sub(lambda m: m.group(1) + _DOT, line)
        for part in re.split(r"(?<=[.!?])\s+", masked):
            out.append(part.replace(_DOT, "."))
    return out


def usable_sentence(s):
    if "\n" in s:
        return False
    if s.count("(") != s.count(")") or s.count("[") != s.count("]"):
        return False
    if not s[:1].isupper() and not s[:1].isdigit():
        return False
    if OPENS_DEPENDENT.match(s):
        return False
    if re.search(r"\[\d+\]|\(see |\{\{", s):
        return False
    if not re.search(r"[.!?][\"”’)\]]*$", s):
        return False
    return True


def extract_facts(extract, title=""):
    facts = []
    topic = topic_terms(title, extract) if title else None
    for sent in split_sentences(extract):
        s = sent.strip()
        w = len(s.split())
        if w < MIN_WORDS or w > MAX_WORDS:
            continue
        if not usable_sentence(s):
            continue
        doc = nlp()(s)
        year, date_rejected = find_date(s, extract, doc)
        person, attribution_rejected = attribution_detail(s, topic, doc)
        prop, prop_rejected = find_property(s, topic, doc)
        anchors = [k for k, v in (("date", year), ("attribution", person),
                                  ("property", prop)) if v]
        if not anchors:
            continue
        facts.append({
            "sentence": s, "anchor_types": anchors,
            "year": year[0] if year else None,
            "year_span": list(year[1:]) if year else None,
            "attribution": person[0] if person else None,
            "attribution_span": list(person[1:]) if person else None,
            "property_cue": prop["cue"] if prop else None,
            "property_span": prop["span"] if prop else None,
            "property_match": prop["match"] if prop else None,
            "property_conversion": prop["conversion"] if prop else None,
            "property_subtype": prop["subtype"] if prop else None,
            "date_rejected": date_rejected,
            "attribution_rejected": attribution_rejected,
            "property_rejected": prop_rejected,
            "names": clean_names(m.group(0) for m in re.finditer(NAMES_RE, s)),
        })
    return facts


def load_cache(path):
    cache = {}
    if path.exists():
        for line in open(path, encoding="utf-8"):
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            cache[r["pageid"]] = r
    return cache


def git_state():
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=_HERE, capture_output=True,
                                text=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", "."], cwd=_HERE,
                                    capture_output=True, text=True, check=True).stdout.strip())
        return commit, dirty
    except (OSError, subprocess.CalledProcessError):
        return None, None


def atomic_write_text(path, text):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser()
    here = Path(__file__).resolve().parent
    ap.add_argument("--strata", default=str(here / "data" / "phase1c_strata.jsonl"))
    ap.add_argument("--out", default=str(here / "data" / "phase1d_facts.jsonl"))
    ap.add_argument("--candidates-out",
                    default=str(here / "data" / "phase1d_candidates.jsonl"))
    ap.add_argument("--reserve-factor", type=float, default=None,
                    help="override RESERVE_FACTORS with one factor for every anchor type. "
                         "Default (A5): date 1.5, attribution 1.5, property 2.0, i.e. "
                         "ceil(5 x factor) = 8 / 8 / 10 per cell. Phase 2 will "
                         "reject some pairs and phase 3 will find some facts the model "
                         "does not know; without a reserve those losses come straight out "
                         "of the cell balance. The final benchmark must NOT be re-selected "
                         "on phase 3 results, or it becomes specific to the tested model")
    ap.add_argument("--limit-per-stratum", type=int, default=0,
                    help="override the quota, for smoke tests. Requires --out")
    ap.add_argument("--exclude-cache", action="append", default=[], metavar="CACHE",
                    help="skip every pageid in this lead cache (repeatable). For the "
                         "independent validation pilot: the development caches are excluded "
                         "so no article seen in development is drawn (PROTOCOL_1D.md s.4)")
    ap.add_argument("--rate-api", type=float, default=0,
                    help="requests per second to api.php. 0 keeps ratelimit.py's default "
                         "of 1.0/s")
    args = ap.parse_args()
    if args.reserve_factor is not None and args.reserve_factor < 1:
        sys.exit("--reserve-factor must be >= 1")
    reserve = ({a: args.reserve_factor for a in ANCHOR_TYPES}
               if args.reserve_factor is not None else dict(RESERVE_FACTORS))
    nlp_info = nlp_versions()
    print(f"nlp: {nlp_info}", flush=True)
    excluded, excluded_files = set(), []
    for x in args.exclude_cache:
        xp = Path(x)
        if not xp.exists():
            sys.exit(f"--exclude-cache: {xp} not found")
        ids = set(load_cache(xp))
        excluded |= ids
        excluded_files.append({"file": xp.name, "sha256": hashlib.sha256(xp.read_bytes())
                               .hexdigest(), "pageids": len(ids)})
    if excluded:
        print(f"excluding {len(excluded)} pageids from {len(excluded_files)} cache(s)",
              flush=True)
    rates = configure(api=args.rate_api or None)
    print(f"rate limits: {rates}", flush=True)
    if args.limit_per_stratum and args.out == str(here / "data" / "phase1d_facts.jsonl"):
        sys.exit("--limit-per-stratum writes test data; pass --out to a separate file so a "
                 "real run's output cannot be overwritten")

    strata_path = Path(args.strata)
    rows = [json.loads(l) for l in open(strata_path, encoding="utf-8")]
    ids = [r["pageid"] for r in rows]
    if len(ids) != len(set(ids)):
        dup = [k for k, v in Counter(ids).items() if v > 1]
        sys.exit(f"duplicate pageids in {strata_path.name}: {len(dup)}, e.g. "
                 f"{dup[:5]}. One article must not be able to supply two items.")
    missing = [k for k in ("target_quota", "anchor_quota", "stratum", "rank")
               if rows and k not in rows[0]]
    if missing:
        sys.exit(f"{strata_path.name} is from an older phase 1C: missing {missing}")
    c_meta_path = Path(str(strata_path).replace(".jsonl", ".meta.json"))
    if not c_meta_path.exists():
        sys.exit(f"refusing: {c_meta_path.name} not found")
    c_meta = json.loads(c_meta_path.read_text())
    if c_meta.get("output_sha256") != hashlib.sha256(strata_path.read_bytes()).hexdigest():
        sys.exit(f"refusing: {strata_path.name} does not match the hash in "
                 f"{c_meta_path.name}. Re-run phase 1C.")
    all_strata = set(c_meta["cells"])
    by_stratum = defaultdict(list)
    for r in rows:
        by_stratum[r["stratum"]].append(r)
    for v in by_stratum.values():
        v.sort(key=lambda x: x["rank"])

    out_path = Path(args.out)
    cand_path = Path(args.candidates_out)
    leads_path = Path(str(out_path).replace(".jsonl", ".leads.jsonl"))
    cache_path = Path(str(out_path).replace(".jsonl", ".cache.jsonl"))
    for p_ in (out_path, cand_path, leads_path, cache_path):
        p_.parent.mkdir(parents=True, exist_ok=True)

    cache = load_cache(cache_path)
    if cache:
        print(f"resuming: {len(cache)} leads cached", flush=True)
    cache_fh = open(cache_path, "a", encoding="utf-8")

    promoted, candidates, leads, stats = [], [], {}, {}
    read_pageids = set()
    counters = Counter()

    def fetch(rec):
        extract, revid, err = lead_and_revid(rec["pageid"])
        if err:
            return err
        hit = {"pageid": rec["pageid"], "title": rec["title"], "revision_id": revid,
               "lead": extract, "source": LEAD_SOURCE,
               "extracted_utc": datetime.now(timezone.utc).isoformat(),
               "revid_verified": False}
        cache_fh.write(json.dumps(hit, ensure_ascii=False) + "\n")
        cache_fh.flush()
        cache[rec["pageid"]] = hit
        counters["fetched"] += 1
        return None

    def walk(stratum, bucket, targets, quota):
        remaining = dict(targets)
        drop, taken, cands, cell_leads, used = Counter(), [], [], {}, []
        skipped = 0
        for rec in bucket:
            if len(taken) >= quota:
                break
            if rec["pageid"] in excluded:
                skipped += 1
                continue
            if rec["pageid"] not in cache:
                err = fetch(rec)
                if err:
                    return None, (rec["rank"], rec["title"], err)
            hit = cache[rec["pageid"]]
            used.append(rec["pageid"])
            extract, revid = hit["lead"], hit["revision_id"]
            if not extract.strip():
                drop["no_lead"] += 1
                continue
            facts = extract_facts(extract, rec["title"])
            if not facts:
                drop["no_anchor"] += 1
                continue
            cell_leads[rec["pageid"]] = hit
            for f in facts:
                cands.append({"pageid": rec["pageid"], "title": rec["title"],
                              "stratum": stratum, "rank": rec["rank"],
                              "lastrevid_at_extraction": revid,
                              "extracted_utc": hit["extracted_utc"], **f})
            eligible = [f for f in facts
                        if any(remaining.get(a, 0) > 0 for a in f["anchor_types"])]
            if not eligible:
                drop["anchor_quota_full"] += 1
                continue
            best = max(eligible,
                       key=lambda f: max(remaining.get(a, 0) for a in f["anchor_types"]))
            use = max(best["anchor_types"], key=lambda a: remaining.get(a, 0))
            remaining[use] -= 1
            taken.append({
                **{k: rec[k] for k in ("pageid", "title", "primary_domain", "domains",
                                       "macro_domain", "primary_source_category",
                                       "popularity_bin", "pv_status",
                                       "popularity_primary", "log10_popularity_primary",
                                       "popularity_months", "popularity_window",
                                       "creation_date", "post_cutoff_article_creation",
                                       "mean_annual_pageviews", "median_monthly_pageviews",
                                       "annual_pageviews_1y", "stratum", "rank",
                                       "source_categories", "collection_paths")},
                "schema": SCHEMA,
                "lastrevid_at_pool": rec.get("lastrevid"),
                "lastrevid_at_extraction": revid,
                "revid_changed_since_pool": rec.get("lastrevid") != revid,
                "revid_verified": hit.get("revid_verified", False),
                "promoted_anchor": use,
                "anchor_subtype": best["property_subtype"] if use == "property" else None,
                "anchor_target": best[ANCHOR_FIELD[use]],
                "anchor_span": best[SPAN_FIELD[use]],
                "anchor_conversion": best["property_conversion"] if use == "property" else None,
                "n_candidate_facts": len(facts),
                "fact": best,
            })
        return {"taken": taken, "drop": drop, "walked": len(used), "cands": cands,
                "leads": cell_leads, "used": used, "skipped_excluded": skipped}, None

    def verify(pageids):
        todo = [p for p in pageids if not cache[p].get("revid_verified")
                and cache[p]["revision_id"] is not None]
        if not todo:
            return [], None
        now, err = current_revids(todo)
        if err:
            return None, err
        stale, ts = [], datetime.now(timezone.utc).isoformat()
        for p in todo:
            if now.get(p) == cache[p]["revision_id"]:
                cache[p] = dict(cache[p], revid_verified=True, verified_utc=ts)
                cache_fh.write(json.dumps(cache[p], ensure_ascii=False) + "\n")
            else:
                stale.append(p)
                del cache[p]
        cache_fh.flush()
        return stale, None

    aborted = None
    for stratum in sorted(all_strata | set(by_stratum)):
        bucket = by_stratum.get(stratum, [])
        if not bucket:
            stats[stratum] = {"quota": None, "filled": 0, "shortfall": None,
                              "articles_walked": 0, "articles_available": 0,
                              "attrition": {}, "attrition_rate": None,
                              "anchor_mix": {}, "anchor_targets": None,
                              "note": "no candidates in 1C -- cell is empty"}
            continue
        if args.limit_per_stratum:
            targets = {a: args.limit_per_stratum for a in ANCHOR_TYPES}
            quota = sum(targets.values())
        else:
            targets = {a: math.ceil(n * reserve[a])
                       for a, n in bucket[0]["anchor_quota"].items()}
            quota = sum(targets.values())
        for _ in range(MAX_VERIFY_ROUNDS):
            res, fail = walk(stratum, bucket, targets, quota)
            if fail:
                aborted = (stratum, *fail)
                break
            stale, err = verify(res["used"])
            if err:
                aborted = (stratum, "-", "revision check", err)
                break
            counters["stale_refetched"] += len(stale)
            read_pageids.update(res["used"])
            if not stale:
                break
        else:
            aborted = (stratum, "-", "revision check",
                       f"articles still changing after {MAX_VERIFY_ROUNDS} rounds")
        if aborted:
            break
        for t in res["taken"]:
            t["revid_verified"] = cache[t["pageid"]].get("revid_verified", False)
        taken, drop, walked = res["taken"], res["drop"], res["walked"]
        promoted += taken
        candidates += res["cands"]
        leads.update(res["leads"])
        stats[stratum] = {
            "quota": quota, "filled": len(taken), "shortfall": max(0, quota - len(taken)),
            "articles_walked": walked, "articles_available": len(bucket),
            "skipped_excluded": res["skipped_excluded"],
            "attrition": dict(drop),
            "attrition_rate": round(sum(drop.values()) / walked, 3) if walked else None,
            "anchor_mix": dict(Counter(t["promoted_anchor"] for t in taken)),
            "property_subtype_mix": dict(Counter(t["anchor_subtype"] for t in taken
                                                 if t["anchor_subtype"])),
            "anchor_targets": targets,
        }
        print(f"  {stratum:<30} {len(taken):>3}/{quota}  walked {walked:>4}  "
              f"mix {stats[stratum]['anchor_mix']}  {brief()}", flush=True)
    fetched_now = counters["fetched"]
    cache_fh.close()

    if aborted:
        stratum, rank, title, err = aborted
        sys.exit(f"\nstopped: fetching rank {rank} of {stratum} ({title!r}) failed: {err}. "
                 f"{len(cache)} leads are cached ({fetched_now} this run); nothing else "
                 "was written. Re-run to resume.")

    if read_pageids & excluded:
        sys.exit(f"refusing: {len(read_pageids & excluded)} articles read in this run are in "
                 "an excluded cache, so the sample is not independent of development")
    git_info = git_state()
    atomic_write_text(out_path, "".join(json.dumps(r, ensure_ascii=False) + "\n"
                                        for r in promoted))
    atomic_write_text(cand_path, "".join(json.dumps(r, ensure_ascii=False) + "\n"
                                         for r in candidates))
    atomic_write_text(leads_path, "".join(json.dumps(r, ensure_ascii=False) + "\n"
                                          for r in leads.values()))

    dom_mix = defaultdict(lambda: defaultdict(Counter))
    for r in promoted:
        dom_mix[r["primary_domain"]][r["popularity_bin"]][r["promoted_anchor"]] += 1
    imbalance = {}
    for d, bins in dom_mix.items():
        shares = [{t: c[t] / sum(c.values()) for t in ANCHOR_TYPES}
                  for c in bins.values() if sum(c.values())]
        if len(shares) >= 2:
            imbalance[d] = {t: round(max(x[t] for x in shares) - min(x[t] for x in shares), 3)
                            for t in ANCHOR_TYPES}

    tot_short = sum(v["shortfall"] or 0 for v in stats.values())
    n_empty = sum(1 for v in stats.values() if v.get("note"))
    meta = {"phase": "1d", "schema": SCHEMA, "strata_file": strata_path.name,
            "strata_sha256": c_meta["output_sha256"],
            "extractor_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "lead_source": LEAD_SOURCE,
            "nlp": nlp_info,
            "excluded_caches": excluded_files,
            "excluded_overlap": len(read_pageids & excluded),
            "read_pageids_sha256": hashlib.sha256(
                "".join(f"{p}\n" for p in sorted(read_pageids)).encode()).hexdigest(),
            "git_commit": git_info[0], "git_dirty": git_info[1],
            "promoted_pageids_sha256": hashlib.sha256(
                "".join(f"{p}\n" for p in sorted(r["pageid"] for r in promoted)).encode()
            ).hexdigest(),
            "stale_leads_refetched": counters["stale_refetched"],
            "promoted_revid_unverified": sum(1 for r in promoted if not r["revid_verified"]),
            "reserve_factors": reserve,
            "limit_per_stratum": args.limit_per_stratum or None,
            "output_sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
            "http": http_stats(), "rate_limits": rates,
            "leads_cached": len(cache), "leads_fetched_this_run": fetched_now,
            "n_promoted": len(promoted), "n_articles_with_candidates": len(leads),
            "n_candidate_facts": len(candidates),
            "max_facts_per_article": 1,
            "revid_changed_since_pool": sum(1 for r in promoted
                                            if r["revid_changed_since_pool"]),
            "anchor_mix_total": dict(Counter(r["promoted_anchor"] for r in promoted)),
            "property_subtype_total": dict(Counter(r["anchor_subtype"] for r in promoted
                                                   if r["anchor_subtype"])),
            "per_stratum": stats,
            "n_strata_empty_in_1c": n_empty,
            "total_shortfall": tot_short,
            "anchor_mix_spread_across_bins_by_domain": imbalance,
            "note": ("Anchors are three KINDS of factual knowledge (numerical, relational, "
                     "semantic), not a quality ranking. Each cell is walked in 1C rank "
                     "order; an article is promoted only while one of its anchor types has "
                     "quota left, so the realised mix can miss the target only by "
                     "shortfall. `anchor_mix_spread_across_bins_by_domain` is the number "
                     "to watch, since an anchor gap between bins would confound a "
                     "popularity effect. Every extracted fact is in the candidates file; "
                     "one per article is promoted. Outputs are rebuilt from the lead cache "
                     "on every run.")}
    atomic_write_text(Path(str(out_path).replace(".jsonl", ".meta.json")),
                      json.dumps(meta, indent=2, ensure_ascii=False))

    n_short = sum(1 for v in stats.values() if v.get("shortfall"))
    print(f"\npromoted {len(promoted)} items from {len(leads)} articles with candidates "
          f"({fetched_now} leads fetched this run, {len(cache)} cached)")
    print(f"anchor mix: {meta['anchor_mix_total']}  property subtypes: "
          f"{meta['property_subtype_total']}")
    print(f"shortfall: {tot_short} items across {n_short} cells; {n_empty} cells empty in 1C")
    print(f"revid changed since pool: {meta['revid_changed_since_pool']}")
    if imbalance:
        worst = sorted(imbalance.items(), key=lambda kv: -max(kv[1].values()))[:5]
        print("\nlargest anchor-mix spreads across popularity bins:")
        for d, g in worst:
            print(f"  {d:<24} {g}")


if __name__ == "__main__":
    main()
