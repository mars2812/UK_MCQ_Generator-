"""Variety: a set must not ask the same thing twice, must test the subject (not the curriculum), and must spread a broad topic.

Same question, different words ("Why do scientists use microscopes?" / "Why is a microscope essential for studying cells?") is found in
two ways: shared content words in the question AND in its answer (always available), and closeness of meaning with the sentence
embedding model when it is installed (the hashing fallback only sees shared words, so it is not used for this). Two questions with
different numbers are never repeats: 6 and 8 -> 10 is a different question from 9 and 12 -> 15."""
from __future__ import annotations
import re
from .db import norm_text, topic_tokens

# words that say nothing about WHAT is asked
_FILLER = {"which", "follow", "best", "statement", "describ", "explain", "main", "primari", "role", "function", "true", "correct", "accur",
           "year", "student", "pupil", "learner", "studi", "taught", "human", "process", "type", "part", "mean", "term", "use", "why",
           "what", "how", "does", "do", "is", "are", "the", "of", "a", "an", "in", "to", "and", "for", "with", "that", "it", "its"}


_FILLER |= {"primary", "describe", "describes", "explains", "accurate", "accurately", "where", "between", "into", "occur", "occurs",
            "structure", "site", "located", "following", "statement", "students", "pupils", "function", "functions", "role", "roles", "used"}
_FILLER |= {t for w in list(_FILLER) for t in topic_tokens(w)}      # the same words after the shortening topic_tokens applies


def _words(s: str) -> set[str]:
    """Content words as roots (first 6 letters), so digestive / digestion and absorbed / absorbs match."""
    return {t[:6] for t in topic_tokens(s) if t not in _FILLER and not t.isdigit() and len(t) > 2 and t not in ("they", "then", "can", "dur", "during")}


def _num_set(text: str) -> set[str]:
    """The numbers a question is about ("Year 9", "KS3" and "Key Stage 3" are not)."""
    return set(re.findall(r"\d+", re.sub(r"\b(year|ks|key stage)\s*\d+", " ", text or "", flags=re.I)))


def same_question(stem_a: str, ans_a: str, stem_b: str, ans_b: str) -> bool:
    """Same question asked in other words: the numbers match, and both the question and its answer share most of their content words."""
    if _num_set(stem_a + " " + ans_a) != _num_set(stem_b + " " + ans_b): return False
    sa, sb, aa, ab = _words(stem_a), _words(stem_b), _words(ans_a), _words(ans_b)
    if not sa or not sb: return False
    stem_ov = len(sa & sb) / min(len(sa), len(sb))
    if norm_text(ans_a) == norm_text(ans_b) and stem_ov >= 0.5: return True
    if not aa or not ab: return stem_ov >= 0.8
    ans_j = len(aa & ab) / len(aa | ab)
    ca, cb = sa | aa, sb | ab                                    # the question and its answer together
    whole = len(ca & cb) / min(len(ca), len(cb))
    return (stem_ov >= 0.5 and ans_j >= 0.5) or (stem_ov >= 0.75 and ans_j >= 0.3) or (stem_ov >= 0.5 and whole >= 0.7 and len(aa & ab) >= 3)


SEMANTIC_THRESHOLD = 0.86            # sentence-transformers/all-MiniLM-L6-v2 cosine on "question || answer"


def find_repeats(items: list[tuple[str, str]], earlier: list[tuple[str, str]] = (), db=None) -> list[int]:
    """Indexes of `items` (stem, answer) that repeat an earlier item or an item of `earlier` (for example another level).
    The first of two repeats is kept. Uses meaning as well as words when the embedding model is installed."""
    vecs = None
    if db is not None and items:
        try:
            from . import rag
            if rag.get_embedder().name != "hash":
                texts = [f"{s} || {a}" for s, a in list(earlier) + list(items)]
                vecs, _ = rag.embed_cached(db, texts)
        except Exception:
            vecs = None
    kept: list[int] = list(range(len(earlier)))        # positions in all = earlier + items
    allp = list(earlier) + list(items); out = []
    for i in range(len(items)):
        p = len(earlier) + i; s, a = allp[p]
        dup = False
        for q in kept:
            s2, a2 = allp[q]
            if same_question(s, a, s2, a2): dup = True; break
            if vecs is not None and _num_set(s + " " + a) == _num_set(s2 + " " + a2) \
                    and float(vecs[p] @ vecs[q]) >= SEMANTIC_THRESHOLD: dup = True; break
        if dup: out.append(i)
        else: kept.append(p)
    return out


# ---------------------------------------------------------------- questions about the curriculum instead of the subject
_META = re.compile(
    r"\b(taught|curriculum|programme of study|key stage \d|syllabus|exam board)\b"
    r"|\b(why|what|how) (do|does|should|are|is|will) (year \d+ |ks\d )?(students|pupils|learners)\b"
    r"|\bmain (purpose|reason|aim) of (studying|learning)\b"
    r"|\bintroduced in year \d+"
    r"|\b(year \d+|ks\d) (students|pupils|learners)\b"
    r"|\bin year \d+ (biology|chemistry|physics|science|maths|mathematics|history|geography|english)\b", re.I)


