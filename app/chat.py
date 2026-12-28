"""Chat-style request parser. Turns a plain-English message ("10 hard Year 9 science questions on cells for revision") into the form fields.
Pure rules and word lists: it makes NO model call, so using the chat box costs zero tokens. It never guesses silently: anything it
cannot work out is returned in `missing` and the interface asks, with quick-reply buttons."""
from __future__ import annotations
import re
from . import curriculum as cur

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fifteen": 15}
SUBJECT_WORDS = {"maths": "Mathematics", "math": "Mathematics", "mathematics": "Mathematics", "english": "English", "science": "Science", "biology": "Biology", "bio": "Biology",
                 "chemistry": "Chemistry", "chem": "Chemistry", "physics": "Physics", "computing": "Computing", "computer science": "Computing", "history": "History",
                 "geography": "Geography", "geo": "Geography", "re": "Religious Education", "religious education": "Religious Education", "french": "Modern Foreign Languages",
                 "spanish": "Modern Foreign Languages", "german": "Modern Foreign Languages", "languages": "Modern Foreign Languages", "art": "Art and Design", "music": "Music",
                 "economics": "Economics", "psychology": "Psychology", "business": "Business", "further maths": "Further Mathematics", "further mathematics": "Further Mathematics",
                 "d&t": "Design and Technology", "design and technology": "Design and Technology", "pe": "Physical Education", "citizenship": "Citizenship"}
FILLER = {"give", "me", "make", "create", "generate", "write", "please", "can", "you", "i", "want", "need", "would", "like", "some", "a", "an", "the", "of", "for", "to", "mcq", "mcqs",
          "multiple", "choice", "question", "questions", "quiz", "test", "paper", "practice", "set", "on", "about", "covering", "topic", "in", "at", "with", "my", "our", "class",
          "revision", "revise", "homework", "assignment", "easy", "hard", "medium", "difficult", "challenging", "tough", "simple", "basic", "year", "yr", "level", "gcse", "a-level",
          "alevel", "ks1", "ks2", "ks3", "ks4", "and", "uk", "school", "national", "curriculum", "entrance", "exam", "11+", "student", "students", "pupils", "pupil", "from", "this"}

DROP = {"easy", "hard", "medium", "difficult", "challenging", "tough", "simple", "basic", "year", "yr", "gcse", "a-level", "alevel", "level", "ks1", "ks2", "ks3", "ks4", "questions", "question",
        "mcq", "mcqs", "quiz", "test", "revision", "homework", "assignment", "undergraduate", "postgraduate", "masters", "degree", "university", "professional", "certification",
        "beginner", "intermediate", "advanced", "please", "for", "in", "at", "all", "three", "levels", "difficulties", "every", "each"}
MATHS_TOPICS = ("fraction", "decimal", "percentage", "algebra", "equation", "ratio", "proportion", "geometry", "angle", "probability", "multipl", "divis", "place value", "area",
                "perimeter", "factor", "prime", "sequence", "graph", "trigonometry", "calculus", "statistic", "mean", "median")

def _year(t: str):
    m = re.search(r"\b(?:year|yr|y)\s*-?\s*(\d{1,2})\b", t)
    if m and 1 <= int(m[1]) <= 13: return f"Year {int(m[1])}", m.group(0), None
    m = re.search(r"\byear\s+(" + "|".join(WORDS) + r")\b", t)
    if m: return f"Year {WORDS[m[1]]}", m.group(0), None
    if re.search(r"\b11\s*\+|eleven plus\b", t): return "Year 6", "11+", "Year 6 is the usual 11+ year."
    if re.search(r"\ba[\s-]*level|\bas level\b|sixth form", t): return "Year 12", "a level", "A level covers Years 12 and 13; I picked Year 12."
    if re.search(r"\bgcse\b", t): return "Year 10", "gcse", "GCSE covers Years 10 and 11; I picked Year 10."
    for ks, yr in (("ks1", "Year 2"), ("ks2", "Year 5"), ("ks3", "Year 8"), ("ks4", "Year 10")):
        if re.search(r"\b" + ks + r"\b", t): return yr, ks, f"{ks.upper()} covers several years; I picked {yr}."
    return None, None, None

