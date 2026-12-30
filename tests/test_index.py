import json
import tempfile
import unittest
from pathlib import Path

from pustaka.core import (
    INDEX_LIMIT,
    PAGE_LIMIT,
    SEARCH_LIMIT,
    Wiki,
    initialize,
)


class CompactIndex(unittest.TestCase):
    """The index grows with topics, not with documents, and never past INDEX_LIMIT."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "kb"
        initialize(self.root, "Harbor")
        self.wiki = Wiki(self.root)

    def page(self, folder, key, meta, body="Open on Saturday. " * 30):
        path = self.root / "wiki" / folder / f"{key}.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"---\nid: {key}\n{meta}\n---\n\n# Title {key}\n\n{body}\n")
        with (self.root / "wiki/index.md").open("a") as index:
            index.write(f"- [Title {key}]({folder}/{key}.md)\n")

    def source(self, n, **options):
        self.page(
            "sources",
            f"src-{n}",
            f"type: source\nprovider: local\nsource_id: '{n}'\nlocator: '{n}'\n"
            "revision: null\nchecked: '2026-01-01'\nstatus: current",
            **options,
        )

    def topic(self, n, sources, status="current"):
        links = " ".join(f"[{s}](../sources/{s}.md)" for s in sources)
        self.page(
            "topics",
            f"topic-{n}",
            f"type: topic\nsources: [{', '.join(sources)}]\n"
            f"updated: '2026-01-01'\nstatus: {status}",
            body=f"{links} " + "Visitors arrive early. " * 20,
        )

    def index(self):
        return self.wiki.query("index")

    def problems(self):
        return " / ".join(h["problem"] for h in self.index().get("health", []))

    def test_small_wiki_is_complete_and_healthy(self):
        self.source(1)
        self.source(2)
        self.topic(1, ["src-1"])
        index = self.index()
        self.assertEqual([p["id"] for p in index["pages"]], ["topic-1"])
        self.assertNotIn("etag", index["pages"][0])
        self.assertFalse(index["pages"][0]["excerpt"].startswith("# "))
        self.assertEqual(index["sources"]["total"], 2)
        self.assertEqual(
            index["sources"]["not_in_any_page"], [{"id": "src-2", "title": "Title src-2"}]
        )
        self.assertNotIn("health", index)
        self.assertNotIn("more", index)

    def test_used_sources_add_almost_nothing(self):
        self.source(0)
        self.topic(1, ["src-0"])
        before = self.index()
        for n in range(1, 40):
            self.source(n)
        self.topic(2, [f"src-{n}" for n in range(1, 40)])
        after = self.index()
        self.assertEqual(after["sources"], {"total": 40, "not_in_any_page": []})
        self.assertEqual(len(after["pages"]), len(before["pages"]) + 1)

    def test_never_past_the_limit(self):
        for n in range(300):
            self.source(n)
        for n in range(200):
            self.topic(n, [f"src-{n}"], "stale" if n == 150 else "current")
        index = self.index()
        self.assertLessEqual(len(json.dumps(index, ensure_ascii=False)), INDEX_LIMIT)
        self.assertEqual(index["pages"][0]["id"], "topic-150")
        self.assertGreater(len(index["pages"]), 20)
        self.assertIn("search", index["more"])
        for problem in ("stale", "no page uses 100", "too many pages", "index.md"):
            self.assertIn(problem, self.problems())

    def test_long_cards_are_reported(self):
        self.source(1, body="word " * PAGE_LIMIT)
        self.assertIn("1 source cards are longer", self.problems())
        self.assertEqual(self.index()["health"][0]["ids"], ["src-1"])

    def test_search_is_capped_and_prefers_pages(self):
        for n in range(20):
            self.source(n, body="Visitors arrive early.")
        self.topic(1, ["src-1"])
        found = self.wiki.query("search", "visitors")
        self.assertEqual(len(found["results"]), SEARCH_LIMIT)
        self.assertEqual(found["results"][0]["id"], "topic-1")
        self.assertIn("11 weaker matches", found["more"])


if __name__ == "__main__":
    unittest.main()