def about_the_curriculum(stem: str) -> bool:
    """'What is the main purpose of studying biology at Key Stage 3?' tests nothing a pupil can learn: drop it."""
    return bool(_META.search(stem or ""))


# ---------------------------------------------------------------- a broad topic ("Biology", "Science", "") is spread over sub-topics
_KS3_SCIENCE = {
    "biology": ["Cells and organisation", "Skeletal and muscular systems", "Nutrition and digestion", "Gas exchange and breathing",
                "Reproduction", "Photosynthesis", "Cellular respiration", "Ecosystems and food webs", "Inheritance, variation and evolution"],
    "chemistry": ["Particles and states of matter", "Atoms, elements and compounds", "Pure and impure substances", "Chemical reactions",
                  "Acids and alkalis", "The periodic table", "Materials", "Earth and atmosphere"],
    "physics": ["Energy", "Motion and forces", "Sound waves", "Light waves", "Electricity and electromagnetism", "Pressure and density", "Space physics"],
}


def subtopics(subject: str, key_stage: str, topic: str) -> list[str]:
    """Sub-topics to spread questions over when the topic is a whole subject. [] when the topic is already specific."""
    from . import curriculum as cur
    t = norm_text(topic)
    if t in ("biology", "chemistry", "physics") and key_stage in ("KS1", "KS2", "KS3") and subject == "Science":
        return _KS3_SCIENCE[t] if key_stage == "KS3" else []
    broad = {"", norm_text(subject), "all", "general", "everything", "mixed", "whole subject", "revision", "all topics"}
    if t in broad or (t in ("biology", "chemistry", "physics") and norm_text(subject) == t):
        return cur.topics_for(subject, key_stage)
    return []


# ---------------------------------------------------------------- evidence that only says what to teach
_CURRICULUM_PROSE = re.compile(r"pupils should be (taught|able)|programme of study|statutory|attainment target|subject content|"
                               r"pupils should|key stage \d|non-statutory|national curriculum", re.I)


def curriculum_prose(text: str) -> bool:
    """A passage from a curriculum document: it says what to teach, not the facts a question needs."""
    return len(_CURRICULUM_PROSE.findall(text or "")) >= 1


def longest_answer_cue(options: list[str]) -> bool:
    """The correct option (options[0]) is much longer than every other option: test-wise pupils pick the longest."""
    lens = [len(o.strip()) for o in options]
    return len(lens) == 4 and lens[0] >= 40 and lens[0] > 1.5 * max(lens[1:])


# ---------------------------------------------------------------- British spelling for pupils in England
_US_UK = {"esophagus": "oesophagus", "esophageal": "oesophageal", "estrogen": "oestrogen", "hemoglobin": "haemoglobin", "anemia": "anaemia",
          "leukemia": "leukaemia", "diarrhea": "diarrhoea", "edema": "oedema", "ameba": "amoeba", "amebas": "amoebas", "anesthetic": "anaesthetic",
          "hemophilia": "haemophilia", "hemorrhage": "haemorrhage", "pediatric": "paediatric", "orthopedic": "orthopaedic", "cesium": "caesium",
          "aluminum": "aluminium", "color": "colour", "colors": "colours", "colored": "coloured", "colorless": "colourless", "vapor": "vapour",
          "vapors": "vapours", "behavior": "behaviour", "behaviors": "behaviours", "favor": "favour", "favorable": "favourable", "flavor": "flavour",
          "odor": "odour", "odorless": "odourless", "tumor": "tumour", "tumors": "tumours", "humor": "humour", "neighbor": "neighbour",
          "neighbors": "neighbours", "labor": "labour", "harbor": "harbour", "honor": "honour", "rumor": "rumour", "mold": "mould", "molds": "moulds",
          "molt": "moult", "plow": "plough", "gray": "grey", "fiber": "fibre", "fibers": "fibres", "center": "centre", "centers": "centres",
          "centimeter": "centimetre", "centimeters": "centimetres", "millimeter": "millimetre", "millimeters": "millimetres", "kilometer": "kilometre",
          "kilometers": "kilometres", "liter": "litre", "liters": "litres", "milliliter": "millilitre", "milliliters": "millilitres", "theater": "theatre",
          "defense": "defence", "offense": "offence", "catalog": "catalogue", "analog": "analogue", "dialog": "dialogue", "artifact": "artefact",
          "fertilize": "fertilise", "fertilized": "fertilised", "fertilization": "fertilisation", "fertilizer": "fertiliser",
          "fertilizers": "fertilisers", "organize": "organise", "organized": "organised", "organization": "organisation", "organizations": "organisations",
          "recognize": "recognise", "recognized": "recognised", "analyze": "analyse", "analyzed": "analysed", "analyzing": "analysing",
          "metabolize": "metabolise", "metabolized": "metabolised", "sterilize": "sterilise", "sterilized": "sterilised", "ionize": "ionise",
          "ionized": "ionised", "ionizing": "ionising", "ionization": "ionisation", "vaporize": "vaporise", "crystallize": "crystallise",
          "neutralize": "neutralise", "neutralized": "neutralised", "neutralization": "neutralisation", "polarized": "polarised",
          "specialized": "specialised", "specialization": "specialisation", "minimize": "minimise", "maximize": "maximise", "summarize": "summarise",
          "categorize": "categorise", "characterize": "characterise", "characterized": "characterised", "visualize": "visualise", "realize": "realise",
          "utilize": "utilise", "civilization": "civilisation", "colonization": "colonisation", "industrialization": "industrialisation",
          "urbanization": "urbanisation", "modernization": "modernisation", 
          "traveled": "travelled", "traveling": "travelling", "labeled": "labelled", "labeling": "labelling", "modeled": "modelled",
          "modeling": "modelling", "canceled": "cancelled", "fueled": "fuelled", "signaling": "signalling", "jewelry": "jewellery",
          "skeptical": "sceptical", "maneuver": "manoeuvre", "pajamas": "pyjamas", "math": "maths"}
