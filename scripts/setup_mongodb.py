import os
import json
from collections import defaultdict
from datetime import date
from math import isclose
from pathlib import Path
from geo_utils import validate_sites
from dotenv import load_dotenv
from pymongo import MongoClient, ASCENDING, ReplaceOne

# Load configuration
ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

client = MongoClient(
    host="localhost",
    port=27017,
    username=os.getenv("MONGO_USER"),
    password=os.getenv("MONGO_PASSWORD"),
    authSource="admin",
    serverSelectionTimeoutMS=5000
)

db = client["heritage_tourism"]

print("=== MONGODB IMPLEMENTATION ===")

# 1. Import JSON datasets
collections = {
    "sites": "site_id",
    "guides": "guide_id",
    "visitors": "visitor_id",
    "bookings": "booking_id",
    "reviews": "review_id"
}

expected = {
    "sites": 50,
    "guides": 20,
    "visitors": 200,
    "bookings": 500,
    "reviews": 232
}

print("\n--- DATA IMPORT ---")

for name, key in collections.items():

    path = ROOT / "dataset" / f"{name}.json"

    with path.open(encoding="utf-8") as file:
        records = json.load(file)

    # Unique index prevents duplicate IDs
    db[name].create_index(key, unique=True)

    operations = [
        ReplaceOne(
            {key: record[key]},
            record,
            upsert=True
        )
        for record in records
    ]

    db[name].bulk_write(operations)

    count = db[name].count_documents({})

    assert count == expected[name]

    print(f"{name}: {count} documents - PASS")

print("Total documents: 1002")

# Compare all imported site documents with the source dataset and catalog.
with (ROOT / "dataset" / "sites.json").open(encoding="utf-8") as f:
    source_site_rows = json.load(f)
with (ROOT / "dataset" / "heritage_coordinates.json").open(encoding="utf-8") as f:
    catalog = json.load(f)
validate_sites(source_site_rows)
validate_sites(catalog)
actual_site_rows = list(db.sites.find({}, {"_id": 0}))
assert sorted(actual_site_rows, key=lambda s: s["site_id"]) == sorted(
    source_site_rows, key=lambda s: s["site_id"])
catalog_map = {s["site_id"]: s for s in catalog}
assert all(all(s[k] == v for k, v in catalog_map[s["site_id"]].items())
           for s in actual_site_rows)
print(f"Imported geographic source-backed coordinates: {len(actual_site_rows)}/50 - PASS")

# Validate imported reviews against actual MongoDB documents.
bookings = {b["booking_id"]: b for b in db.bookings.find()}
visitor_ids = set(db.visitors.distinct("visitor_id"))
site_ids = set(db.sites.distinct("site_id"))
actual_reviews = list(db.reviews.find())
assert len(actual_reviews) == 232
assert len({r["comment"] for r in actual_reviews}) == len(actual_reviews)
assert {r["booking_id"] for r in actual_reviews} == {
    k for k, v in bookings.items() if v["status"] == "completed"
}
assert len({r["booking_id"] for r in actual_reviews}) == len(actual_reviews)
for r in actual_reviews:
    assert r["data_origin"] == "synthetic"
    assert r["comment"].startswith("[Synthetic demo review] ")
    booking = bookings[r["booking_id"]]
    assert r["visitor_id"] in visitor_ids and r["site_id"] in site_ids
    assert r["visitor_id"] == booking["visitor_id"]
    assert r["site_id"] == booking["site_id"]
    assert booking["status"] == "completed"
    assert date.fromisoformat(booking["tour_date"]) < date(2026, 12, 28)
    assert type(r["rating"]) is int and 1 <= r["rating"] <= 5
print("Imported review integrity: PASS")

# 2. CRUD operations
print("\n--- CRUD OPERATIONS ---")

test_id = "V_TEST"

db.visitors.delete_one({"visitor_id": test_id})

# CREATE
db.visitors.insert_one({
    "visitor_id": test_id,
    "name": "Test Visitor",
    "city": "Nablus"
})

assert db.visitors.find_one(
    {"visitor_id": test_id}
) is not None

print("CREATE: PASS")

# READ
visitor = db.visitors.find_one(
    {"visitor_id": test_id}
)

assert visitor["city"] == "Nablus"
print("READ: PASS")

