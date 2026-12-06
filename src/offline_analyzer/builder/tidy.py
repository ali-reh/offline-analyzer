"""Values as a document writes them, however they were typed (Ali, 2026-11-09: "Ali
darwish is a proper name, the job title should be capitalized, the address should look
prettier" -- "Ali darwish", "software engineer", "beirut lebanon" and "no links" went in as
typed).

- a person's name: each word with a capital ("Ali Darwish"; "McDonald" left as it is);
- a job title, a headline: Title Case when typed all in small letters ("VP of Sales");
- a place: each word with a capital, a comma before the country ("Beirut, Lebanon");
- an email: small letters;
- an organisation: Title Case when typed all in small letters ("Cog Developers");
- tools and technologies by their proper names ("typescript node next and react" ->
  "TypeScript, Node.js, Next.js and React"), "e commerce" -> "e-commerce", months with a
  capital, "from january 2026 to march 2026" -> "January - March 2026" (Ali, 2026-11-09:
  "wrote the technology names the way i wrote them and not their proper names");
- "none", "no links", "n/a", "-": no value at all.
Arabic and words with capitals inside them are left as they are.
"""

from __future__ import annotations

import re
from typing import Any

#: Answers that mean there is no value.
NOTHING = re.compile(
    r"^\s*(?:no(?:ne)?|nothing|n/?a|-+|skip|no\s+\w+|not\s+(?:any|applicable)"
    r"|لا\s+يوجد|لا)\s*\.?\s*$",
    re.IGNORECASE,
)
_SMALL = frozenset({"and", "of", "the", "for", "in", "on", "at", "to", "a", "an", "or", "with"})
#: Written in capitals however they were typed.
_ACRONYMS = frozenset(
    [
        "vp",
        "svp",
        "evp",
        "ceo",
        "cto",
        "cfo",
        "coo",
        "cio",
        "cmo",
        "hr",
        "it",
        "ui",
        "ux",
        "qa",
        "ai",
        "ml",
        "bi",
        "seo",
        "pr",
        "usa",
        "uk",
        "uae",
        "us",
        "eu",
        "ksa",
        "mba",
    ]
)
#: Written as they are known.
_KNOWN = {"phd": "PhD", "bsc": "BSc", "msc": "MSc", "ios": "iOS"}
_COUNTRIES = frozenset(
    [
        "lebanon",
        "syria",
        "jordan",
        "egypt",
        "iraq",
        "palestine",
        "saudi",
        "qatar",
        "kuwait",
        "bahrain",
        "oman",
        "yemen",
        "uae",
        "emirates",
        "usa",
        "us",
        "america",
        "uk",
        "england",
        "france",
        "germany",
        "italy",
        "spain",
        "canada",
        "australia",
        "turkey",
        "cyprus",
        "greece",
        "morocco",
        "tunisia",
        "algeria",
        "libya",
        "sudan",
        "iran",
        "india",
        "china",
        "japan",
        "brazil",
        "mexico",
        "ksa",
    ]
)

#: Mail domains mistyped, as they are written.
_DOMAINS = {
    "gmai.com": "gmail.com",
    "gmial.com": "gmail.com",
    "gmal.com": "gmail.com",
    "gamil.com": "gmail.com",
    "gnail.com": "gmail.com",
    "gmail.co": "gmail.com",
    "gmail.con": "gmail.com",
    "hotmial.com": "hotmail.com",
    "hotmai.com": "hotmail.com",
    "yaho.com": "yahoo.com",
    "yahooo.com": "yahoo.com",
    "outlok.com": "outlook.com",
}


def mail_written_right(address: str) -> str:
    """ "ali@gmai.com" -> "ali@gmail.com"; any other address as it is."""
    user, _, domain = address.rpartition("@")
    right = _DOMAINS.get(domain.casefold())
    return f"{user}@{right}" if right else address


def _cap(word: str) -> str:
    """ "darwish" -> "Darwish", "al-hassan" -> "Al-Hassan", "vp" -> "VP"; a word with
    capitals inside it ("McDonald", "iPhone") and a word not in Latin letters kept."""
    if not word or not word.isascii() or not word[0].isalpha():
        return word
    bare = word.strip(".,;:()").casefold()
    if bare in _KNOWN:
        return word.casefold().replace(bare, _KNOWN[bare])
    if bare in _ACRONYMS:
        return word.upper()
    if any(c.isupper() for c in word[1:]):
        return word
    word = "-".join(part[:1].upper() + part[1:] for part in word.split("-"))
    if len(word) > 3 and word[1] == "'":
        word = word[:2] + word[2].upper() + word[3:]  # "o'neil" -> "O'Neil"
    return word


