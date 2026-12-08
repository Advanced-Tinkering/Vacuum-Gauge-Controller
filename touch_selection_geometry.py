"""Content-sized geometry for embedded Qt touch selection panels.

Keep buttons tall enough to tap, use the available width for more columns when
it prevents scrolling, and only show a scroll area when the complete option
grid genuinely cannot fit into the host Settings window.
"""
from __future__ import annotations

from dataclasses import dataclass


# 88 px is a modest reduction from the 100 px buttons in V2.82.  A minimum
# column width remains essential for readable sensor and device names.
OPTION_HEIGHT = 88
OPTION_SPACING = 9
GRID_PADDING = 8
GRID_BORDER = 1
HEADER_HEIGHT = 36
FOOTER_HEIGHT = 50
OUTER_TOP = 12
OUTER_BOTTOM = 12
OUTER_HORIZONTAL = 16
OUTER_SPACING = 8
MIN_COLUMN_WIDTH = 210
PREFERRED_WIDTH = 430
SCROLLBAR_ALLOWANCE = 18


@dataclass(frozen=True)
class SelectionGeometry:
    columns: int
    rows: int
    panel_width: int
    panel_height: int
    content_height: int
    viewport_height: int
    scroll_needed: bool


def plan_selection_geometry(
    item_count: int,
    available_width: int,
    available_height: int,
    minimum_column_width: int = MIN_COLUMN_WIDTH,
) -> SelectionGeometry:
    """Plan a compact grid without sacrificing tap-target height.

    ``minimum_column_width`` can be increased from Qt font metrics when option
    names are long.  This avoids trading visible labels for extra columns.
    """
    if item_count < 1:
        raise ValueError("At least one selection item is required")
    if available_width < 100 or available_height < 120:
        raise ValueError("Host geometry is too small for a touch picker")
    if minimum_column_width < 1:
        raise ValueError("Column width must be positive")

    # Footer must stay outside the scrollable region and never overlap rows.
    vertical_overhead = (OUTER_TOP + HEADER_HEIGHT + 2 * OUTER_SPACING
                         + FOOTER_HEIGHT + OUTER_BOTTOM)
    viewport_budget = max(1, available_height - vertical_overhead)
    content_padding = 2 * (GRID_PADDING + GRID_BORDER)

    inside_width = max(1, available_width - 2 * OUTER_HORIZONTAL - content_padding)
    maximum_columns = max(1, (inside_width + OPTION_SPACING)
                          // (minimum_column_width + OPTION_SPACING))
    maximum_rows = max(1, (viewport_budget - content_padding + OPTION_SPACING)
                       // (OPTION_HEIGHT + OPTION_SPACING))

    # Prefer one column for short lists. For longer lists use just enough
    # columns to fit all options without scrolling, up to the width budget.
    desired_columns = (item_count + maximum_rows - 1) // maximum_rows
    columns = min(maximum_columns, desired_columns)
    rows = (item_count + columns - 1) // columns
    content_height = (content_padding + rows * OPTION_HEIGHT
                      + (rows - 1) * OPTION_SPACING)
    viewport_height = min(content_height, viewport_budget)
    scroll_needed = content_height > viewport_height

    if scroll_needed:
        # A vertical scrollbar occupies part of the grid's usable width.
        # Do not plan columns against pixels the scrollbar will later take.
        usable_with_scroll = max(1, inside_width - SCROLLBAR_ALLOWANCE)
        maximum_scroll_columns = max(1, (usable_with_scroll + OPTION_SPACING)
                                     // (minimum_column_width + OPTION_SPACING))
        if columns > maximum_scroll_columns:
            columns = maximum_scroll_columns
            rows = (item_count + columns - 1) // columns
            content_height = (content_padding + rows * OPTION_HEIGHT
                              + (rows - 1) * OPTION_SPACING)
            viewport_height = min(content_height, viewport_budget)
            scroll_needed = content_height > viewport_height

    desired_width = max(
        PREFERRED_WIDTH,
        2 * OUTER_HORIZONTAL + content_padding
        + columns * minimum_column_width + (columns - 1) * OPTION_SPACING
        + (SCROLLBAR_ALLOWANCE if scroll_needed else 0),
    )
    return SelectionGeometry(
        columns=columns,
        rows=rows,
        panel_width=min(available_width, desired_width),
        panel_height=min(available_height, vertical_overhead + viewport_height),
        content_height=content_height,
        viewport_height=viewport_height,
        scroll_needed=scroll_needed,
    )
