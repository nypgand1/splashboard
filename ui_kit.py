# -*- coding: utf-8 -*-
import functools

from dash.exceptions import PreventUpdate

from auth.guard import is_admin as _is_admin
from ui.components import (
    EMPTY_GAME,
    EMPTY_GAME_LIVE,
    EMPTY_GAME_LIVE_NEXT,
    EMPTY_GAME_NEXT,
    EMPTY_HOME,
    EMPTY_HOME_FILTER,
    EMPTY_HOME_FILTER_NEXT,
    EMPTY_HOME_FILTER_TEAM_NEXT,
    EMPTY_HOME_NEXT,
    EMPTY_MATCHUPS,
    ERROR_GAME,
    ERROR_HOME,
    REFRESH_DELAYED,
    SCORE_COLOR,
    SCORE_FZ,
    SCORE_SLOT_STYLE,
    TEAM_NAME_PHONE_LIMIT,
    empty_state,
    error_alert,
    filter_cluster,
    filter_control,
    filter_pack,
    game_banner,
    icon,
    join_meta,
    last_update_line,
    loading_skeleton,
    matchup_line,
    matchup_score_parts,
    meta_cluster,
    score_well,
    shot_chart_paper,
    shot_court_column,
    sized_select,
    status_badge,
    team_name_lines,
    team_name_text,
    to_jsonable,
)


def require_admin(on_denied=None):
    """Guard a Dash server callback so non-admin principals fail closed."""

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if not _is_admin():
                if callable(on_denied):
                    return on_denied(*args, **kwargs)
                if on_denied is not None:
                    return on_denied
                raise PreventUpdate
            return fn(*args, **kwargs)

        return wrapper

    return decorator

