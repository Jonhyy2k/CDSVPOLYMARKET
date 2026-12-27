from pathlib import Path

import pytest
from fake_claude import KEY
from test_report import CONFIG, NOW, REGISTRY, SLUG, Web

from cdspoly import cli


@pytest.fixture(autouse=True)
def no_real_key(monkeypatch):
    """João's own key is set in Windows. A test may never use it."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture
def home(tmp_path):
    (tmp_path / "config.yaml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "registry.yaml").write_text(REGISTRY, encoding="utf-8")
    return tmp_path


@pytest.fixture
def report(home, capsys):
    def run(*arguments, web=None, now=NOW, claude=None):
        """Without `claude` there is no key, so the report is made without it."""
        more = dict(connect=claude.connect, key=KEY) if claude else {}
        code = cli.main(["report", *(arguments or [SLUG])], home=home, fetch=web or Web(), clock=lambda: now, **more)
        out, err = capsys.readouterr()
        return code, out, err
    return run
