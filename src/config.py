"""Load and access project configuration from config.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """
    Load YAML configuration file.

    Parameters
    ----------
    config_path : str | Path | None
        Path to config.yaml. Defaults to project root config.yaml.

    Returns
    -------
    dict
        Parsed configuration dictionary.
    """
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def resolve_path(config: dict[str, Any], key: str, section: str = "data") -> Path:
    """
    Resolve a configured relative path to an absolute project path.

    Parameters
    ----------
    config : dict
        Full configuration dict.
    key : str
        Key under the section, e.g. 'raw_data_dir'.
    section : str
        Config section name.

    Returns
    -------
    Path
        Absolute path under project root.
    """
    rel = config[section][key]
    return PROJECT_ROOT / rel
