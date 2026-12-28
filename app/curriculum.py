"""UK national curriculum catalogue (National Curriculum for England, set by the Department for Education). Nothing here is trusted by default.

Two kinds of data:
1. TOPICS: topic labels per subject and key stage. They only power the topic suggestions in the interface. They are NOT statutory text.
2. STATEMENTS: programme-of-study statements we CLAIM are statutory. The CurriculumVerifier agent checks each one word for word against the
   live GOV.UK text and stores the result in the database. A statement that is not found there is never presented as verified, and its
   questions go to human review. Today the live check covers Mathematics (the GOV.UK maths programme of study).

Scope decision: one national framework only (National Curriculum for England, Years 1-11, plus the DfE subject content for Years 12-13). Individual
school schemes and exam-board specifications (AQA, Edexcel, OCR ...) are deliberately out of scope: they differ school by school.
"""
from __future__ import annotations

YEAR_KS = {**{f"Year {i}": "KS1" for i in (1, 2)}, **{f"Year {i}": "KS2" for i in (3, 4, 5, 6)}, **{f"Year {i}": "KS3" for i in (7, 8, 9)},
           **{f"Year {i}": "KS4" for i in (10, 11)}, **{f"Year {i}": "Post-16" for i in (12, 13)}}

STAGES = [{"stage": "KS1", "label": "Key Stage 1 (ages 5-7)", "years": ["Year 1", "Year 2"]},
          {"stage": "KS2", "label": "Key Stage 2 (ages 7-11)", "years": ["Year 3", "Year 4", "Year 5", "Year 6"]},
          {"stage": "KS3", "label": "Key Stage 3 (ages 11-14)", "years": ["Year 7", "Year 8", "Year 9"]},
          {"stage": "KS4", "label": "GCSE years, Key Stage 4 (ages 14-16)", "years": ["Year 10", "Year 11"]},
          {"stage": "Post-16", "label": "A level and post-16 (ages 16-18)", "years": ["Year 12", "Year 13"]}]

PURPOSES = ["Revision", "Assignment or homework", "Entrance exam practice", "Class quiz"]

# subject -> key stages where it is a National Curriculum (or DfE post-16 subject content) subject
SUBJECTS = {
    "Mathematics": ["KS1", "KS2", "KS3", "KS4", "Post-16"], "English": ["KS1", "KS2", "KS3", "KS4", "Post-16"],
    "Science": ["KS1", "KS2", "KS3"], "Biology": ["KS4", "Post-16"], "Chemistry": ["KS4", "Post-16"], "Physics": ["KS4", "Post-16"],
    "Computing": ["KS1", "KS2", "KS3", "KS4", "Post-16"], "History": ["KS1", "KS2", "KS3", "KS4", "Post-16"],
    "Geography": ["KS1", "KS2", "KS3", "KS4", "Post-16"], "Religious Education": ["KS1", "KS2", "KS3", "KS4", "Post-16"],
    "Modern Foreign Languages": ["KS2", "KS3", "KS4", "Post-16"], "Art and Design": ["KS1", "KS2", "KS3"],
    "Design and Technology": ["KS1", "KS2", "KS3", "KS4"], "Music": ["KS1", "KS2", "KS3"], "Physical Education": ["KS1", "KS2", "KS3", "KS4"],
    "Citizenship": ["KS3", "KS4"], "Economics": ["Post-16"], "Psychology": ["Post-16"], "Further Mathematics": ["Post-16"], "Business": ["Post-16"],
}

_MATHS_PRIMARY = ["Place value", "Addition and subtraction", "Multiplication and division", "Fractions", "Decimals and percentages", "Ratio and proportion",
                  "Algebra", "Measurement", "Geometry: properties of shapes", "Geometry: position and direction", "Statistics"]
