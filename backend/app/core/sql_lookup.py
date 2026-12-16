"""Literal, accent-insensitive matching for Czech and Slovak display names."""

from unicodedata import normalize

from sqlalchemy import Boolean, func, or_
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

# Both dialects use the same alphabet, including uppercase beyond SQLite's ASCII lower().
_VARIANTS = {
    "a": "áä",
    "c": "č",
    "d": "ď",
    "e": "éě",
    "i": "í",
    "l": "ĺľ",
    "n": "ň",
    "o": "óôö",
    "r": "ŕř",
    "s": "š",
    "t": "ť",
    "u": "úůü",
    "y": "ý",
    "z": "ž",
}
_ACCENTS = "".join(_VARIANTS.values())
_LETTERS = "".join(letter * len(variants) for letter, variants in _VARIANTS.items())
_FOLD = str.maketrans(_ACCENTS, _LETTERS)
_GLOB = {letter: f"[{letter}{variants}{variants.upper()}]" for letter, variants in _VARIANTS.items()}
_GLOB.update({"[": "[[]", "*": "[*]", "?": "[?]"})


class _NameMatch(FunctionElement[bool]):
    type = Boolean()
    inherit_cache = True


@compiles(_NameMatch)
def _compile_postgresql(element, compiler, **kw):
    column, pattern, _ = element.clauses
    translated = func.translate(column, _ACCENTS + _ACCENTS.upper(), _LETTERS * 2)
    return compiler.process(func.lower(translated).like(pattern, escape="\\"), **kw)


@compiles(_NameMatch, "sqlite")
def _compile_sqlite(element, compiler, **kw):
    column, _, pattern = element.clauses
    return compiler.process(func.lower(column).op("GLOB")(pattern), **kw)


def name_matches(column, search: str, *, prefix: bool = False) -> _NameMatch:
    """Bind the literal text as data. No database extensions or stored-name changes."""
    term = normalize("NFC", search.strip()).lower().translate(_FOLD)
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    glob = "".join(_GLOB.get(char, char) for char in term)
    return _NameMatch(column, ("" if prefix else "%") + escaped + "%", ("" if prefix else "*") + glob + "*")


def lookup_matches(name, identifier, search: str):
    """Match names with or without accents and keep email/code comparisons literal."""
    return or_(name_matches(name, search), identifier.icontains(search.strip(), autoescape=True))
