"""Shared validation for Traveller.AI travel-theme selections."""

from __future__ import annotations

from typing import Iterable


def resolve_theme_selection(
    available_themes: Iterable[str],
    selected_themes: Iterable[str] | None = None,
    *,
    mix_all: bool = False,
) -> tuple[list[str], str]:
    """Return a validated theme list and its selection mode.

    ``mix_all`` is mutually exclusive with individual selections and resolves
    to the complete available theme list. The planner still decides which
    themes are relevant from the researched destination inventory.
    """
    options = []
    seen = set()
    for item in available_themes or []:
        if not isinstance(item, str):
            continue
        theme = item.strip()
        key = theme.casefold()
        if theme and key not in seen:
            options.append(theme)
            seen.add(key)

    if mix_all:
        return options, "mix_all"

    selected = []
    selected_seen = set()
    allowed = {theme.casefold(): theme for theme in options}
    for item in selected_themes or []:
        if not isinstance(item, str):
            continue
        theme = allowed.get(item.strip().casefold())
        if theme and theme.casefold() not in selected_seen:
            selected.append(theme)
            selected_seen.add(theme.casefold())

    return selected, "personalised" if selected else "balanced"