def _cap_all(word: str) -> str:
    """ "ui/ux" -> "UI/UX"."""
    return "/".join(_cap(part) for part in word.split("/"))


def person(value: str) -> str:
    return " ".join(_cap_all(w) for w in value.split())


def title(value: str) -> str:
    if not value.islower():
        return value  # "iOS Developer", "VP of Sales" kept as typed
    words = value.split()
    return " ".join(w if (n and w in _SMALL) else _cap_all(w) for n, w in enumerate(words))


def place(value: str) -> str:
    if not value.isascii():
        return value
    words = [_cap_all(w) if w.islower() else w for w in value.replace(" ,", ",").split()]
    text = " ".join(words)
    if "," not in text and len(words) >= 2 and words[-1].casefold() in _COUNTRIES:
        text = " ".join(words[:-1]) + ", " + words[-1]
    return text


def value_for(field: str, value: Any) -> Any:
    """`value` tidied for the field it fills; None when it means "nothing"."""
    if isinstance(value, list):
        return [proper_words(v) if isinstance(v, str) else v for v in value]
    if not isinstance(value, str):
        return value
    text = " ".join(value.split())
    if NOTHING.fullmatch(text):
        return None
    name = field.split(".")[-1].casefold()
    if "email" in name:
        return mail_written_right(text.casefold())
    if name in ("links", "link", "website", "url", "phone", "mobile"):
        return text
    if name in _ORGS or name.endswith(_ORG_ENDS):
        return proper_words(organisation(text))
    if name.endswith("name") and name not in ("project",):
        return person(text)
    if name in _TITLES or name.endswith(("_title", "_type")):
        return proper_words(title(text))
    if name in _PLACES:
        return place(text)
    if name in ("date", "dates", "period") or name.endswith(("_date", "_dates")):
        return dates(text)
    return proper_words(text)


_ORGS = frozenset(
    {"company", "company_name", "organization", "organisation", "employer", "school"}
    | {"university", "issuer", "institution", "org", "recipient_company", "client"}
)
_ORG_ENDS = ("_company", "_organization", "_organisation", "_employer", "_school")


def organisation(value: str) -> str:
    """ "cog developers" -> "Cog Developers"; as typed when it has capitals in it."""
    if not value.isascii() or not value.islower():
        return value
    return " ".join(w if (n and w in _SMALL) else _cap_all(w) for n, w in enumerate(value.split()))


_DASH = chr(0x2013)
_MONTHS = [
    *("january", "february", "march", "april", "may", "june"),
    *("july", "august", "september", "october", "november", "december"),
]
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTH = re.compile(
    r"\b(?:" + "|".join(m for m in _MONTHS if m != "may") + "|" + "|".join(_DAYS) + r")\b"
    r"|\bmay\b(?=\s*\d)|(?<=\d\s)may\b",
    re.IGNORECASE,
)
_RANGE = re.compile(
    r"^(?:from\s+)?(?P<start>.+?)\s+(?:to|until|till|-|" + _DASH + r")\s+(?P<end>.+)$",
    re.IGNORECASE,
)
_YEAR_END = re.compile(r"^(?P<month>\w+)\s+(?P<year>\d{4})$")


def dates(value: str) -> str:
    """ "from january 2026 to march 2026" -> "January - March 2026" (with an en dash);
    months and days with a capital."""
    text = _MONTH.sub(lambda m: m.group(0).capitalize(), value.strip())
    found = _RANGE.match(text)
    if not found or not re.search(r"\d", text):
        return text
    start, end = found.group("start").strip(), found.group("end").strip()
    a, b = _YEAR_END.match(start), _YEAR_END.match(end)
    if a and b and a.group("year") == b.group("year"):
        start = a.group("month")
    return f"{start} {_DASH} {end}"


