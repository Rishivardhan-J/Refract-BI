"""Find category values a question names ("... in the West", "Pro plan"), from the dataset's own example values.

Shared by the keyword interpreter (to add the filter) and the verifier (to notice an answer that ignored it). Purely
deterministic. Only whole words/phrases match, values shorter than 3 characters or made of digits only are ignored (too
likely to be a coincidence), and personal-data columns are never matched."""
import re

from ..data.semantic import SemanticLayer

MIN_LEN = 3


def _norm(s: str) -> str:
    return " " + " ".join(re.findall(r"[a-z0-9]+", s.lower())) + " "


def named_values(question: str, layer: SemanticLayer) -> list[tuple[str, str, list[str]]]:
    """[(value as stored, normalised phrase, [dimension names that have this value])], longest phrases first, with
    phrases that sit inside a longer matched phrase dropped ("York" inside "New York")."""
    q = _norm(question)
    own = {_norm(x) for d in layer.dimensions for x in (d.label, d.name.replace("_", " "))}
    own |= {_norm(x) for m in layer.metrics for x in (m.label, m.name.replace("_", " "), *m.synonyms)}
    found: dict[str, tuple[str, list[str]]] = {}
    for d in layer.dimensions:
        if d.kind != "categorical" or d.private:
            continue
        for v in d.sample_values:
            n = _norm(v)
            if len(n.strip()) < MIN_LEN or n.strip().isdigit() or n in own or n not in q:
                continue
            found.setdefault(n, (v, []))[1].append(d.name)
    phrases = sorted(found, key=len, reverse=True)
    kept: list[str] = []
    for n in phrases:
        if not any(n in k for k in kept):
            kept.append(n)
    return [(found[n][0], n.strip(), found[n][1]) for n in kept]
