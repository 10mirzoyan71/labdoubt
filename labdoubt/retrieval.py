"""BM25 keyword search over the sections of a written protocol: the retrieval step of condition C.

score(query, section) = sum over query words of  idf(w) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / mean_length))
"""
import math
import re
from collections import Counter
from pathlib import Path

PROTOCOL = Path(__file__).with_name("protocol.md")
COMMON = frozenset("a an and are as at be by do does for from has have how i if in is it its of on or should that the their "
                   "then there this to was what when which with".split())


def words(text):
    """Lower-case words without common ones and without a plural s, so that 'frames' finds 'frame'."""
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
            for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in COMMON]


class Protocol:
    def __init__(self, text=None, k1=1.5, b=0.75):
        text = PROTOCOL.read_text(encoding="utf-8") if text is None else text
        # The text before the first section is a note for human readers and is never shown to an agent
        self.sections = [s.strip() for s in re.split(r"^## ", text, flags=re.MULTILINE)[1:]]
        counts = [Counter(words(s)) for s in self.sections]
        mean = sum(c.total() for c in counts) / len(counts)
        found_in = Counter(w for c in counts for w in c)
        self.weights = [{w: math.log(1 + (len(counts) - found_in[w] + 0.5) / (found_in[w] + 0.5)) * n * (k1 + 1)
                         / (n + k1 * (1 - b + b * c.total() / mean)) for w, n in c.items()} for c in counts]

    def search(self, query, k=3):
        """The best k sections, best first; sections without any word of the query are left out."""
        asked = set(words(query))
        scores = [sum(weight.get(w, 0.0) for w in asked) for weight in self.weights]
        best = sorted(range(len(scores)), key=lambda i: -scores[i])[:k]
        return [self.sections[i] for i in best if scores[i] > 0]
