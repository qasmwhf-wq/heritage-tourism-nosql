
import os
from pathlib import Path
from dotenv import load_dotenv
from pymongo import MongoClient
from neo4j import GraphDatabase
import redis

# Load database credentials
load_dotenv(Path(__file__).resolve().parents[1] / ".env")


# Test MongoDB connection
def test_mongodb():
    with MongoClient(
        host="localhost",
        port=27017,
        username=os.getenv("MONGO_USER"),
        password=os.getenv("MONGO_PASSWORD"),
        authSource="admin",
        serverSelectionTimeoutMS=5000
    ) as client:
        client.admin.command("ping")


# Test Neo4j connection
def test_neo4j():
    with GraphDatabase.driver(
        "bolt://localhost:7687",
        auth=("neo4j", os.getenv("NEO4J_PASSWORD")),
        connection_timeout=5
    ) as driver:
        driver.verify_connectivity()


# Test Redis connection
def test_redis():
    with redis.Redis(
        host="localhost",
        port=6379,
        socket_connect_timeout=5,
        socket_timeout=5
    ) as client:
        assert client.ping()


# Execute all connection tests
tests = {
    "MongoDB": test_mongodb,
    "Neo4j": test_neo4j,
    "Redis": test_redis
}

passed = 0

print("=== DATABASE CONNECTION TEST ===")

for name, test in tests.items():
    try:
        test()
        print(f"{name}: PASS")
        passed += 1
    except Exception as error:
        print(f"{name}: FAIL - {error}")

print(f"\nRESULT: {passed}/3 databases connected")

if passed == 3:
    print("ALL DATABASE CONNECTIONS: PASS")
else:
    raise SystemExit(1)
