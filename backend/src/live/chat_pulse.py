"""When the live's chat explodes: laughter, surprise, everybody saying the same thing.

The measure is how many different people wrote in a 10 s window, against the same
chat's previous five minutes, so a small channel and a huge one are judged by their
own pace and one person flooding the chat counts once. All times are the live clock.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, deque
from dataclasses import dataclass
from statistics import median
from typing import Deque, Dict, List, Optional, Sequence, Set, Tuple

from ..clip_review import label

WINDOW_SECONDS = 10
STEP_SECONDS = 2
BASELINE_SECONDS = 300
MIN_BASELINE_WINDOWS = 6  # a minute of chat before anything can be "above normal"
KEEP_SECONDS = 720
MERGE_SECONDS = 16
MIN_PEOPLE = 7
MIN_LAUGHING = 5
MIN_SAME_WORD = 6
SAME_WORD_CROWD = 1.2  # one word is news only in a chat a bit busier than usual
SAME_WORD_SHARE = 0.4
KIND_SHARE = 0.3  # share of the people writing that names the reaction

LAUGH = re.compile(
    r"k{3,}|(?:ha){2,}|(?:he){2,}|(?:hua){2,}|(?:rs){2,}|\brs\b|(?:ja){3,}|\blo+l\b|lmf?ao|lul\b|kekw|omegalul|icant|pepelaugh|[😂🤣😹💀]", re.I
)
CLIP = re.compile(r"\b(?:clip(?:a|em|em isso|ou|e|s|ar)?|cort(?:a|e|em) (?:isso|essa|aí|ai)|vira(?:r)? corte|clip it)\b", re.I)
SURPRISE = re.compile(
    r"\?{3,}|!{4,}|\bw+t+f+\b|\bom+g+\b|meu deus|minha nossa|caraca|caralh|que isso|pqp|nossa+\b|eita|oloco|"
    r"\bcomo assim|pogchamp|\bpog\w*|monkas\w*|\bgg+\b|go+l+\b|[😱🤯😳🔥]", re.I
)
STOPWORDS = set(
    "a o e é eu tu ele ela nos eles elas um uma uns umas de do da dos das no na nos nas em com por pra para pro que "
    "se sem mais mas ou os as ao aos ta tá to tô so só ja já não nao sim vc voce você vcs mano cara isso esse essa "
    "este esta ai aí la lá aqui foi é ser ter tem vai vou the is it to of and in you i that this he she we my me on "
    "for was be are so what how lo el la los las un una y es en te mi muito bem boa bom como quem qual quando ele "
    "dele dela meu minha seu sua oi ola olá tudo hoje live chat".split()
)


@dataclass
class ChatSpike:
    start: float
    peak: float
    people: int
    ratio: float
    laughing: float
    surprised: float
    asking_clip: int
    word: Optional[str]

    @property
    def reaction(self) -> Optional[str]:
        """What the page calls it."""
        if self.laughing >= KIND_SHARE:
            return "muita risada"
        if self.asking_clip >= 3:
            return "pedindo corte"
        if self.word:
            return f"repetindo “{self.word}”"
        if self.surprised >= KIND_SHARE:
            return "espanto"
        return None

    @property
    def summary(self) -> str:
        """For the page: "6x o normal, muita risada" (a crowd barely bigger is not worth a number)."""
        parts = [f"{self.ratio:.0f}x o normal"] if self.ratio >= 1.95 else []
        if self.reaction:
            parts.append(self.reaction)
        return ", ".join(parts) or "mais gente que o normal"

    def describe(self) -> str:
        """The spike in the words the AI reads."""
        parts = [f"{self.people} people writing in {WINDOW_SECONDS} s ({self.ratio:.1f}x this chat's normal)"]
        if self.laughing >= 0.15:
            parts.append(f"{self.laughing:.0%} laughing")
        if self.surprised >= 0.15:
            parts.append(f"{self.surprised:.0%} shocked or cheering")
        if self.asking_clip:
            parts.append(f"{self.asking_clip} asking for a clip")
        if self.word:
            parts.append(f'many repeating "{self.word}"')
        return f"{label(self.start)}-{label(self.peak)}: " + ", ".join(parts)


@dataclass
class _Entry:
    at: float
    author: int
    laugh: bool
    surprise: bool
    clip: bool
    words: Set[str]


def words_of(text: str) -> Set[str]:
    """The words worth counting; laughter and filler are not a subject."""
    words = set()
    for token in re.findall(r"[^\W_]+", text.lower()):
        plain = "".join(c for c in unicodedata.normalize("NFD", token) if not unicodedata.combining(c))
        plain = re.sub(r"(.)\1{2,}", r"\1", plain)  # "caiuuuu" is "caiu"
        if not 2 <= len(plain) <= 24 or plain in STOPWORDS or token in STOPWORDS or LAUGH.search(token):
            continue
        words.add(plain)
    return words


def _above(value: float, history: Sequence[float], minimum: int) -> bool:
    """Clearly more than this chat's own recent pace, for a tiny chat or a huge one."""
    base = median(history)
    spread = 1.48 * median(abs(h - base) for h in history)
    return value >= minimum and value >= 2 * base and value - base >= 4.5 * max(1.0, math.sqrt(base), spread)


