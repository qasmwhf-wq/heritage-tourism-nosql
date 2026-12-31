"""Option 10 acceptance tests. Default: offline fixtures. --live: actual read-only MongoDB."""
import argparse
from collections import Counter
import io
from contextlib import redirect_stdout
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

from recommendations import recommend_from_rows, recommend_for_visitor, show_recommendations

import hashlib

BASELINE_HASH = "d66f1beb7b3ec165c7e1d5693b88fd8c6bde013acf900af21cb9bca199b29c60"
EDITS = (
    ("from setup_redis import DEFAULT_TTL, SitePageCache\n",
     "from setup_redis import DEFAULT_TTL, SitePageCache\nfrom recommendations import show_recommendations\n"),
    ("  9. Compare query execution with and without indexes\n  0. Exit\n",
     "  9. Compare query execution with and without indexes\n 10. Recommended heritage sites based on similar visitors (BONUS)\n  0. Exit\n"),
    ('            elif choice == "9":\n                index_comparison_menu(service)\n            else:',
     '            elif choice == "9":\n                index_comparison_menu(service)\n            elif choice == "10":\n                show_recommendations(service, read_identifier("Visitor ID (e.g. V001): ", r"V[0-9]{3}"))\n            else:'),
    ('                print("Invalid option. Select a number from 0 to 9.")',
     '                print("Invalid option. Select a number from 0 to 10.")'),
)


def digest(text):
    return hashlib.sha256(text.replace("\r\n", "\n").rstrip("\n").encode("utf-8")).hexdigest()


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("Expected exactly one patch anchor.")
    return text.replace(old, new, 1)


def patched(text):
    if digest(text) != BASELINE_HASH:
        raise ValueError("cli.py does not exactly match the verified Option 9 baseline.")
    newline = "\r\n" if "\r\n" in text else "\n"
    for old, new in EDITS:
        text = replace_once(text, old.replace("\n", newline), new.replace("\n", newline))
    compile(text, "cli.py", "exec")
    return text


def reverse_patch(text):
    newline = "\r\n" if "\r\n" in text else "\n"
    for old, new in reversed(EDITS):
        text = replace_once(text, new.replace("\n", newline), old.replace("\n", newline))
    if digest(text) != BASELINE_HASH:
        raise ValueError("CLI differs from the verified baseline beyond Option 10.")
    return text


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def run_case(name, function):
    function()
    print(f"{name}: PASS")


def pairs(result):
    return [(r["site_id"], r["support"]) for r in result.recommendations]


def reference(visitor_id, visitors, bookings, sites):
    """Independent brute-force reference: sets of (visitor, site) tuples."""
    valid_visitors = {v["visitor_id"] for v in visitors}
    valid_sites = {s["site_id"] for s in sites}
    if visitor_id not in valid_visitors:
        return "not_found", (), 0, []
    visits = {(b["visitor_id"], b["site_id"]) for b in bookings
              if b["status"] == "completed"}
    own = tuple(sorted(s for v, s in visits if v == visitor_id))
    if not own:
        return "cold_start", (), 0, []
    peers = {v for v in valid_visitors if v != visitor_id and
             any((v, s) in visits for s in own)}
    if not peers:
        return "no_peers", own, 0, []
    candidates = [(s, sum((v, s) in visits for v in peers))
                  for s in sorted(valid_sites - set(own))]
    ranked = sorted((item for item in candidates if item[1] > 0),
                    key=lambda item: (-item[1], item[0]))[:5]
    return ("ok" if ranked else "no_candidates"), own, len(peers), ranked


def compare(result, expected):
    check((result.status, result.visited, result.similar_visitors, pairs(result)) == expected,
          "Independent reference mismatch.")


def row(vid, sid, status="completed"):
    return {"visitor_id": vid, "site_id": sid, "status": status}


