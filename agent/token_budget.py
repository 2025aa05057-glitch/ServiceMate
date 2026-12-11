"""Context budget (Task 4e).

Every prompt is assembled from named sections. ``PromptBudget.fit`` keeps the prompt
within CONTEXT_BUDGET - REPLY_RESERVE tokens and reports how many tokens each section
used and exactly what was cut. Two strategies are implemented so they can be compared:

  priority     - cut the least important section first, one item at a time
                 (oldest history line, lowest-ranked memory fact, older tool results),
                 and shorten long items before dropping required content.
  drop_oldest  - naive baseline: drop the oldest history lines first, then truncate
                 whatever section is largest.

Token counts here are estimates (about 4 characters per token for Latin script,
fewer for Devanagari). The real counts reported by the provider are logged with
each llm_call event and are the numbers used in the report.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from config import settings
from logging_utils import log_event, preview

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")


def estimate_tokens(text: str | None) -> int:
    if not text:
        return 0
    devanagari = len(DEVANAGARI_RE.findall(text))
    return math.ceil((len(text) - devanagari) / 4 + devanagari / 1.5)


@dataclass
class Section:
    name: str
    items: list[str] = field(default_factory=list)
    priority: int = 5          # higher = more important, cut later
    required: bool = False     # never removed entirely (may still be shortened)
    joiner: str = "\n"

    def text(self) -> str:
        return self.joiner.join(i for i in self.items if i)

    def tokens(self) -> int:
        return estimate_tokens(self.text())


class PromptBudget:
    def __init__(self, total: int | None = None, reserve: int | None = None, strategy: str | None = None):
        self.total = total or settings.context_budget
        self.reserve = reserve or settings.reply_reserve
        self.strategy = strategy or settings.budget_strategy

    @property
    def limit(self) -> int:
        return self.total - self.reserve

    def fit(self, sections: list[Section], purpose: str = "") -> tuple[dict[str, str], dict]:
        cut: list[dict] = []

        def used() -> int:
            return sum(s.tokens() for s in sections)

        before = {s.name: s.tokens() for s in sections}
        if self.strategy == "drop_oldest":
            self._drop_oldest(sections, used, cut)
        else:
            self._priority(sections, used, cut)
        report = {
            "strategy": self.strategy, "total_budget": self.total, "reply_reserve": self.reserve,
            "limit": self.limit, "used": used(), "before": before,
            "by_section": {s.name: s.tokens() for s in sections}, "cut": cut, "over_budget": used() > self.limit,
        }
        if cut or report["over_budget"]:
            log_event("prompt_budget", purpose=purpose, strategy=self.strategy, limit=self.limit, used=report["used"],
                      by_section=report["by_section"], cut=cut, over_budget=report["over_budget"])
        return {s.name: s.text() for s in sections}, report

    def _shorten(self, section: Section, index: int, cut: list[dict]) -> bool:
        item = section.items[index]
        if estimate_tokens(item) <= 40:
            return False
        new = item[: len(item) // 2] + " ...[truncated]"
        cut.append({"section": section.name, "action": "truncated", "tokens_saved": estimate_tokens(item) - estimate_tokens(new)})
        section.items[index] = new
        return True

    def _priority(self, sections, used, cut) -> None:
        while used() > self.limit:
            candidates = [s for s in sections if s.items and (not s.required or len(s.items) > 1)]
            if candidates:
                section = min(candidates, key=lambda s: s.priority)
                if len(section.items) > 1 or not section.required:
                    removed = section.items.pop(0)
                    cut.append({"section": section.name, "action": "dropped", "tokens": estimate_tokens(removed),
                                "what": preview(removed, 60)})
                    continue
            # only required single items left: shorten the largest one
            required = sorted((s for s in sections if s.items), key=lambda s: s.tokens(), reverse=True)
            if not any(self._shorten(s, len(s.items) - 1, cut) for s in required if s.name != "system"):
                break

    def _drop_oldest(self, sections, used, cut) -> None:
        history = next((s for s in sections if s.name == "history"), None)
        while used() > self.limit and history and history.items:
            removed = history.items.pop(0)
            cut.append({"section": "history", "action": "dropped", "tokens": estimate_tokens(removed),
                        "what": preview(removed, 60)})
        while used() > self.limit:
            largest = max((s for s in sections if s.items and s.name != "system"), key=lambda s: s.tokens(), default=None)
            if largest is None or not self._shorten(largest, len(largest.items) - 1, cut):
                break
