from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field


@dataclass
class Insight:
    kind: str                 # baseline | hrv | load | lag_correlation | weekday | change_point | illness | trend | quality
    metric: str
    title: str
    text: str
    severity: str = "info"    # info | positive | watch | alert
    confidence: str = "n/a"   # strong | suggestive | descriptive | low | n/a
    n: int | None = None
    effect: float | None = None
    ci: tuple[float, float] | None = None
    window: str = ""
    evidence: dict = field(default_factory=dict)
    caveats: list[str] = field(default_factory=list)
    key: str = ""             # disambiguator for the stable id

    @property
    def id(self) -> str:
        raw = f"{self.kind}|{self.metric}|{self.key or self.title}"
        return hashlib.sha1(raw.encode()).hexdigest()[:12]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["id"] = self.id
        return d


@dataclass
class Recommendation:
    priority: int             # 1 = highest
    title: str
    detail: str
    category: str             # today | week | recovery | load | sleep | goal | safety
    based_on: list[str] = field(default_factory=list)  # insight ids / factor names

    def to_dict(self) -> dict:
        return asdict(self)
