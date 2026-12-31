"""Read-only, rule-based recommendations from synthetic completed bookings."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re

LIMIT = 5


@dataclass(frozen=True)
class RecommendationResult:
    status: str
    visitor_id: str
    visited: tuple
    similar_visitors: int
    recommendations: tuple


def normalize_visitor_id(visitor_id):
    value = str(visitor_id).strip().upper()
    if not re.fullmatch(r"V[0-9]{3}", value):
        raise ValueError("Invalid visitor ID. Use a format such as V001.")
    return value


def recommend_from_rows(visitor_id, visitors, bookings, sites):
    """Rank unvisited sites by distinct similar visitors; never write data."""
    visitor_id = normalize_visitor_id(visitor_id)
    valid_visitors = {row["visitor_id"] for row in visitors}
    site_map = {row["site_id"]: row for row in sites}
    if visitor_id not in valid_visitors:
        return RecommendationResult("not_found", visitor_id, (), 0, ())
    visited_by = defaultdict(set)
    for row in bookings:
        if row["status"] != "completed":
            continue
        vid, sid = row["visitor_id"], row["site_id"]
        if vid not in valid_visitors or sid not in site_map:
            raise ValueError("Completed booking has an unknown visitor or site; check data integrity.")
        visited_by[vid].add(sid)
    visited = visited_by[visitor_id]
    ordered_visited = tuple(sorted(visited))
    if not visited:
        return RecommendationResult("cold_start", visitor_id, (), 0, ())
    peers = [other_sites for vid, other_sites in visited_by.items()
             if vid != visitor_id and visited.intersection(other_sites)]
    if not peers:
        return RecommendationResult("no_peers", visitor_id, ordered_visited, 0, ())
    # Each similar visitor supports a site at most once, regardless of
    # duplicate bookings or the number of sites shared with the target.
    support = Counter(site_id for peer_sites in peers for site_id in peer_sites - visited)
    ranked = sorted(support.items(), key=lambda item: (-item[1], item[0]))[:LIMIT]
    rows = tuple({"site_id": sid, "name": site_map[sid]["name"],
                  "city": site_map[sid]["city"], "support": score}
                 for sid, score in ranked)
    return RecommendationResult("ok" if rows else "no_candidates", visitor_id,
                                ordered_visited, len(peers), rows)


def recommend_for_visitor(db, visitor_id):
    """Only three read queries; projected fields, existing collections."""
    visitor_id = normalize_visitor_id(visitor_id)
    visitors = list(db["visitors"].find({}, {"_id": 0, "visitor_id": 1}))
    if visitor_id not in {row["visitor_id"] for row in visitors}:
        return RecommendationResult("not_found", visitor_id, (), 0, ())
    bookings = list(db["bookings"].find(
        {"status": "completed"}, {"_id": 0, "visitor_id": 1, "site_id": 1, "status": 1}))
    sites = list(db["sites"].find(
        {}, {"_id": 0, "site_id": 1, "name": 1, "city": 1}))
    return recommend_from_rows(visitor_id, visitors, bookings, sites)


def show_recommendations(service, visitor_id):
    """CLI adapter: no access to the graph, cache, or database write API."""
    print("\n--- MONGODB | SIMILAR VISITORS RECOMMENDATIONS (BONUS) ---")
    print("Based on synthetic completed bookings; read-only recommendation heuristic.")
    result = recommend_for_visitor(service.db, visitor_id)
    if result.status == "not_found":
        print(f"Visitor {result.visitor_id} not found.")
        return result
    print(f"Visitor: {result.visitor_id} | Synthetic visitor")
    print("Completed visited sites: " + (", ".join(result.visited) or "None"))
    print(f"Similar visitors: {result.similar_visitors}")
    if result.status == "cold_start":
        print("Insufficient completed visit history. No recommendations.")
    elif result.status == "no_peers":
        print("No similar visitors with shared completed visits.")
    elif result.status == "no_candidates":
        print("No eligible unvisited sites among similar visitors.")
    else:
        print(f"Recommended sites: {len(result.recommendations)} (up to {LIMIT})")
        for i, row in enumerate(result.recommendations, 1):
            print(f"{i}. {row['site_id']} | {row['name']} | {row['city']} | "
                  f"Support: {row['support']} distinct similar visitor(s)")
        print("Support counts distinct similar visitors who completed a visit to the site.")
    return result