#: Tools and technologies, as they are written (looked up in small letters).
_TOOLS = {
    "typescript": "TypeScript", "javascript": "JavaScript", "nodejs": "Node.js",
    "node.js": "Node.js", "node js": "Node.js", "nextjs": "Next.js", "next.js": "Next.js",
    "next js": "Next.js", "reactjs": "React", "react.js": "React", "react native": "React Native",
    "vuejs": "Vue.js", "vue.js": "Vue.js", "angular": "Angular", "python": "Python",
    "django": "Django", "fastapi": "FastAPI", "kotlin": "Kotlin", "php": "PHP",
    "laravel": "Laravel", "golang": "Go", "c++": "C++", "c#": "C#", ".net": ".NET",
    "dotnet": ".NET", "asp.net": "ASP.NET", "html": "HTML", "html5": "HTML5", "css": "CSS",
    "css3": "CSS3", "sass": "Sass", "tailwind": "Tailwind CSS", "tailwindcss": "Tailwind CSS",
    "jquery": "jQuery", "sql": "SQL", "mysql": "MySQL", "postgresql": "PostgreSQL",
    "postgres": "PostgreSQL", "mongodb": "MongoDB", "sqlite": "SQLite", "redis": "Redis",
    "firebase": "Firebase", "supabase": "Supabase", "graphql": "GraphQL", "aws": "AWS",
    "azure": "Azure", "gcp": "GCP", "docker": "Docker", "kubernetes": "Kubernetes",
    "github": "GitHub", "gitlab": "GitLab", "linux": "Linux", "figma": "Figma",
    "power bi": "Power BI", "powerbi": "Power BI", "tableau": "Tableau", "numpy": "NumPy",
    "tensorflow": "TensorFlow", "pytorch": "PyTorch", "sklearn": "scikit-learn",
    "expressjs": "Express", "express.js": "Express", "nestjs": "NestJS",
    "spring boot": "Spring Boot", "flutter": "Flutter", "wordpress": "WordPress",
    "shopify": "Shopify", "jira": "Jira", "photoshop": "Photoshop", "autocad": "AutoCAD",
    "matlab": "MATLAB", "e commerce": "e-commerce", "ecommerce": "e-commerce",
    "ui/ux": "UI/UX", "api": "API", "apis": "APIs", "rest api": "REST API", "iot": "IoT",
    "saas": "SaaS", "ci/cd": "CI/CD", "devops": "DevOps", "seo": "SEO", "crm": "CRM",
    "erp": "ERP", "ios": "iOS", "macos": "macOS", "linkedin": "LinkedIn",
    "chatgpt": "ChatGPT", "openai": "OpenAI", "microsoft": "Microsoft", "google": "Google",
    "javascript es6": "JavaScript ES6", "git": "Git", "java": "Java", "android": "Android",
}  # fmt: skip
#: Ordinary words too ("next week", "react to", "excel at"): a tool only beside another.
_MAYBE_TOOLS = {
    "node": "Node.js", "next": "Next.js", "react": "React", "vue": "Vue.js",
    "express": "Express", "swift": "Swift", "rust": "Rust", "go": "Go", "ruby": "Ruby",
    "rails": "Rails", "flask": "Flask", "spring": "Spring", "excel": "Excel", "dart": "Dart",
    "pandas": "pandas",
}  # fmt: skip
_JOINS = frozenset({"and", "&", "or", "with", "+", "/"})
_TOOL_KEYS = sorted(_TOOLS, key=len, reverse=True)
_TOOL_WORD = re.compile(
    r"(?<![\w.])(?:" + "|".join(re.escape(k) for k in _TOOL_KEYS) + r")(?![\w])",
    re.IGNORECASE,
)