TOPICS = {
    ("Mathematics", "KS1"): ["Number and place value", "Addition and subtraction", "Multiplication and division", "Fractions", "Measurement", "Geometry: shapes", "Position and direction"],
    ("Mathematics", "KS2"): _MATHS_PRIMARY,
    ("Mathematics", "KS3"): ["Fractions", "Decimals and percentages", "Order of operations", "Ordering numbers", "Ratio and proportion", "Algebra", "Geometry and measures", "Probability", "Statistics"],
    ("Mathematics", "KS4"): ["Number", "Algebra", "Ratio, proportion and rates of change", "Geometry and measures", "Probability", "Statistics"],
    ("Mathematics", "Post-16"): ["Proof", "Algebra and functions", "Coordinate geometry", "Sequences and series", "Trigonometry", "Exponentials and logarithms", "Differentiation", "Integration", "Statistics", "Mechanics"],
    ("Further Mathematics", "Post-16"): ["Complex numbers", "Matrices", "Further calculus", "Differential equations", "Further mechanics", "Further statistics"],
    ("English", "KS1"): ["Phonics and spelling", "Reading comprehension", "Grammar and punctuation", "Handwriting and composition", "Vocabulary"],
    ("English", "KS2"): ["Reading comprehension", "Grammar and punctuation", "Spelling", "Vocabulary", "Writing composition", "Poetry"],
    ("English", "KS3"): ["Reading comprehension", "Grammar and punctuation", "Shakespeare", "Poetry", "Fiction", "Non-fiction", "Spelling and vocabulary"],
    ("English", "KS4"): ["English language: reading", "English language: writing", "English literature: Shakespeare", "English literature: the 19th-century novel", "Poetry since 1789", "Modern texts"],
    ("English", "Post-16"): ["Literary criticism", "Prose", "Poetry", "Drama", "Language analysis"],
    ("Science", "KS1"): ["Plants", "Animals including humans", "Everyday materials", "Seasonal changes", "Living things and their habitats"],
    ("Science", "KS2"): ["Living things and habitats", "Animals including humans", "Properties and changes of materials", "States of matter", "Forces and magnets", "Light", "Sound", "Electricity", "Earth and space", "Evolution and inheritance"],
    ("Science", "KS3"): ["Cells and organisation", "Photosynthesis and respiration", "Particles and the periodic table", "Acids and alkalis", "Forces and motion", "Energy", "Waves", "Electricity and magnetism", "Earth and atmosphere"],
    ("Biology", "KS4"): ["Cell biology", "Organisation", "Infection and response", "Bioenergetics", "Homeostasis and response", "Inheritance, variation and evolution", "Ecology"],
    ("Biology", "Post-16"): ["Biological molecules", "Cells", "Exchange and transport", "Genetics and evolution", "Energy transfers", "Control systems", "Ecosystems"],
    ("Chemistry", "KS4"): ["Atomic structure and the periodic table", "Bonding and structure", "Quantitative chemistry", "Chemical changes", "Energy changes", "Rates of reaction", "Organic chemistry", "The atmosphere"],
    ("Chemistry", "Post-16"): ["Physical chemistry", "Inorganic chemistry", "Organic chemistry", "Equilibria", "Thermodynamics", "Analysis"],
    ("Physics", "KS4"): ["Energy", "Electricity", "Particle model of matter", "Atomic structure", "Forces", "Waves", "Magnetism and electromagnetism", "Space physics"],
    ("Physics", "Post-16"): ["Mechanics", "Electric circuits", "Waves and optics", "Quantum and nuclear physics", "Thermal physics", "Fields"],
    ("Computing", "KS1"): ["Algorithms", "Programming basics", "Using technology safely"],
    ("Computing", "KS2"): ["Programming and sequencing", "Networks and the internet", "Searching and online safety", "Data and logic"],
    ("Computing", "KS3"): ["Algorithms and computational thinking", "Programming in a text language", "Binary and data representation", "Computer systems", "Networks", "Online safety"],
    ("Computing", "KS4"): ["Computational thinking", "Programming", "Data representation", "Computer systems", "Networks", "Cyber security", "Ethical and legal issues"],
    ("Computing", "Post-16"): ["Algorithms and data structures", "Programming paradigms", "Computer architecture", "Databases", "Networking", "Big data and AI"],
    ("History", "KS1"): ["Changes within living memory", "Significant people", "Events beyond living memory"],
    ("History", "KS2"): ["Stone Age to Iron Age", "Romans in Britain", "Anglo-Saxons and Vikings", "Ancient Egypt", "Ancient Greece", "Local history"],
    ("History", "KS3"): ["Medieval Britain", "Tudors and Stuarts", "Industrial Revolution", "British Empire", "First World War", "Second World War and the Holocaust"],
    ("History", "KS4"): ["Thematic study", "Period study", "Modern depth study", "British depth study including the historic environment"],
    ("History", "Post-16"): ["Breadth study", "Depth study", "Historical interpretations"],
    ("Geography", "KS1"): ["UK geography", "World continents and oceans", "Weather and climate", "Human and physical features"],
    ("Geography", "KS2"): ["Rivers and mountains", "Climate zones and biomes", "Settlement and land use", "North and South America", "Map skills"],
    ("Geography", "KS3"): ["Tectonics", "Weather and climate", "Population and urbanisation", "Africa and Asia", "GIS and fieldwork"],
    ("Geography", "KS4"): ["Natural hazards", "Ecosystems", "Urban issues", "Changing economic world", "Resource management", "Fieldwork"],
    ("Geography", "Post-16"): ["Water and carbon cycles", "Coastal systems", "Global systems and governance", "Changing places"],
    ("Religious Education", "KS1"): ["Beliefs and festivals", "Special places and people"],
    ("Religious Education", "KS2"): ["Christianity", "Islam", "Hinduism", "Judaism", "Sikhism", "Buddhism"],
    ("Religious Education", "KS3"): ["Beliefs and practices", "Ethics", "Philosophy of religion"],
    ("Religious Education", "KS4"): ["Beliefs and teachings", "Practices", "Religion and ethical issues"],
    ("Religious Education", "Post-16"): ["Philosophy of religion", "Religion and ethics", "Developments in religious thought"],
    ("Modern Foreign Languages", "KS2"): ["Greetings and personal information", "Numbers, colours, family", "Simple sentences", "Pronunciation"],
    ("Modern Foreign Languages", "KS3"): ["Grammar: verbs and tenses", "Vocabulary: daily life", "Reading and listening", "Writing in the language"],
    ("Modern Foreign Languages", "KS4"): ["Identity and culture", "Local, national and global areas of interest", "Current and future study and employment"],
    ("Modern Foreign Languages", "Post-16"): ["Social issues and trends", "Political and artistic culture", "Grammar and translation"],
    ("Art and Design", "KS1"): ["Drawing and painting", "Sculpture", "Great artists"],
    ("Art and Design", "KS2"): ["Sketchbooks", "Drawing, painting and sculpture", "History of art"],
    ("Art and Design", "KS3"): ["Techniques and media", "Artists, craftspeople and designers", "Art history"],
    ("Design and Technology", "KS3"): ["Design", "Make", "Evaluate", "Technical knowledge", "Cooking and nutrition"],
    ("Design and Technology", "KS2"): ["Design", "Make", "Evaluate", "Technical knowledge", "Cooking and nutrition"],
    ("Music", "KS2"): ["Notation", "Pitch, rhythm and dynamics", "Composers and history"],
    ("Music", "KS3"): ["Notation", "Harmony and structure", "Musical history and traditions"],
    ("Physical Education", "KS3"): ["Fitness and health", "Rules and tactics", "Anatomy basics"],
    ("Citizenship", "KS3"): ["Democracy and government", "Law and the justice system", "Money and finance"],
    ("Citizenship", "KS4"): ["Democracy and government", "Law and the justice system", "Personal finance"],
    ("Economics", "Post-16"): ["Supply and demand", "Market failure", "Macroeconomic performance", "Fiscal and monetary policy", "International trade"],
    ("Psychology", "Post-16"): ["Social influence", "Memory", "Attachment", "Psychopathology", "Research methods", "Biopsychology"],
    ("Business", "Post-16"): ["Business objectives", "Marketing", "Operations", "Finance", "Human resources", "Strategy"],
}

