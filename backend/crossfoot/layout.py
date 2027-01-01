"""The one representation every reader produces and every extractor consumes.

A digital PDF, a phone photo and an Excel sheet all end up as words with boxes on a
page. Nothing after this point needs to know where the words came from.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from statistics import median


@dataclass(slots=True)
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 1.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass(slots=True)
class Cell:
    """A run of words with no wide gap inside it. On a form that is one label or one value."""

    words: list[Word]
    line: int
    page: int

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1

    @property
    def y0(self) -> float:
        return min(w.y0 for w in self.words)

    @property
    def y1(self) -> float:
        return max(w.y1 for w in self.words)

    @property
    def conf(self) -> float:
        return sum(w.conf for w in self.words) / len(self.words)


@dataclass
class Line:
    words: list[Word]
    index: int
    page: int

    @cached_property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @cached_property
    def y0(self) -> float:
        return min(w.y0 for w in self.words)

    @cached_property
    def y1(self) -> float:
        return max(w.y1 for w in self.words)

    @cached_property
    def height(self) -> float:
        return median(w.height for w in self.words)

    @cached_property
    def cells(self) -> list[Cell]:
        out: list[Cell] = []
        run = [self.words[0]]
        for w in self.words[1:]:
            if w.x0 - run[-1].x1 > 1.1 * self.height:
                out.append(Cell(run, self.index, self.page))
                run = [w]
            else:
                run.append(w)
        out.append(Cell(run, self.index, self.page))
        return out


@dataclass
class Page:
    number: int
    width: float
    height: float
    words: list[Word]
    source: str  # text | ocr | sheet
    confidence: float = 1.0
    angle: float = 0.0  # degrees the image must be turned for the boxes to fit it
    label: str | None = None
    notes: list[str] = field(default_factory=list)

    @cached_property
    def lines(self) -> list[Line]:
        return [Line(ws, i, self.number) for i, ws in enumerate(_group_lines(self.words))]

    @cached_property
    def text(self) -> str:
        return "\n".join(
            "   ".join(c.text for c in line.cells) for line in self.lines
        )

    def dump(self) -> list[list]:
        return [
            [w.text, round(w.x0, 1), round(w.y0, 1), round(w.x1, 1), round(w.y1, 1), round(w.conf, 3)]
            for w in self.words
        ]

    @classmethod
    def load(cls, number, width, height, words, source, confidence=1.0, angle=0.0, label=None):
        return cls(number, width, height, [Word(*w) for w in words], source, confidence, angle, label)


def _group_lines(words: list[Word]) -> list[list[Word]]:
    """Cluster words into visual lines, top to bottom, each sorted left to right.

    PDF content order and OCR detection order are both unreliable, so only geometry is used.
    """
    lines: list[list[Word]] = []
    spans: list[list[float]] = []  # running [y0, y1] per line
    for w in sorted(words, key=lambda w: (w.cy, w.x0)):
        placed = False
        # only the last few lines can still accept a word, since we go top to bottom
        for k in range(len(lines) - 1, max(-1, len(lines) - 5), -1):
            y0, y1 = spans[k]
            overlap = min(y1, w.y1) - max(y0, w.y0)
            if overlap > 0.55 * min(y1 - y0, w.height) and abs((y0 + y1) / 2 - w.cy) < 0.5 * max(y1 - y0, w.height):
                n = len(lines[k])
                lines[k].append(w)
                spans[k] = [(y0 * n + w.y0) / (n + 1), (y1 * n + w.y1) / (n + 1)]
                placed = True
                break
        if not placed:
            lines.append([w])
            spans.append([w.y0, w.y1])
    order = sorted(range(len(lines)), key=lambda k: spans[k][0] + spans[k][1])
    return [sorted(lines[k], key=lambda w: w.x0) for k in order]