def proper_words(value: str) -> str:
    """Tools and technologies by their proper names, months with a capital; a list of
    tools typed with spaces only gets its commas ("typescript node next and react" ->
    "TypeScript, Node.js, Next.js and React"). Words with capitals inside them kept."""
    if not value or not value.isascii():
        return value
    text = _TOOL_WORD.sub(
        lambda m: m.group(0) if _mixed(m.group(0)) else _TOOLS[m.group(0).casefold()], value
    )
    text = _MONTH.sub(lambda m: m.group(0).capitalize(), text)
    words = text.split(" ")
    known = [_is_tool(w) for w in words]
    changed = True
    while changed:  # an ordinary word beside a tool is a tool: "node next and react"
        changed = False
        for n, word in enumerate(words):
            bare = word.strip(",.;:").casefold()
            if known[n] or bare not in _MAYBE_TOOLS:
                continue
            after = words[n + 1].casefold() if n + 1 < len(words) else ""
            introduced = (
                n > 0
                and words[n - 1].casefold() in _USING
                and bare not in ("next", "go", "spring", "express")
                and (not after or after in _JOINS or word.endswith((",", ".", ";")))
            )
            if introduced or _beside_a_tool(words, known, n):
                words[n] = word.replace(word.strip(",.;:"), _MAYBE_TOOLS[bare])
                known[n] = changed = True
    out: list[str] = []
    for n, word in enumerate(words):
        if (
            out
            and known[n]
            and known[n - 1]
            and not out[-1].endswith((",", ";", ":"))
            and f"{out[-1]} {word}" not in _TWO_WORDS  # "Power BI" is one name
            and n + 1 < len(words)
            and (known[n + 1] or words[n + 1].casefold() in _JOINS)
        ):
            out[-1] += ","  # "TypeScript Node.js Next.js and React": its commas
        out.append(word)
    return " ".join(out)


def _mixed(word: str) -> bool:
    return any(c.isupper() for c in word[1:]) or (word[:1].isupper() and len(word) <= 3)


def _is_tool(word: str) -> bool:
    bare = word.strip(",.;:")
    return bare in _TOOL_NAMES


#: Every word of a tool's name ("Power" and "BI" of "Power BI"), to see a tool beside.
_TOOL_NAMES = frozenset(
    part for name in [*_TOOLS.values(), *_MAYBE_TOOLS.values()] for part in name.split()
)
_TWO_WORDS = frozenset(
    " ".join(name.split()[i : i + 2])
    for name in _TOOLS.values()
    for i in range(len(name.split()) - 1)
)
#: "built with react", "using node": a tool after these, when nothing follows it but the
#: end, a comma or "and".
_USING = frozenset({"using", "with", "in", "via"})


def _beside_a_tool(words: list[str], known: list[bool], n: int) -> bool:
    for step in (-1, 1):
        at = n + step
        while 0 <= at < len(words) and words[at].casefold() in _JOINS:
            at += step
        if 0 <= at < len(words) and known[at]:
            return True
    return False


def after_fill(text: str) -> str:
    """The words around a value put in, made to read: "Awarded on January - March 2026"
    -> "Awarded January - March 2026" (a period is not "on")."""
    months = "|".join(m.capitalize() for m in _MONTHS)
    return re.sub(rf"\bon\s+(?=(?:{months})\b[^\n{_DASH}]*{_DASH})", "", text)


_TITLES = frozenset(
    {"headline", "title", "job_title", "position", "role", "degree"}
    | {"recipient_title", "sender_title"}
)
_PLACES = frozenset(
    {"location", "city", "address", "company_address"} | {"recipient_address", "sender_address"}
)


def values(found: dict[str, Any]) -> dict[str, Any]:
    """Every value of a fill tidied (lists and groups too); the "nothing" ones dropped."""
    out: dict[str, Any] = {}
    for key, value in found.items():
        if isinstance(value, list):
            rows: list[Any] = []
            for row in value:
                if isinstance(row, dict):
                    rows.append({k: value_for(f"{key}.{k}", v) for k, v in row.items()})
                elif isinstance(row, str) and not NOTHING.fullmatch(row):
                    rows.append(tool_item(row))
                elif not isinstance(row, str):
                    rows.append(row)
            out[key] = rows
            continue
        tidied = value_for(key, value)
        if tidied not in (None, ""):
            out[key] = tidied
    return out


def spellings(name: str) -> set[str]:
    """How a tool's proper name may have been typed: "Node.js" -> {"node", "nodejs",
    "node.js", "node js"}; {} for a word that is no tool's name."""
    folded = name.casefold().strip(".,;:")
    typed = {k for k, v in _TOOLS.items() if v.casefold() == folded}
    typed |= {k for k, v in _MAYBE_TOOLS.items() if v.casefold() == folded}
    return typed


def tool_item(item: str) -> str:
    """One item of a list ("node", "next js", "power bi"): its proper name when the whole
    item is a tool's; as it is otherwise."""
    folded = " ".join(item.casefold().split())
    return _TOOLS.get(folded) or _MAYBE_TOOLS.get(folded) or proper_words(item)