# UPDATE
db.visitors.update_one(
    {"visitor_id": test_id},
    {"$set": {"city": "Bethlehem"}}
)

assert db.visitors.find_one(
    {"visitor_id": test_id}
)["city"] == "Bethlehem"

print("UPDATE: PASS")

# DELETE
db.visitors.delete_one(
    {"visitor_id": test_id}
)

assert db.visitors.find_one(
    {"visitor_id": test_id}
) is None

assert db.visitors.count_documents({}) == 200

print("DELETE: PASS")

# 3. Complex aggregation query
print("\n--- COMPLEX AGGREGATION QUERY ---")
print("Top 5 heritage sites by average synthetic demo rating (not real visitor ratings)")

pipeline = [
    {
        "$group": {
            "_id": "$site_id",
            "average_rating": {"$avg": "$rating"},
            "review_count": {"$sum": 1}
        }
    },
    {
        "$match": {
            "review_count": {"$gte": 3}
        }
    },
    {
        "$lookup": {
            "from": "sites",
            "localField": "_id",
            "foreignField": "site_id",
            "as": "site"
        }
    },
    {"$unwind": "$site"},
    {
        "$sort": {
            "average_rating": -1,
            "review_count": -1,
            "_id": 1
        }
    },
    {"$limit": 5},
    {
        "$project": {
            "_id": 0,
            "site_id": "$_id",
            "name": "$site.name",
            "city": "$site.city",
            "average_rating": {
                "$round": ["$average_rating", 2]
            },
            "review_count": 1
        }
    }
]

results = list(db.reviews.aggregate(pipeline))

assert len(results) == 5

# Independent reference calculation from generated JSON, not aggregation.
with (ROOT / "dataset" / "reviews.json").open(encoding="utf-8") as f:
    source_reviews = json.load(f)
with (ROOT / "dataset" / "sites.json").open(encoding="utf-8") as f:
    source_sites = {s["site_id"]: s for s in json.load(f)}
ratings = defaultdict(list)
for r in source_reviews:
    ratings[r["site_id"]].append(r["rating"])
reference = sorted(
    [(sid, sum(values) / len(values), len(values))
     for sid, values in ratings.items() if len(values) >= 3],
    key=lambda row: (-row[1], -row[2], row[0])
)[:5]
assert len(reference) == 5
for actual, (sid, avg, count) in zip(results, reference):
    assert actual["site_id"] == sid
    assert actual["review_count"] == count
    assert actual["name"] == source_sites[sid]["name"]
    assert actual["city"] == source_sites[sid]["city"]
    assert isclose(actual["average_rating"], avg, abs_tol=0.005000001)
print("Top 5 comparison with Python: PASS")

for rank, site in enumerate(results, 1):
    print(
        f"{rank}. {site['name']} | "
        f"Rating: {site['average_rating']} | "
        f"Reviews: {site['review_count']}"
    )

print("COMPLEX QUERY: PASS")

# 4. Compound indexing
print("\n--- INDEXING ---")

index_name = "city_category_idx"

# Remove only our demonstration index
if index_name in db.sites.index_information():
    db.sites.drop_index(index_name)

query = {
    "city": "Nablus",
    "category": "Historical"
}

# Query before creating compound index
before = db.sites.find(query).hint(
    [("$natural", 1)]
).explain()

# Create compound index
db.sites.create_index(
    [
        ("city", ASCENDING),
        ("category", ASCENDING)
    ],
    name=index_name
)

# Query using the compound index
after = db.sites.find(query).hint(
    index_name
).explain()

before_stats = before["executionStats"]
after_stats = after["executionStats"]

print(f"Index: {index_name}")

print(
    "Before index - Documents examined:",
    before_stats["totalDocsExamined"]
)

print(
    "After index - Documents examined:",
    after_stats["totalDocsExamined"]
)

print(
    "Matching documents:",
    after_stats["nReturned"]
)

assert after_stats["nReturned"] > 0
assert (
    before_stats["nReturned"]
    == after_stats["nReturned"]
)

assert (
    after_stats["totalDocsExamined"]
    < before_stats["totalDocsExamined"]
)

print("INDEXING: PASS")

client.close()

print("\nALL MONGODB TESTS: PASS")
