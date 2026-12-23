"""Rewrites chart YAML from older formats; comments and layout stay.

To change the format, add a function to MIGRATIONS and a case to test_migrate.py.
It gets the document's keys and yields (node, new text). Stored charts pass through
here at every start, and new ones before validation, so it must skip a chart that
already has the new form.
"""

from collections.abc import Iterator

import yaml
from homeassistant.util import slugify

type Keys = dict[str, tuple[yaml.Node, yaml.Node]]
type Edits = Iterator[tuple[yaml.Node, str]]


def _keys(node: yaml.Node) -> Keys:
    if not isinstance(node, yaml.MappingNode):
        return {}
    return {k.value: (k, v) for k, v in node.value if isinstance(k, yaml.ScalarNode)}


def _name_to_chart(chart: Keys) -> Edits:
    if "chart" in chart or "name" not in chart:
        return
    key, value = chart["name"]
    if value.tag == "tag:yaml.org,2002:str":
        yield key, "chart"
        if (slug := slugify(value.value)) != value.value:
            yield value, f'"{slug}"'


def _resource_to_path(chart: Keys) -> Edits:
    requests = _keys(chart["requests"][1]) if "requests" in chart else {}
    for request in (chart, *(_keys(value) for _, value in requests.values())):
        if "resource" in request and "path" not in request:
            yield request["resource"][0], "path"


# shortcut: old formats are told by their keys; add a version key to the YAML
# before a key is ever reused with another meaning
MIGRATIONS = (_name_to_chart, _resource_to_path)


def upgrade(text: str) -> str:
    """The chart in the current format; text that is not YAML is returned as it is."""
    for migration in MIGRATIONS:
        try:
            edits = list(migration(_keys(yaml.compose(text, yaml.SafeLoader))))
        except (yaml.YAMLError, ValueError):
            return text
        # by position, as an aliased node comes up more than once
        spans = {n.start_mark.index: (n.end_mark.index, n.style, new) for n, new in edits}
        for start, (end, style, new) in sorted(spans.items(), reverse=True):
            # JSON has no space after the colon, which only a quoted key allows
            quote = style if style in ("'", '"') and new[0] != '"' else ""
            text = f"{text[:start]}{quote}{new}{quote}{text[end:]}"
    return text
