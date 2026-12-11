"""Optional ``[report]`` configuration defaults for ``rere report``.

The location is ``$XDG_CONFIG_HOME/rere/config.ini`` or, without
``XDG_CONFIG_HOME``, ``~/.config/rere/config.ini``.  ``--config PATH``
selects one explicit file instead; a missing or broken explicit file is
an error, never a silent fallback.  Only the ``[report]`` section with
only ``user`` and ``result`` keys is accepted.  Nothing here touches
credentials: ``user`` is only the author text shown in results.
"""

from __future__ import annotations

import configparser
import os
from pathlib import Path

SECTION = "report"
ALLOWED_KEYS = ("user", "result")


class ConfigError(ValueError):
    """A configuration problem that must stop the command with exit 2."""


def default_config_path() -> Path:
    """Return the default config location, honoring XDG_CONFIG_HOME.

    The XDG spec requires an absolute path; a relative (including empty)
    value is invalid and ignored, so the ~/.config fallback applies.
    """
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and os.path.isabs(xdg):
        return Path(xdg) / "rere" / "config.ini"
    return Path.home() / ".config" / "rere" / "config.ini"


def load_report_defaults(config_path: str | None = None):
    """Return ``(user, result)`` defaults; ``(None, None)`` without a file."""
    if config_path is not None:
        path = Path(config_path)
        if not path.is_file():
            raise ConfigError(
                f"config file {path} does not exist; an explicit --config "
                "is never a silent fallback to another location"
            )
    else:
        path = default_config_path()
        if not path.is_file():
            return None, None
    return _read_defaults(path)


def _read_defaults(path: Path):
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with path.open("r", encoding="utf-8") as source:
            parser.read_file(source)
    except (configparser.Error, OSError, UnicodeDecodeError) as err:
        raise ConfigError(f"could not read config file {path}: {err}") from err

    if parser.defaults():
        raise ConfigError(
            f"config file {path}: [DEFAULT] keys are inherited into every "
            "section; only the [report] section is allowed"
        )

    for section in parser.sections():
        if section != SECTION:
            raise ConfigError(
                f"config file {path}: only the [{SECTION}] section is allowed, "
                f"found [{section}]"
            )

    user = result = None
    if parser.has_section(SECTION):
        for key in parser[SECTION]:
            if key not in ALLOWED_KEYS:
                raise ConfigError(
                    f"config file {path}: [{SECTION}] does not allow key "
                    f"{key!r}; only 'user' and 'result' are allowed"
                )
        user = parser.get(SECTION, "user", fallback=None)
        user = user.strip() or None if user else None
        result = parser.get(SECTION, "result", fallback=None)
        result = result.strip() or None if result else None
    return user, result
