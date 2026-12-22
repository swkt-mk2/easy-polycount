# SPDX-License-Identifier: GPL-3.0-or-later
"""Easy Polycount - Per-object polygon count list and budget checker for Blender."""

from . import counting, handlers, ops, props, translations, ui

__all__ = (
    "counting",
    "handlers",
    "ops",
    "props",
    "register",
    "translations",
    "ui",
    "unregister",
)


def register() -> None:
    translations.register_translations()
    props.register_props()
    ops.register_ops()
    ui.register_ui()
    handlers.register_handlers()


def unregister() -> None:
    handlers.unregister_handlers()
    ui.unregister_ui()
    ops.unregister_ops()
    props.unregister_props()
    translations.unregister_translations()
