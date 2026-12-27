from pathlib import Path

import pytest
from test_report import CONFIG, NOW, REGISTRY, SLUG, Web

from cdspoly import cli


@pytest.fixture
def home(tmp_path):
    (tmp_path / "config.yaml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "registry.yaml").write_text(REGISTRY, encoding="utf-8")
    return tmp_path


@pytest.fixture
def report(home, capsys):
    def run(*arguments, web=None, now=NOW):
        code = cli.main(["report", *(arguments or [SLUG])], home=home, fetch=web or Web(), clock=lambda: now)
        out, err = capsys.readouterr()
        return code, out, err
    return run
