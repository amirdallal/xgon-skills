"""The README's steps say what a newcomer needs and meets, in the order they meet it. Standard library only."""
import re, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINK_TO_HEADING = re.compile(r"\]\(([^)\s#:]*)#([^)\s]+)\)")


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def anchors(text):
    """The anchors GitHub gives a file's headings: lower case, punctuation dropped, spaces turned into hyphens."""
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^#+ (.+)$", text, re.M)}


class ReadmeStepsTest(unittest.TestCase):
    def assert_in_order(self, text, *parts):
        at = 0
        for part in parts:
            found = text.find(part, at)
            self.assertGreaterEqual(found, 0, f"missing, or out of order: {part!r}")
            at = found + len(part)

    def test_quick_start_says_what_you_need_and_meet_in_order(self):
        # Without Git, or with an older Node.js, the installer stops. Enter installs nothing at the scanner question,
        # and starts another install at the find-skills one, which comes after the skills are in.
        self.assert_in_order(
            read("README.md"), "\n## Quick start\n", "Xgon account", "**1. Connect", "Node.js 22.20", "and Git",
            "npx skills add", "Enter cancels", "choose Yes", "`Installed 4 skills`", "`find-skills`", "choose No",
            "**3. Ask.**", "\n## ")

    def test_every_link_to_a_heading_finds_it(self):
        for doc in ("README.md", "CONTRIBUTING.md", "SECURITY.md"):
            for target, anchor in LINK_TO_HEADING.findall(read(doc)):
                with self.subTest(doc=doc, link=f"{target}#{anchor}"):
                    self.assertIn(anchor, anchors(read(target or doc)))

    def test_contributing_sends_you_to_the_tests(self):
        self.assertIn("(README.md#check-the-repo-yourself)", read("CONTRIBUTING.md"))
        self.assert_in_order(read("README.md"), "\n### Check the repo yourself\n",
                             "python -m unittest discover -s tests", "\n## ")


if __name__ == "__main__":
    unittest.main()
