"""Namespace-independent XML helpers.

13F XML documents use several namespace prefixes (or none). Every lookup here
matches on the element's local name, case-insensitively, so parsing never
depends on namespaces.
"""

from __future__ import annotations

from collections.abc import Iterator
from io import BytesIO
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as SafeET


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse(data: bytes) -> Element:
    return SafeET.fromstring(data)


def root_name(data: bytes) -> str | None:
    """Local name of the document's root element, or None if it is not XML."""
    try:
        for _event, elem in SafeET.iterparse(BytesIO(data), events=("start",)):
            return local(elem.tag)
    except SafeET.ParseError:
        return None
    return None


def iter_named(root: Element, name: str) -> Iterator[Element]:
    wanted = name.lower()
    for elem in root.iter():
        if local(elem.tag) == wanted:
            yield elem


def find(root: Element, *path: str) -> Element | None:
    """Follow a path of local names, searching descendants at each step."""
    node: Element | None = root
    for name in path:
        if node is None:
            return None
        node = next(iter_named(node, name), None)
    return node


def text(root: Element, *path: str) -> str | None:
    node = find(root, *path)
    if node is None or node.text is None:
        return None
    value = node.text.strip()
    return value or None
