"""tools/render.py; the pictures need Chromium and the downloaded apexcharts-card."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import render  # noqa: E402

EXAMPLES = dict(
    re.findall(
        r"<!-- example:(\w+) -->\n```yaml\n(.*?)```",
        (ROOT / "README.md").read_text(),
        re.S,
    )
)
DATA = {
    "spending": {
        "items": [
            {"id": 1, "name": "Food", "spent": 410, "normal": 500},
            {"id": 2, "name": "Fun", "spent": 90, "normal": 60},
        ]
    },
    "budget": {"items": [{"id": 1, "amount": 600}]},
}


@pytest.mark.parametrize("name", EXAMPLES)
def test_examples_are_valid(name):
    render.document.check(render.document.parse(EXAMPLES[name]), "http://render.invalid")


async def test_snapshot_example():
    built = await render.build(EXAMPLES["snapshot"], DATA)
    assert built["card"]["variables"]["records"] == [
        {"name": "Food", "spent": 410, "normal": 500, "budget": 600},
        {"name": "Fun", "spent": 90, "normal": 60, "budget": None},
    ]


async def test_history_example():
    now = int(render.time.time() * 1000)
    quake = {"time": now, "mag": 5.6, "magType": "mb", "place": "sea"}
    data = {"metadata": {"title": "Q"}, "features": [{"properties": quake}]}
    built = await render.build(EXAMPLES["get"], data)
    assert built["rows"] == {"mb": [[now, 5.6, {"label": "sea"}]]}


async def test_statistics_example():
    rows = [
        {"id": "sensor.power", "start": f"2026-11-{day}T14:00:00-08:00", "mean": mean}
        for day, mean in (("02", 100), ("09", 300), ("10", 50))
    ]
    built = await render.build(EXAMPLES["statistics"], rows)
    records = built["card"]["variables"]["records"]
    assert {"day": "Mon", "hour": 14, "value": 200} in records
    assert {"day": "Tue", "hour": 14, "value": 50} in records


@pytest.mark.skipif(
    not render.APEX.exists() or not render.browsers(),
    reason="needs Chromium and apexcharts-card",
)
@pytest.mark.parametrize(
    ("edit", "code"), [(("", ""), 0), (("rows.map", "nope.map"), 1)]
)
def test_pictures(tmp_path, edit, code):
    chart, data = tmp_path / "chart.yaml", tmp_path / "data.json"
    chart.write_text(EXAMPLES["snapshot"].replace(*edit))
    data.write_text(json.dumps(DATA))
    command = [sys.executable, ROOT / "tools/render.py", chart, "--data", data]
    done = subprocess.run(
        [*command, "--width", "360,600", "-o", tmp_path], capture_output=True, text=True
    )
    assert done.returncode == code, done.stdout + done.stderr
    assert ("nope is not defined" in done.stdout) is bool(code)
    assert (tmp_path / "chart-600-dark.png").stat().st_size > 1000
