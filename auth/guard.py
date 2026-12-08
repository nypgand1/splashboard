# -*- coding: utf-8 -*-
"""Shared admin role checks. Imports only from auth.*."""
from auth.config import load_config
from auth.current import get as current_principal
from auth.store import StoreUnavailable, get_store

DENIAL_MESSAGE = "You don't have access to this page."


def viewer_role():
    """Return the current principal's role.

    When auth storage is configured (Fly or AUTH_DB_PATH), a missing principal
    fails closed (None). Only storage-less offline/unit runs treat a missing
    principal as 'admin'.
    """
    user = current_principal()
    if user is None:
        cfg = load_config()
        return None if (cfg.fly or cfg.db_path) else 'admin'
    return getattr(user, 'role', None)


def is_admin():
    """Return True only when the active viewer has the admin role."""
    return viewer_role() == 'admin'


def check_admin_db():
    """Verify the current principal against live SQLite role_for(email)."""
    user = current_principal()
    if user is None or not getattr(user, 'email', None):
        return None, 'denied'
    try:
        role = get_store().role_for(user.email)
    except StoreUnavailable:
        return None, 'down'
    if role != 'admin':
        return None, 'denied'
    return user.email, None
