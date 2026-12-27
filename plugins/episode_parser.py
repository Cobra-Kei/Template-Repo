"""Read explicit season and episode labels from an incoming media filename.

Season and episode are intentionally independent: matching "Season 02" must
never stop a later "Episode 23" from being read.
"""

import re


# The long labels must be checked before the shorter E/EP labels.
# Accept spaces, dots, underscores, dashes and punctuation between a label
# and its number (e.g. "Episode 23", "EP_23", "E-23").
_EPISODE_LABEL_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:episodes?|eps?|e)"
    r"[\s._:#=\-–—]*[\[(]?\s*(\d{1,5})(?!\d)",
    re.IGNORECASE,
)
_POUND_EPISODE_RE = re.compile(
    r"£[\s._:#=\-–—]*[\[(]?\s*(\d{1,5})(?!\d)"
)
_SEASON_LABEL_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:season|s)[\s._:#=\-–—]*(\d{1,3})(?!\d)",
    re.IGNORECASE,
)
# The E in S02E23 is directly preceded by a number, so it deliberately does
# not match the standalone episode regex above.
_COMPACT_SEASON_EPISODE_RE = re.compile(
    r"(?<![A-Za-z0-9])s(\d{1,3})e(?:p(?:isode)?)?(\d{1,5})(?!\d)",
    re.IGNORECASE,
)


def read_season_episode(file_name: str) -> tuple[str | None, str | None]:
    """Return season and episode as zero-padded strings, or None if unknown.

    Episode numbers are read ONLY from explicit E/EP/Episode/£ labels (also
    accepting combined S02E23 form), not loose numbers, quality or season.
    """
    name = str(file_name or "")
    compact = _COMPACT_SEASON_EPISODE_RE.search(name)
    season_match = _SEASON_LABEL_RE.search(name)
    episode_candidates = []

    for pattern in (_EPISODE_LABEL_RE, _POUND_EPISODE_RE):
        episode_candidates.extend((m.start(), m.group(1)) for m in pattern.finditer(name))
    if compact:
        episode_candidates.append((compact.start() + compact.group(0).lower().find("e"), compact.group(2)))

    # If several explicit episode labels exist, use the first in the filename.
    episode = min(episode_candidates, key=lambda item: item[0])[1] if episode_candidates else None
    season = season_match.group(1) if season_match else (compact.group(1) if compact else None)
    return (season.zfill(2) if season is not None else None,
            episode.zfill(2) if episode is not None else None)
