"""Reads a settings file and explains a typing mistake in one line."""
from pathlib import Path

import yaml


def read_yaml(path, problem):
    try:
        return yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except yaml.YAMLError as mistake:
        mark = getattr(mistake, "problem_mark", None)
        where = f" near line {mark.line + 1}" if mark else ""
        raise problem(f"{Path(path).name}: cannot be read, there is a typing mistake{where} ({getattr(mistake, 'problem', None) or mistake})") from mistake