def stages_for(subject: str) -> list[str]:
    return SUBJECTS.get(subject, [])

def topics_for(subject: str, key_stage: str) -> list[str]:
    return TOPICS.get((subject, key_stage), [])

# ---------------------------------------------------------------------------------------------------------------------------
# Statutory statement CLAIMS (Mathematics). id, key stage, years, strand, topic tags, text. Verified live before use.
# ---------------------------------------------------------------------------------------------------------------------------
def _s(id, ks, years, strand, tags, text): return {"id": id, "subject": "Mathematics", "key_stage": ks, "year_bands": years, "strand": strand, "tags": tags, "text": text}
STATEMENTS = [
    # Year 2-6 fractions (ids are stable; the text must match GOV.UK or the statement stays unverified)
    _s("Y3-FRAC-TENTHS", "KS2", ["Year 3"], "Fractions", ["fractions", "tenths", "decimals"], "count up and down in tenths; recognise that tenths arise from dividing an object into 10 equal parts and in dividing one-digit numbers or quantities by 10"),
    _s("Y3-FRAC-SET", "KS2", ["Year 3"], "Fractions", ["fractions"], "recognise, find and write fractions of a discrete set of objects: unit fractions and non-unit fractions with small denominators"),
    _s("Y3-FRAC-ORDER", "KS2", ["Year 3"], "Fractions", ["fractions", "ordering"], "compare and order unit fractions, and fractions with the same denominators"),
    _s("Y3-FRAC-NUMBERS", "KS2", ["Year 3"], "Fractions", ["fractions"], "recognise and use fractions as numbers: unit fractions and non-unit fractions with small denominators"),
    _s("Y3-FRAC-EQUIV", "KS2", ["Year 3"], "Fractions", ["fractions", "equivalent fractions"], "recognise and show, using diagrams, equivalent fractions with small denominators"),
    _s("Y4-FRAC-EQUIV", "KS2", ["Year 4"], "Fractions", ["fractions", "equivalent fractions"], "recognise and show, using diagrams, families of common equivalent fractions"),
    _s("Y4-FRAC-HUNDREDTHS", "KS2", ["Year 4"], "Fractions", ["fractions", "hundredths", "decimals"], "count up and down in hundredths; recognise that hundredths arise when dividing an object by one hundred and dividing tenths by ten"),
    _s("Y4-FRAC-PROBLEMS", "KS2", ["Year 4"], "Fractions", ["fractions", "problem solving"], "solve problems involving increasingly harder fractions to calculate quantities, and fractions to divide quantities, including non-unit fractions where the answer is a whole number"),
    _s("Y4-FRAC-ADDSUB", "KS2", ["Year 4"], "Fractions", ["fractions", "addition and subtraction"], "add and subtract fractions with the same denominator"),
    _s("Y4-FRAC-DEC", "KS2", ["Year 4"], "Fractions", ["fractions", "decimals"], "recognise and write decimal equivalents of any number of tenths or hundredths"),
    _s("Y4-DEC-COMPARE", "KS2", ["Year 4"], "Fractions", ["decimals", "ordering"], "compare numbers with the same number of decimal places up to two decimal places"),
    _s("Y5-FRAC-ORDER", "KS2", ["Year 5"], "Fractions", ["fractions", "ordering"], "compare and order fractions whose denominators are all multiples of the same number"),
    _s("Y5-FRAC-EQUIV", "KS2", ["Year 5"], "Fractions", ["fractions", "equivalent fractions"], "identify, name and write equivalent fractions of a given fraction, represented visually, including tenths and hundredths"),
    _s("Y5-FRAC-MIXED", "KS2", ["Year 5"], "Fractions", ["fractions", "mixed numbers"], "recognise mixed numbers and improper fractions and convert from one form to the other and write mathematical statements > 1 as a mixed number"),
    _s("Y5-FRAC-ADDSUB", "KS2", ["Year 5"], "Fractions", ["fractions", "addition and subtraction"], "add and subtract fractions with the same denominator and denominators that are multiples of the same number"),
    _s("Y5-FRAC-MULT", "KS2", ["Year 5"], "Fractions", ["fractions", "multiplication"], "multiply proper fractions and mixed numbers by whole numbers, supported by materials and diagrams"),
    _s("Y5-DEC-WRITE", "KS2", ["Year 5"], "Fractions", ["decimals", "fractions"], "read and write decimal numbers as fractions"),
    _s("Y5-DEC-ORDER", "KS2", ["Year 5"], "Fractions", ["decimals", "ordering"], "read, write, order and compare numbers with up to three decimal places"),
    _s("Y5-PERCENT", "KS2", ["Year 5"], "Fractions", ["percentages", "decimals", "fractions"], "recognise the per cent symbol (%) and understand that per cent relates to 'number of parts per hundred', and write percentages as a fraction with denominator 100, and as a decimal"),
    _s("Y6-FRAC-SIMPLIFY", "KS2", ["Year 6"], "Fractions", ["fractions", "simplifying"], "use common factors to simplify fractions; use common multiples to express fractions in the same denomination"),
    _s("Y6-FRAC-ORDER", "KS2", ["Year 6"], "Fractions", ["fractions", "ordering"], "compare and order fractions, including fractions > 1"),
    _s("Y6-FRAC-ADDSUB", "KS2", ["Year 6"], "Fractions", ["fractions", "addition and subtraction", "mixed numbers"], "add and subtract fractions with different denominators and mixed numbers, using the concept of equivalent fractions"),
    _s("Y6-FRAC-MULT", "KS2", ["Year 6"], "Fractions", ["fractions", "multiplication"], "multiply simple pairs of proper fractions, writing the answer in its simplest form"),
    _s("Y6-FRAC-DIV", "KS2", ["Year 6"], "Fractions", ["fractions", "division"], "divide proper fractions by whole numbers"),
    _s("Y6-FRAC-DIVISION", "KS2", ["Year 6"], "Fractions", ["fractions", "decimals", "division"], "associate a fraction with division and calculate decimal fraction equivalents"),
    _s("Y6-PERCENT-EQUIV", "KS2", ["Year 6"], "Fractions", ["percentages", "fractions", "decimals"], "recall and use equivalences between simple fractions, decimals and percentages, including in different contexts"),
    _s("Y6-PERCENT-PROBLEMS", "KS2", ["Year 6"], "Ratio and proportion", ["percentages", "problem solving"], "solve problems involving the calculation of percentages"),
    _s("Y6-RATIO", "KS2", ["Year 6"], "Ratio and proportion", ["ratio and proportion", "ratio"], "solve problems involving the relative sizes of two quantities where missing values can be found by using integer multiplication and division facts"),
    _s("Y6-RATIO-SHARING", "KS2", ["Year 6"], "Ratio and proportion", ["ratio and proportion", "sharing"], "solve problems involving unequal sharing and grouping using knowledge of fractions and multiples"),
    _s("Y6-ALG-FORMULAE", "KS2", ["Year 6"], "Algebra", ["algebra", "formulae"], "use simple formulae"),
    _s("Y6-ALG-SEQUENCES", "KS2", ["Year 6"], "Algebra", ["algebra", "sequences"], "generate and describe linear number sequences"),
    _s("Y6-ALG-MISSING", "KS2", ["Year 6"], "Algebra", ["algebra"], "express missing number problems algebraically"),
    _s("Y6-NUM-LONGMULT", "KS2", ["Year 6"], "Number", ["multiplication and division", "multiplication"], "multiply multi-digit numbers up to 4 digits by a two-digit whole number using the formal written method of long multiplication"),
    _s("Y6-NUM-ORDEROPS", "KS2", ["Year 6"], "Number", ["order of operations"], "use their knowledge of the order of operations to carry out calculations involving the four operations"),
    _s("Y6-NUM-FACTORS", "KS2", ["Year 6"], "Number", ["factors", "multiples", "primes"], "identify common factors, common multiples and prime numbers"),
    _s("Y6-NUM-NEGATIVE", "KS2", ["Year 6"], "Number", ["negative numbers", "place value"], "use negative numbers in context, and calculate intervals across zero"),
    _s("Y6-MEAS-CONVERT", "KS2", ["Year 6"], "Measurement", ["measurement", "units"], "solve problems involving the calculation and conversion of units of measure, using decimal notation up to three decimal places where appropriate"),
    _s("Y6-MEAS-AREA", "KS2", ["Year 6"], "Measurement", ["measurement", "area", "perimeter"], "calculate the area of parallelograms and triangles"),
    _s("Y6-GEO-ANGLES", "KS2", ["Year 6"], "Geometry: properties of shapes", ["geometry", "angles"], "find unknown angles in any triangles, quadrilaterals, and regular polygons"),
    _s("Y6-GEO-CIRCLES", "KS2", ["Year 6"], "Geometry: properties of shapes", ["geometry", "circles"], "illustrate and name parts of circles, including radius, diameter and circumference"),
    _s("Y6-STAT-MEAN", "KS2", ["Year 6"], "Statistics", ["statistics", "mean"], "calculate and interpret the mean as an average"),
    _s("Y6-STAT-CHARTS", "KS2", ["Year 6"], "Statistics", ["statistics", "charts"], "interpret and construct pie charts and line graphs and use these to solve problems"),
]
# older Year 1 / KS3 statements already live in core.SEED_STATEMENTS; their topic tags:
LEGACY_TAGS = {
    "KS3-NUM-OPS": ["fractions", "decimals", "negative numbers"], "KS3-NUM-EXACT": ["fractions"], "KS3-RAT-FRAC": ["fractions", "ratio and proportion"],
    "KS1-FRAC-HALF": ["fractions"], "KS1-FRAC-QUARTER": ["fractions"], "KS3-NUM-FD": ["decimals and percentages", "decimals", "percentages", "fractions"],
    "KS3-NUM-PRIORITY": ["order of operations"], "KS3-NUM-ORDER": ["ordering numbers", "ordering"],
}
