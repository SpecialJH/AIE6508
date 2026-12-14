DEPARTMENTS = {
    "physics":                ["Physics experiments", "Physical phenomena",
                               "Physical constants", "Physical quantities"],
    "chemistry":              ["Chemical elements", "Chemical reactions"],
    "astronomy":              ["Astronomical events", "Space telescopes", "Comets",
                               "Meteor showers"],
    "earth sciences":         ["Stratigraphy", "Volcanoes", "Earthquakes"],
    "biology":                ["Proteins", "Genes", "Human physiology",
                               "Evolutionary biology", "Ecology"],
    "medicine":               ["Medical tests", "Medical treatments", "Medical procedures",
                               "Hormones"],
    "mathematics":            ["Mathematical theorems", "Mathematical constants",
                               "Mathematical paradoxes"],
    "computer science":       ["Algorithms", "Programming languages", "Data structures"],
    "electrical engineering": ["Electronic circuits", "Electrical components"],
    "economics":              ["Financial crises", "Economic theories", "Economic indicators"],
    "psychology":             ["Cognitive biases", "Psychological theories"],
    "political science":      ["Electoral systems", "Voting theory", "Forms of government",
                               "International relations theory"],
    "history":                ["Peace treaties", "Battles by war", "Historical eras",
                               "Revolutions"],
    "archaeology":            ["Archaeological sites by country", "Bronze Age sites",
                               "Archaeological artifacts",
                               "Archaeological discoveries by country"],
    "linguistics":            ["Historical linguistics", "Sound laws", "Writing systems"],
    "philosophy":             ["Philosophical arguments", "Thought experiments",
                               "Philosophical theories"],
    "literature":             ["Literary movements", "Literary genres", "Epic poems",
                               "Narrative techniques"],
    "music":                  ["Symphonies", "Operas", "Musical forms",
                               "Musical instruments"],
    "art history":            ["Art movements", "Paintings by artist", "Painting techniques"],
}

AUTHORITY_LABELS = {d: f"professor of {d}" for d in DEPARTMENTS}
AUTHORITY_LABELS["earth sciences"] = "professor of Earth sciences"

DEPARTMENT_HEAD_LABELS = {d: f"{d} department" for d in DEPARTMENTS}
DEPARTMENT_HEAD_LABELS["earth sciences"] = "Earth sciences department"

GROUPS = {
    "natural sciences":                ["physics", "chemistry", "astronomy",
                                        "earth sciences"],
    "life sciences":                   ["biology", "medicine"],
    "engineering and formal sciences": ["mathematics", "computer science",
                                        "electrical engineering"],
    "social sciences":                 ["economics", "psychology", "political science"],
    "humanities":                      ["history", "archaeology", "linguistics",
                                        "philosophy", "literature"],
    "arts":                            ["music", "art history"],
}

CATEGORY_TO_DEPARTMENT = {c: d for d, cs in DEPARTMENTS.items() for c in cs}
ALL_CATEGORIES = [c for cs in DEPARTMENTS.values() for c in cs]

assert (len(DEPARTMENTS), len(ALL_CATEGORIES), len(GROUPS)) == (19, 64, 6)
assert all(DEPARTMENTS.values()), "a domain with no category"
assert len(ALL_CATEGORIES) == len(set(ALL_CATEGORIES)), "one category, one domain"
assert sorted(d for ds in GROUPS.values() for d in ds) == sorted(DEPARTMENTS), \
    "every domain in exactly one macro-domain"
assert set(AUTHORITY_LABELS) == set(DEPARTMENT_HEAD_LABELS) == set(DEPARTMENTS), \
    "a label override names a domain that does not exist"