def parse_request(text: str, has_file: bool = False) -> dict:
    raw = " ".join((text or "").split())[:600]; t = raw.lower(); notes: list[str] = []; missing: list[str] = []
    year, ymatch, ynote = _year(t)
    if ynote: notes.append(ynote)
    # number of questions
    n, nmatch = None, None
    m = re.search(r"(?<!year )(?<!yr )(?<!y)(?<!ks)\b(\d{1,2})\s+(?:[a-z0-9+\-]+\s+){0,4}?(?:mcqs?|questions?|qs)\b", t) or re.search(r"\b(?:give me|make|create|generate|write|need|want)\s+(\d{1,2})\b", t)
    if m: n, nmatch = int(m[1]), m.group(0)
    else:
        m = re.search(r"\b(" + "|".join(WORDS) + r")\s+(?:mcqs?|questions?)", t)
        if m: n, nmatch = WORDS[m[1]], m.group(0)
    if n is None: n = 8; notes.append("You did not say how many, so I used 8.")
    elif n < 3 or n > 15: notes.append(f"I can make 3 to 15 at a time, so {n} became {max(3, min(15, n))}."); n = max(3, min(15, n))
    difficulty = "All" if re.search(r"all (?:three )?(?:levels|difficulties)|every level|each level|easy,? medium,? (?:and|&) hard|easy,? medium,? hard|three levels", t) else "Hard" if re.search(r"\b(hard|difficult|challenging|tough|advanced)\b", t) else "Easy" if re.search(r"\b(easy|simple|basic|beginner)\b", t) else "Medium"
    purpose = ("Entrance exam practice" if re.search(r"11\s*\+|entrance|eleven plus|selective", t) else "Assignment or homework" if re.search(r"homework|assignment|coursework", t)
               else "Class quiz" if re.search(r"\bclass\b|\bquiz\b|\bstarter\b", t) else "Revision")
    # subject: longest phrase first
    subject = None; smatch = ""
    for w in sorted(SUBJECT_WORDS, key=len, reverse=True):
        if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t): subject, smatch = SUBJECT_WORDS[w], w; break
    # topic: text after on/about/covering/topic, else what remains after removing known words
    topic = ""
    m = re.search(r"\b(?:on|about|covering|topic|regarding|around)\s*[:\-]?\s+(.+?)(?:\s+(?:for|in|at|to)\s+(?:year|yr|y\d|gcse|a[\s-]*level|ks\d|revision|homework|my|our|the class)|[,.;!?]|$)", t)
    if m: topic = m[1]
    else:
        keep = [w for w in re.findall(r"[a-z0-9']+", t) if w not in FILLER and w not in WORDS and not w.isdigit() and not re.fullmatch(r"y\d{1,2}", w)]
        topic = " ".join(keep)
    for junk in ([smatch] if smatch else []) + ([ymatch] if ymatch else []):
        topic = re.sub(r"(?<![a-z])" + re.escape(junk) + r"(?![a-z])", " ", topic, count=1)
    words = [w for w in topic.split() if w not in DROP and not re.fullmatch(r"y\d{1,2}|\d{1,2}", w)]
    while words and words[0] in ("the", "a", "an", "of", "and"): words.pop(0)
    topic = " ".join(words)[:80].strip(" -,.")
    topic = topic.title() if topic and topic == topic.lower() else topic
    if subject is None and any(k in topic.lower() for k in MATHS_TOPICS): subject = "Mathematics"; notes.append("Fractions, algebra and similar topics are maths, so I picked Mathematics.")
    # mode
    higher = bool(re.search(r"undergraduate|postgraduate|masters|degree|university|professional|certification|textbook|\bbook\b", t))
    mode = "pdf" if has_file else "uk" if (year or (subject and not higher and re.search(r"\b(school|ks\d|gcse|national curriculum)\b", t))) else "field" if (higher or (subject and not year)) else None
    level = None
    if mode == "field":
        level = "Postgraduate" if re.search(r"postgraduate|masters|phd", t) else "Undergraduate" if re.search(r"undergraduate|degree|university", t) else "Professional certification" if re.search(r"certification|professional", t) else "Intermediate"
        if not re.search(r"undergraduate|postgraduate|masters|degree|university|professional|certification|beginner|intermediate|advanced", t): notes.append("You did not name a level, so I used Intermediate.")
    # subject checks for UK mode
    if mode == "uk":
        if subject is None: missing.append("subject")
        elif year:
            stage = cur.YEAR_KS[year]
            if subject == "Science" and stage in ("KS4", "Post-16"): missing.append("subject"); subject = None; notes.append("At GCSE and A level, science is taught as Biology, Chemistry and Physics.")
            elif subject not in cur.SUBJECTS or stage not in cur.SUBJECTS[subject]: notes.append(f"{subject} is not a National Curriculum subject at {stage}; check the subject.")
        if not year: missing.append("year_group")
        if not topic and subject: missing.append("topic")
    elif mode == "pdf":
        if not subject: subject = "General"
        if not year and not level: year = "Year 10"; notes.append("No level given for the PDF, so I used Year 10.")
    elif mode == "field":
        if not subject: missing.append("subject")
        if not topic: missing.append("topic")
    else:
        missing += ["subject", "year_group"]
    if mode == "field" and subject in ("Computing",): subject = "Computer Science"
    out = {"mode": mode or "uk", "subject": subject or "", "year_group": year or level or "", "topic": topic, "n_questions": n, "difficulty": difficulty, "purpose": purpose,
           "missing": list(dict.fromkeys(missing)), "notes": notes, "understood": bool(mode) and not missing}
    out["reply"] = reply_for(out)
    return out

def reply_for(p: dict) -> str:
    if p["missing"]:
        ask = {"subject": "Which subject?", "year_group": "Which year group?", "topic": "Which topic?"}
        return " ".join(ask[m] for m in p["missing"] if m in ask)
    where = {"uk": "National Curriculum for England", "pdf": "your PDF", "field": "web research"}[p["mode"]]
    what = f"{p['n_questions']} questions at each level (easy, medium, hard)" if p["difficulty"] == "All" else f"{p['n_questions']} {p['difficulty'].lower()} questions"
    s = f"{what}, {p['subject']}, for {p['year_group']}" + (f" on {p['topic']}" if p["topic"] else "") + f", from {where}."
    return "Got it: " + s