_US_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, _US_UK), key=len, reverse=True)) + r")\b", re.I)


def uk_spelling(text: str) -> str:
    """American spellings to British ones, keeping capitals (Esophagus -> Oesophagus). Words with another meaning in British English are left."""
    if not text: return text
    def fix(m):
        w = m.group(0); uk = _US_UK[w.lower()]
        return uk.upper() if w.isupper() and len(w) > 1 else uk[0].upper() + uk[1:] if w[0].isupper() else uk
    return _US_RE.sub(fix, text)


# ---------------------------------------------------------------- content beyond the year group (biology), decided by code
# The AI reviewers often call A-level content "appropriate" for Year 9, so the clearest cases are caught by their words.
# Based on the National Curriculum: KS3 biology (Years 7-9) and GCSE biology (Years 10-11). Checked on the question and its answer only:
# an advanced word in a WRONG option is fine.
_A_LEVEL_BIOLOGY = ["glycolysis", "krebs", "citric acid cycle", "electron transport", "oxidative phosphorylation", "atp synthase", "nadh",
                    "nadph", "fadh", "pyruvate", "link reaction", "cristae", "thylakoid", "stroma", "calvin cycle", "light-dependent",
                    "light dependent", "light-independent", "light independent", "photosystem", "chlorophyll a", "chlorophyll b",
                    "multinucleate", "striated", "sarcomere", "autosomal", "x-linked", "sex-linked", "mitochondrial inheritance",
                    "genetic drift", "gene flow", "allele frequenc", "hardy-weinberg", "trophic cascade", "seminiferous", "epididymis",
                    "cytosol", "codon", "transcription", "translation", "mrna", "trna", "ribosomal rna", "action potential", "myelin",
                    "nephron", "loop of henle", "phospholipid", "glycogenolysis", "gluconeogenesis", "carrying capacity"]
_GCSE_BIOLOGY = ["meiosis", "mitosis", "allele", "genotype", "phenotype", "homozygous", "heterozygous", "punnett", "haploid", "diploid",
                 "luteinising", "follicle-stimulating", "follicle stimulating", "fsh", "lh", "progesterone", "oestrogen", "testosterone",
                 "insulin", "glucagon", "adrenaline", "thyroxine", "atp", "monoclonal", "antibod", "antigen", "pathogen", "vaccination",
                 "transpiration", "xylem", "phloem", "stomata", "guard cell", "osmosis", "active transport", "homeostasis", "negative feedback",
                 "quadrat", "biodiversity index", "stem cell", "differentiation", "genome", "mutation", "selective breeding",
                 "genetic engineering", "vas deferens"]
_BEYOND = {"KS1": _GCSE_BIOLOGY + _A_LEVEL_BIOLOGY, "KS2": _GCSE_BIOLOGY + _A_LEVEL_BIOLOGY, "KS3": _GCSE_BIOLOGY + _A_LEVEL_BIOLOGY,
           "KS4": _A_LEVEL_BIOLOGY}
_BIOLOGY_SUBJECTS = {"science", "biology", "combined science"}


def beyond_level(subject: str, key_stage: str, text: str) -> list[str]:
    """Biology terms in `text` that pupils at this key stage are not taught yet ([] when none, or for other subjects)."""
    if (subject or "").strip().lower() not in _BIOLOGY_SUBJECTS: return []
    t = " " + re.sub(r"[^a-z0-9\- ]+", " ", (text or "").lower()) + " "
    return [w for w in _BEYOND.get(key_stage, []) if re.search(r"(?<![a-z])" + re.escape(w), t)]


def level_note(subject: str, key_stage: str, year_group: str) -> str:
    """Tells the writer which words are beyond this level (questions using them are dropped by code)."""
    if (subject or "").strip().lower() not in _BIOLOGY_SUBJECTS or not _BEYOND.get(key_stage): return ""
    words = ", ".join(w for w in _BEYOND[key_stage] if len(w) > 3)
    return (f"\nLEVEL: pupils in {year_group} have not been taught these yet, so do not use them in a question or its correct answer: {words}."
            + (" At KS3 the menstrual cycle is taught without details of hormones." if key_stage in ("KS1", "KS2", "KS3") else "") + "\n")
