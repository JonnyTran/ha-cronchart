import json

import pytest

from custom_components.cronchart.migrate import upgrade


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("name: My API # a\nx: 1\n", 'chart: "my_api" # a\nx: 1\n'),
        ("name: same\n", "chart: same\n"),
        ("name: '7'\n", "chart: '7'\n"),
        ("name: 7!\n", 'chart: "7"\n'),
        ("# resource: x\r\nresource: /a # b\r\n", "# resource: x\r\npath: /a # b\r\n"),
        ('{"resource":"/a","name":"A b"}', '{"path":"/a","chart":"a_b"}'),
        (
            "requests:\n  é: {resource: /é, params: {resource: 1}}\n  b:\n    resource: /b\n",
            "requests:\n  é: {path: /é, params: {resource: 1}}\n  b:\n    path: /b\n",
        ),
        (
            "requests: {a: &a {resource: /a}, b: *a, c: {<<: *a, timeout: 1}}",
            "requests: {a: &a {path: /a}, b: *a, c: {<<: *a, timeout: 1}}",
        ),
    ],
)
def test_upgrade(old, new):
    assert upgrade(old) == new
    assert upgrade(new) == new


@pytest.mark.parametrize(
    "text",
    [
        "", "a: [", "- 1", "text", "name: 1", "requests: 1", "requests: {a: 1}",
        "chart: a\nname: b", "resource: /a\npath: /b", "card: {resource: 1, name: 2}",
        json.dumps({"payload": {"resource": 1}}), "? [1]\n: 2", "a: \x00",
    ],
)
def test_left_alone(text):
    assert upgrade(text) == text