def fixture():
    visitors = [{"visitor_id": f"V{i:03d}"} for i in range(1, 9)]
    sites = [{"site_id": f"S{i:03d}", "name": f"Site {i}", "city": "Test"}
             for i in range(1, 12)]
    bookings = [
        row("V001", "S001"), row("V001", "S002"),
        row("V002", "S001"), row("V002", "S002"),
        row("V002", "S003"), row("V002", "S003"), row("V002", "S004"),
        row("V002", "S005"), row("V002", "S006"), row("V002", "S007"),
        row("V002", "S008"), row("V002", "S009", "confirmed"),
        row("V003", "S002"), row("V003", "S003"), row("V003", "S004"),
        row("V003", "S010", "cancelled"),
        row("V004", "S001", "cancelled"),  # cold start
        row("V005", "S011"),               # no peers
        row("V006", "S010"), row("V007", "S010"),  # no new sites
        row("V008", "S009", "confirmed"),
    ]
    return visitors, bookings, sites


class ReadOnlyCollection:
    """No write methods; test adapter's actual query filters and projections."""
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    def find(self, query, projection):
        self.queries.append((query, projection))
        return [{k: r[k] for k, flag in projection.items() if flag and k in r}
                for r in self.rows if all(r.get(k) == v for k, v in query.items())]


def offline_tests():
    visitors, bookings, sites = fixture()
    def rec(vid="V001"):
        return recommend_from_rows(vid, visitors, bookings, sites)
    expected = [("S003", 2), ("S004", 2), ("S005", 1), ("S006", 1), ("S007", 1)]
    run_case("Valid visitor, deterministic top five", lambda: check(pairs(rec()) == expected, "rank"))
    run_case("Independent reference for every fixture visitor", lambda: [
        compare(rec(v["visitor_id"]), reference(v["visitor_id"], visitors, bookings, sites))
        for v in visitors])
    run_case("Previously visited sites excluded", lambda: check(
        not set(rec().visited) & {s for s, _ in pairs(rec())}, "visited site"))
    run_case("Confirmed/cancelled visits excluded", lambda: check(
        not {"S009", "S010"} & {s for s, _ in pairs(rec())} and rec("V004").status == "cold_start", "status"))
    run_case("Duplicate bookings/shared sites do not inflate support", lambda: check(
        pairs(rec())[0] == ("S003", 2) and rec().similar_visitors == 2, "duplicate count"))
    run_case("Unknown visitor", lambda: check(rec("V999").status == "not_found", "not found"))
    def invalid():
        try:
            rec("incorrect")
        except ValueError:
            return
        raise AssertionError("Invalid format accepted")
    run_case("Invalid visitor format", invalid)
    run_case("No completed bookings", lambda: check(rec("V004").status == "cold_start", "cold start"))
    run_case("No similar visitors", lambda: check(rec("V005").status == "no_peers", "no peers"))
    run_case("No eligible new sites", lambda: check(rec("V006").status == "no_candidates", "no candidates"))
    run_case("Tie ordering and maximum five", lambda: check(pairs(rec()) == expected, "order/limit"))
    def adapter():
        db = {"visitors": ReadOnlyCollection(visitors), "bookings": ReadOnlyCollection(bookings),
              "sites": ReadOnlyCollection(sites)}
        result = recommend_for_visitor(db, "V001")
        compare(result, reference("V001", visitors, bookings, sites))
        check(db["bookings"].queries[0][0] == {"status": "completed"}, "MongoDB filter")
        with redirect_stdout(io.StringIO()) as capture:
            show_recommendations(SimpleNamespace(db=db), "V001")
        check("Support: 2 distinct similar visitor(s)" in capture.getvalue(), "CLI presentation")
    run_case("Read-only database adapter and CLI output (fixture)", adapter)
    def preservation():
        path = Path(__file__).with_name("cli.py")
        check(path.is_file(), "CLI missing")
        old = reverse_patch(path.read_text(encoding="utf-8-sig"))
        check(digest(old) == BASELINE_HASH, "CLI baseline changed")
    run_case("Original CLI 0-9 and --demo source unchanged (reversible patch audit)", preservation)
    print("ALL OPTION 10 OFFLINE ACCEPTANCE TESTS: PASS")


