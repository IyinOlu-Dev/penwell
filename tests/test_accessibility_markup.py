"""Guard the editor heading and owner-only action landmark without a database."""

from html.parser import HTMLParser
from pathlib import Path
import unittest


class Markup(HTMLParser):
    """Collect each start tag, its attributes, and current ancestors."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
            "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self, filename):
        super().__init__()
        self.elements = []
        self.stack = []
        path = Path(__file__).resolve().parents[1] / "frontend" / filename
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        element = (tag, dict(attrs))
        self.elements.append((element, tuple(self.stack)))
        if tag not in self.VOID:
            self.stack.append(element)

    def handle_endtag(self, tag):
        # The fixture uses explicit end tags for non-void elements.
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()


class AccessibilityMarkupTests(unittest.TestCase):
    def test_editor_has_heading_in_replaceable_editor_panel(self):
        elements = Markup("create-post.html").elements
        headings = [(attrs, ancestors) for (tag, attrs), ancestors in elements
                    if tag == "h1"]
        self.assertEqual(len(headings), 1)
        attrs, ancestors = headings[0]
        self.assertIn("visually-hidden", attrs.get("class", "").split())
        self.assertIn("main", [tag for tag, _ in ancestors])
        # showProblem() replaces this panel with its own h1.
        self.assertIn("editor", [a.get("id") for _, a in ancestors])

    def test_owner_actions_have_named_region_hidden_until_owner_loaded(self):
        elements = Markup("post.html").elements
        owner = [(tag, attrs) for (tag, attrs), _ in elements
                 if attrs.get("id") == "owner-bar"]
        self.assertEqual(len(owner), 1)
        tag, attrs = owner[0]
        self.assertEqual(tag, "section")
        self.assertEqual(attrs.get("aria-label"), "Your post")
        self.assertIn("hidden", attrs)


if __name__ == "__main__":
    unittest.main()
