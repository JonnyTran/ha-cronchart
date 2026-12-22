import pytest


@pytest.fixture(autouse=True)
def _database(monkeypatch, tmp_path):
    # the test config directory is shared and inside site-packages
    monkeypatch.setattr(
        "custom_components.cronchart.db.FILE", str(tmp_path / "cronchart.db")
    )