def live_tests():
    from integration import open_service
    from bson import json_util
    names = ("sites", "guides", "visitors", "bookings", "reviews")
    def snapshot(db):
        return {name: list(db[name].find({}).sort("_id", 1)) for name in names}
    def signature(data):
        return {name: hashlib.sha256(json_util.dumps(rows, sort_keys=True).encode()).hexdigest()
                for name, rows in data.items()}
    with open_service() as service:
        db = service.db
        before = snapshot(db)
        check(all(before[name] for name in names), "Expected dataset collections are empty.")
        visitors, bookings, sites = (before[n] for n in ("visitors", "bookings", "sites"))
        visitor_ids = sorted(v["visitor_id"] for v in visitors)
        expected = {vid: reference(vid, visitors, bookings, sites) for vid in visitor_ids}
        for vid in visitor_ids:
            result = recommend_from_rows(vid, visitors, bookings, sites)
            compare(result, expected[vid])
        print(f"Live MongoDB snapshot/reference equality for {len(visitor_ids)} visitor(s): PASS")
        positive = "V001" if expected.get("V001", ("",))[0] == "ok" else next(
            (vid for vid in visitor_ids if expected[vid][0] == "ok"), None)
        check(positive is not None, "No eligible live positive example.")
        result = recommend_for_visitor(db, positive)
        compare(result, expected[positive])
        print(f"Live read adapter exact result equality ({positive}): PASS")
        show_recommendations(service, positive)
        cold = "V004" if expected.get("V004", ("",))[0] == "cold_start" else next(
            (vid for vid in visitor_ids if expected[vid][0] == "cold_start"), None)
        if cold:
            compare(recommend_for_visitor(db, cold), expected[cold])
            print(f"Live cold-start handling ({cold}): PASS")
        else:
            print("Live cold-start case: NOT APPLICABLE (offline fixture tested).")
        unknown = next((f"V{i:03d}" for i in range(999, 0, -1)
                        if f"V{i:03d}" not in visitor_ids), None)
        check(unknown is not None, "No unused visitor ID available.")
        check(recommend_for_visitor(db, unknown).status == "not_found", "unknown visitor")
        print("Live unknown visitor handling: PASS")
        # Use the real interactive menu with controlled input; only Option 10 then 0.
        import cli
        with patch("builtins.input", side_effect=["10", positive, "", "0"]), redirect_stdout(io.StringIO()) as capture:
            cli.interactive_menu(service)
        output = capture.getvalue()
        check("SIMILAR VISITORS RECOMMENDATIONS (BONUS)" in output
              and "Thank you. Heritage Tourism CLI closed." in output, "Interactive menu failed")
        for site, score in pairs(result):
            check(f"{site} |" in output and f"Support: {score} distinct" in output, "CLI output mismatch")
        print("Live interactive Option 10 dispatch and exit: PASS")
        check(signature(snapshot(db)) == signature(before), "MongoDB data changed during test (or concurrent edit).")
        print("All five MongoDB collection content fingerprints unchanged: PASS")
        print("Neo4j and Redis: not used by Option 10; no writes issued by this test.")
    print("ALL OPTION 10 LIVE ACCEPTANCE TESTS: PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="also validate actual MongoDB, read-only")
    args = parser.parse_args()
    print("=== OPTION 10 ACCEPTANCE | SIMILAR VISITORS RECOMMENDATIONS ===")
    try:
        offline_tests()
        if args.live:
            live_tests()
            print("ALL OPTION 10 ACCEPTANCE TESTS: PASS")
        else:
            print("Live MongoDB tests: NOT RUN (use --live after starting Docker).")
        return 0
    except (Exception, AssertionError) as error:
        print(f"OPTION 10 TEST RUN FAILED: {type(error).__name__}")
        if isinstance(error, AssertionError):
            print(str(error))
        else:
            print("Review project compatibility and local service configuration. No credentials displayed.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
