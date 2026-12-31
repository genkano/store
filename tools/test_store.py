import json
import unittest
from pathlib import Path

import store

COMMIT = "a" * 40
LISTING = {"repository": "ana/lampes", "path": "extensions/lampes", "version": "1.2.0", "commit": COMMIT, "maintainers": ["ana"]}
PLAIN = {"read": ["temperature"], "control": ["power"], "network": [], "place": False}


def listing(**changes):
    return {**LISTING, **changes}


def review(person, state="APPROVED", commit=COMMIT):
    return {"user": {"login": person}, "state": state, "commit_id": commit}


class Rules(unittest.TestCase):
    def test_a_listing_is_checked(self):
        self.assertEqual(store.read_listing(json.dumps(LISTING)), LISTING)
        for field, wrong in [
            ("repository", "ana/lampes; rm"), ("repository", "ana"), ("repository", "-ana/x"), ("path", "../x"),
            ("path", "/x"), ("path", "a/../b"), ("path", "-x"), ("version", "1.2"), ("version", "01.0.0"),
            ("version", "1.0.0\n"), ("commit", "main"), ("maintainers", []), ("maintainers", "ana"), ("plus", "x"),
        ]:  # fmt: skip
            with self.subTest(field=field, wrong=wrong), self.assertRaises(store.Refused):
                store.read_listing(json.dumps(listing(**{field: wrong})))

    def test_a_recovered_catalog_only_offers_published_programs(self):
        catalog = {"extensions": [{"manifest": {"id": "lampes", "version": "1.2.0"}}]}
        self.assertTrue(store.complete(catalog, {"lampes-1.2.0.wasm", "autre-1.0.0.wasm"}))
        self.assertFalse(store.complete(catalog, {"lampes-1.1.0.wasm"}))

    def test_a_request_changes_one_thing(self):
        self.assertEqual(store.what_changes([("extensions/a.json", "added")]), ("extension", "a"))
        self.assertEqual(store.what_changes([("extensions/a.json", "removed")]), ("withdrawal", "a"))
        self.assertEqual(store.what_changes([("reviewers.json", "modified"), ("README.md", "modified")]), ("rules", None))
        for files in [
            [("extensions/a.json", "added"), ("extensions/b.json", "modified")],
            [("extensions/a.json", "modified"), ("reviewers.json", "modified")],
            [("extensions/a.json", "renamed"), ("extensions/b.json", "removed")],
            [("extensions/a/b.json", "added")],
            [("extensions/A.json", "added")],
        ]:
            with self.subTest(files=files), self.assertRaises(store.Refused):
                store.what_changes(files)

    def test_what_is_sensitive(self):
        why = store.why_sensitive
        self.assertEqual(why(listing(version="1.3.0"), LISTING, PLAIN, PLAIN, "Ana"), [])
        less = {**PLAIN, "control": []}
        self.assertEqual(why(LISTING, LISTING, less, PLAIN, "ana"), [])
        for new, base, permissions, before, author in [
            (LISTING, None, PLAIN, None, "ana"),
            (LISTING, LISTING, PLAIN, None, "ana"),
            (LISTING, LISTING, PLAIN, less, "ana"),
            (LISTING, LISTING, PLAIN, PLAIN, "eve"),
            (listing(maintainers=["ana", "eve"]), LISTING, PLAIN, PLAIN, "ana"),
            (listing(repository="eve/lampes"), LISTING, PLAIN, PLAIN, "ana"),
        ]:
            self.assertEqual(len(why(new, base, permissions, before, author)), 1)
        for right, value in [
            ("read", ["occupancy"]), ("control", ["lock"]), ("network", ["https://a.example"]), ("mqtt", ["a/#"]),
            ("place", True), ("matter", True), ("esphome", True), ("automation", True),
            ("local", {"service": "_a._tcp", "ports": [80]}), ("later", True),
        ]:  # fmt: skip
            asked = {right: value}
            self.assertEqual(len(why(LISTING, LISTING, asked, asked, "ana")), 1, right)

    def test_a_wider_local_access_is_a_new_permission(self):
        local = lambda *ports: {"local": {"service": "_a._tcp", "ports": list(ports)}}
        reasons = store.why_sensitive(LISTING, LISTING, local(80, 81), local(80), "ana")
        self.assertTrue(reasons[0].startswith("nouvelle permission : local"))

    def test_who_agreed(self):
        team = ["Lea", "max", "ana"]
        agreed = lambda *reviews: store.approvals(reviews, team, ["ana"], COMMIT)
        self.assertEqual(agreed(review("lea"), review("max"), review("ana"), review("eve")), ({"lea", "max"}, set()))
        self.assertEqual(agreed(review("lea", commit="b" * 40)), (set(), set()))
        self.assertEqual(agreed(review("lea"), review("lea", "COMMENTED")), ({"lea"}, set()))
        self.assertEqual(agreed(review("lea"), review("lea", "CHANGES_REQUESTED")), (set(), {"lea"}))
        self.assertEqual(agreed(review("lea"), review("lea", "DISMISSED")), (set(), set()))

    def test_how_many_must_agree(self):
        wanted = lambda kind, author: store.needed(kind, author, ["lea"], ["ana"])
        self.assertEqual([wanted(kind, "eve") for kind in ("simple", "withdrawal", "sensitive", "rules", "?")], [0, 1, 2, 2, 2])
        self.assertEqual([wanted("withdrawal", author) for author in ("Lea", "ana")], [0, 0])

    def test_a_withdrawn_program_is_stopped_until_accepted_again(self):
        offer = lambda name, program: {"manifest": {"id": name, "version": "1.0.0"}, "sha256": program}
        catalog = {"extensions": [offer("a", "a2"), offer("b", "b1")], "programs": {"a": ["a1", "a2"], "b": ["b1"]}}
        store.withdraw(catalog, {"b"})
        self.assertEqual([o["sha256"] for o in catalog["extensions"]], ["b1"])
        self.assertEqual((catalog["withdrawn"], catalog["programs"]), (["a1", "a2"], {"b": ["b1"]}))
        store.withdraw(catalog, {"a", "b"})
        store.record(catalog, "a", offer("a", "a2"))
        self.assertEqual((catalog["withdrawn"], catalog["programs"]["a"]), (["a1"], ["a2"]))
        empty = {"extensions": []}
        store.withdraw(empty, set())
        self.assertEqual(empty, {"extensions": [], "withdrawn": [], "programs": {}})

    def test_badges(self):
        self.assertEqual(store.badge(listing(repository="Genkano/genkano"), set()), "official")
        self.assertEqual(store.badge(listing(repository="Genkano-x/genkano"), {"lea"}), "checked")
        self.assertEqual(store.badge(LISTING, {"lea", "max"}), "verified")

    def test_licenses(self):
        for good in ["MIT", "MIT OR Apache-2.0", "MIT/Apache-2.0", "Proprietary OR MIT", "MIT AND ISC"]:
            store.check_license(good)
        for bad in ["Proprietary", "MIT AND Proprietary", "", None, {}]:
            with self.subTest(bad=bad), self.assertRaises(store.Refused):
                store.check_license(bad)

    def test_this_store_is_well_written(self):
        for file in Path(store.ROOT, "extensions").iterdir():
            self.assertEqual(store.what_changes([(f"extensions/{file.name}", "added")])[1], file.stem)
            store.read_listing(file.read_text())
        self.assertTrue(store.reviewers())


if __name__ == "__main__":
    unittest.main()