class ChatPulse:
    def __init__(self) -> None:
        self.entries: Deque[_Entry] = deque()
        self._cache: Optional[Tuple[int, List[ChatSpike]]] = None
        self._version = 0

    def add(self, at: float, author: int, text: str) -> None:
        self.entries.append(_Entry(
            at, author, bool(LAUGH.search(text)), bool(SURPRISE.search(text)), bool(CLIP.search(text)), words_of(text)
        ))
        self._version += 1

    def forget(self, before: float) -> None:
        while self.entries and self.entries[0].at < before:
            self.entries.popleft()
            self._version += 1

    def spikes(self) -> List[ChatSpike]:
        """Every explosion in the kept minutes, oldest first."""
        if self._cache and self._cache[0] == self._version:
            return self._cache[1]
        found = self._find()
        self._cache = (self._version, found)
        return found

    def _find(self) -> List[ChatSpike]:
        entries = sorted(self.entries, key=lambda e: e.at)
        if not entries:
            return []
        # Windows end on fixed multiples of the step, so a spike keeps its time
        # as old messages leave.
        first = math.ceil((entries[0].at + WINDOW_SECONDS) / STEP_SECONDS) * STEP_SECONDS
        last = math.ceil(entries[-1].at / STEP_SECONDS) * STEP_SECONDS
        ends = list(range(first, last + 1, STEP_SECONDS))
        windows: List[List[_Entry]] = []
        low = high = 0
        for end in ends:
            while high < len(entries) and entries[high].at <= end:
                high += 1
            while low < high and entries[low].at <= end - WINDOW_SECONDS:
                low += 1
            windows.append(entries[low:high])
        people = [len({e.author for e in w}) for w in windows]
        laughing = [len({e.author for e in w if e.laugh}) for w in windows]

        stride = WINDOW_SECONDS // STEP_SECONDS
        hits: List[int] = []
        for i in range(len(ends)):
            # Separate windows before this one, leaving out the one that touches it.
            past = range(i - 2 * stride, max(-1, i - 2 * stride - BASELINE_SECONDS // STEP_SECONDS), -stride)
            if len(past) < MIN_BASELINE_WINDOWS or people[i] < MIN_LAUGHING:
                continue
            if (
                _above(people[i], [people[p] for p in past], MIN_PEOPLE)
                or _above(laughing[i], [laughing[p] for p in past], MIN_LAUGHING)
                or (
                    people[i] >= SAME_WORD_CROWD * median(people[p] for p in past)
                    and self._same_word(windows[i], people[i], [windows[p] for p in past])
                )
            ):
                hits.append(i)

        groups: List[List[int]] = []
        for i in hits:
            if groups and ends[i] - ends[groups[-1][-1]] <= MERGE_SECONDS:
                groups[-1].append(i)
            else:
                groups.append([i])
        spikes = []
        for group in groups:
            top = max(group, key=lambda i: people[i])
            past = range(group[0] - 2 * stride, max(-1, group[0] - 2 * stride - BASELINE_SECONDS // STEP_SECONDS), -stride)
            base = max(1.0, median(people[p] for p in past))
            window, count = windows[top], people[top]
            spikes.append(ChatSpike(
                start=max(0.0, float(ends[group[0]] - WINDOW_SECONDS)),
                peak=max(0.0, float(ends[top])),
                people=count,
                ratio=count / base,
                laughing=laughing[top] / count,
                surprised=len({e.author for e in window if e.surprise}) / count,
                asking_clip=len({e.author for e in window if e.clip}),
                word=self._same_word(window, count, [windows[p] for p in past]),
            ))
        return spikes

    @staticmethod
    def _same_word(window: List[_Entry], people: int, past: List[List[_Entry]]) -> Optional[str]:
        """A word many people are writing now and were not writing before."""
        if people < MIN_SAME_WORD:
            return None
        said: Dict[str, Set[int]] = {}
        for entry in window:
            for word in entry.words:
                said.setdefault(word, set()).add(entry.author)
        counts = Counter({word: len(authors) for word, authors in said.items()})
        for word, count in counts.most_common(3):
            if count < MIN_SAME_WORD or count < SAME_WORD_SHARE * people:
                return None
            before = sum(len({e.author for e in w if word in e.words}) for w in past) / len(past)
            if count >= 5 * max(1.0, before):
                return word
        return None
