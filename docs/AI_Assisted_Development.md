# AI-assisted development and human verification

**Heritage Tourism Platform · Palestine Polytechnic University · NoSQL main project**  
Rahaf Al Natsheh and Abdelrahman Abu Rajab · 30 December 2026

[Project overview](../README.md) · [Final report](report/Heritage_Tourism_Final_Report.pdf) · [Local test screenshots](evidence/) · [Option 10 development record](../AI_Assisted_Development_Option10.md)

## Disclosure

We used ChatGPT, including Codex assistance, to compare design choices, draft and revise Python code and Docker configuration, propose test cases, troubleshoot failures, and prepare documentation and presentation material. This assistance included executable code and tests. We also used AI to turn technical results into explanations for oral discussion.

We supplied the instructor’s revised requirements, local configuration, source excerpts and terminal output. We chose the project scope, applied changes, ran the commands on our Windows machine and checked the resulting records, identifiers, query plans and cleanup messages. We retained screenshots and reported failures as well as successful runs. The team is responsible for the submitted implementation and its interpretation.

The live results below come from our local Docker services and CLI. Assistant-side checks on supplied files or isolated fixtures have a narrower scope. AI also helped write the reference checks, so agreement with a separate implementation is evidence of consistency, not independent external certification.

## 1. Core implementation

| Area | How AI helped | What we checked locally |
|---|---|---|
| Requirements and setup | Translated the revised two-person brief into three database responsibilities. Drafted Compose settings, Python connection checks and environment-variable instructions. | Confirmed that MongoDB, Neo4j and Redis connected. Checked loopback port mappings, Redis AOF and Git ignore rules for the private environment file. [Connections](evidence/06_Database_Connections_PASS.png) |
| Dataset | Helped draft the generator, review text and integrity checks. | Confirmed 50 sites, 20 guides, 200 visitors, 500 bookings and 232 reviews. The generator produced one review per completed booking and checked the visitor, site, unique booking reference and rating range. [Review validation](evidence/07B_03_Review_And_Dataset_Validation_PASS.png) |
| MongoDB | Assisted with document import, CRUD, aggregation stages and the compound city/category index. | Verified 1,002 documents across five collections. Compared the top-five aggregation with a Python reference. Eligibility requires at least three reviews before limiting results. [Aggregation](evidence/09_MongoDB_Complex_Query_PASS.png) |
| Geography and Neo4j | Helped replace simulated distances with Haversine calculations and draft the two Cypher traversals. | Checked coordinate fields for all 50 sites and compared graph results with the Python reference. The rule 0 < distance ≤ 8 km retained 76 unique pairs out of 1,225. The graph contained 80 nodes and 226 relationships. [Graph](evidence/15_Neo4j_Geographic_Graph_PASS.png) · [Distances](evidence/15B_Neo4j_Calculated_Distances_PASS.png) |
| Redis | Helped implement cache-aside, page expiry, invalidation and a sorted set of expiry deadlines. | Observed a miss then a hit with one MongoDB page read. A non-popular page bypassed caching. A two-second test key expired and returned PTTL = −2. The ordinary page TTL is 300 seconds. [Cache CRUD](evidence/16A_Redis_Connection_Cache_CRUD_PASS.png) · [TTL](evidence/16B_Redis_Popular_Sites_TTL_PASS.png) |
| CLI and integrated reads | Helped compose the menu and combine results through shared IDs. | Ran the guided demonstration and checked S004 against the graph. The three neighboring sites were S014, S034 and S024. Five distinct guides covered them. The team also checked ratings and bookings. [Integrated read](evidence/17A_Integration_Read_PASS.png) · [CLI checkpoint](evidence/18I_Final_CLI_Regression_PASS.png) |

The [coordinate catalog](../dataset/heritage_coordinates.json) records published sources. Valid coordinates and agreement between computations do not establish survey accuracy. Each pair has one stored edge, proximity is symmetric, and the relationship stores direct distance in kilometres. Ratings, reviews, activity, guide coverage and popularity flags are synthetic.

### A failure that changed our diagnosis

The first Redis setup attempt passed its Redis connection and AOF checks, then failed while reading popular sites from MongoDB. AI helped interpret the connection refusal on port 27017. We started the missing MongoDB service through Compose, checked the containers and reran the interrupted Redis workflow. The completed run reported `ALL REDIS TESTS: PASS`. A running Redis container alone could not verify the source-data dependency.

## 2. Cross-store consistency and the CLI

### Option 8 — Safe update

AI helped design an isolated write demonstration and the associated checks. We entered `YES` and observed the temporary MongoDB record change, the Neo4j property synchronize, and the Redis page and expiry entry become invalid. The next request reloaded the updated name from MongoDB. The following request returned the refreshed Redis copy. The CLI confirmed removal of the temporary document, node, relationship and cache namespace.

**Recorded outcome:** `SAFE WRITE DEMONSTRATION: PASS`. [CLI update](evidence/18E_CLI_Safe_Update_PASS.png) · [Integrated write](evidence/17B_Integration_Write_Consistency_PASS.png)

**The separate compensation test simulated a failure after the MongoDB write. It establishes recovery only in that scenario. It provides no distributed ACID guarantee or general automatic recovery mechanism.**

The integration run restored the original names, invalidated the stale cache entry and reloaded the original value. We checked the cleanup output. [Simulated failure and compensation](evidence/17C_Integration_Compensation_Final_PASS.png)

### Option 9 — Making an empty-cache comparison meaningful

Our initial live Redis result was zero keys versus zero candidates. Both paths agreed, but there was no work reduction to demonstrate. We asked AI to help make the experiment repeatable while preserving application keys. The revised CLI distinguishes recorded results from live measurements.

The live path first inspects the cache. If it lacks ten pages with expiries on both sides of the 180-second window, the program reads popular sites from MongoDB and creates temporary keys in a run-specific namespace. The controlled TTLs were 60, 120, 240, 245, 250, 260, 270, 280, 290 and 300 seconds. Only two fell inside the window.

| Live comparison | Observed change | Exact results in both paths |
|---|---|---|
| MongoDB, Nablus and Historical | 50 documents examined with a scan, 2 with city_category_idx | S024, S034 |
| Neo4j, Nablus across all categories | NodeByLabelScan changed to NodeIndexSeek using heritage_site_city | S004, S014, S024, S034, S044 |
| Redis, controlled temporary fixture | SCAN examined 10 page keys. The deadline sorted set returned 2 candidates. | S001, S002 |

We ran `python scripts/test_cli_index_comparison.py` and the interactive live comparison. Checks covered empty and populated test namespaces, repeat execution, unchanged application keys, stale index entries, expiry during comparison, bounded retry, stable mismatch detection, cleanup after an exception and protection of unrelated keys. The populated-cache acceptance case used an isolated namespace. The interactive run used the fallback fixture and confirmed its removal.

**Recorded outcome:** `ALL OPTION 9 ACCEPTANCE TESTS: PASS`. [Acceptance evidence](evidence/18H_Option9_Acceptance_PASS.png) · [Test code](../scripts/test_cli_index_comparison.py)

The 96% decrease applies to MongoDB documents examined in this query. The Neo4j result compares operators. Redis compares page keys with candidates. We did not measure latency or throughput.

## 3. Bonus 1 — Similar visitors, Option 10

**AI contribution.** AI helped draft the scoring function, read-only MongoDB adapter, CLI menu patch, installer checks, fixtures and reference implementation. We required completed visits only, one vote per distinct peer per candidate, exclusion of previously visited sites and a deterministic limit of five. The feature uses counts over synthetic bookings and calls no trained model or external AI service.

**Human checks.** We ran `python scripts/test_recommendations.py --live` twice. Offline cases included duplicate bookings, invalid and unknown IDs, incomplete visits, no peers, no eligible sites, cold starts and tie ordering. The source audit checked preservation of the earlier CLI paths. It did not exercise every earlier option again against live databases.

- The reference results matched for all 200 visitors in a MongoDB snapshot. This was a snapshot comparison, not 200 separate live queries.
- V001 had completed S033 and S039. Ten similar visitors produced S047, S010, S024, S030 and S035 in that order, with respective support counts of 2, 1, 1, 1 and 1.
- The live checks covered V004 with no completed history, an unknown visitor, interactive dispatch and exit. Content fingerprints for all five MongoDB collections were unchanged. The feature used neither Neo4j nor Redis.

**Recorded outcome:** `ALL OPTION 10 ACCEPTANCE TESTS: PASS`. This verifies the ranking rule on the tested data. Real-world relevance remains unmeasured.

[Installation](evidence/21A_Option10_Safe_Installation_PASS.png) · [Offline checks](evidence/21B_Option10_Offline_Acceptance_PASS.png) · [V001 output](evidence/21C_Option10_Live_Recommendations_PASS.png) · [Live validation](evidence/21D_Option10_Live_Validation_PASS.png)

## 4. Bonus 2 — MongoDB replication and automatic failover

**AI contribution.** AI helped draft the [separate Compose configuration](../docker-compose.replica.yml), CMD and mongosh commands, role checks, majority-write experiment and evidence sequence. We required an isolated lab with dedicated volumes, network, test records and host ports 27018–27020. The application’s standalone MongoDB remained on port 27017.

| Stage | What we observed |
|---|---|
| [Initialization](evidence/22D_Replica_Set_Initialization_Election_PASS.png) | The heritageRS lab elected one primary and two secondaries. We checked roles separately from container health. |
| [Replication](evidence/22E_Data_Replication_Verification_PASS.png) and [majority](evidence/22F_Majority_Write_Concern_PASS.png) | Compared the first test document across all three members after a journaled write with w = 3. A separate majority write succeeded. |
| [Controlled stop](evidence/22G_02_Primary_Controlled_Shutdown_PASS.png) and [election](evidence/22G_03_Automatic_Failover_Election_PASS.png) | The initial primary was mongo-rs1. After its controlled stop, a different member became primary and the election term increased. |
| [Earlier records](evidence/22H_01_Data_Integrity_After_Failover_PASS.png), [new write](evidence/22H_02_Majority_Write_After_Failover_PASS.png) and [replication](evidence/22H_03_Post_Failover_Replication_PASS.png) | Verified the earlier data on surviving members. A new majority write succeeded after the election and its replication was checked with the previous primary offline. |
| [Final status](evidence/22I_01_Final_Replica_Recovery_PASS.png) | The last recorded restart command targeted heritage-rs2. The final status showed mongo-rs1 as primary and mongo-rs2 and mongo-rs3 as secondaries. All three reported health 1. |

**Recorded outcome:** `FINAL REPLICA RECOVERY: PASS`. This confirms final membership health and roles. We have no separate final comparison establishing complete catch-up of every record on the rejoined node. A controlled container stop on one host cannot establish resilience to a host outage or network partition. We did not measure downtime, sharding performance or write throughput.

## 5. Documentation, safeguards and evidence boundaries

AI assisted with the README, report, presentation code, study notes and explanations of results. We checked the README locally against the evidence folder and confirmed 47 unique screenshot links with no missing files. Earlier screenshots may show earlier menu or data versions. The CLI transcripts supply the later run details. The presentation illustrates recorded scenarios. Live database operations run through the CLI.

We kept actual credentials out of this disclosure and used a placeholder-only [.env.example](../.env.example). We checked that Git ignored the local environment file, virtual environment and Python cache. The team retained image metadata as future work under the revised project scope. No image gallery or metadata implementation is claimed.

**Primary records for review:** [Final report](report/Heritage_Tourism_Final_Report.pdf), [source scripts](../scripts/), [evidence index](../README.md#evidence-index) and the team’s local execution transcripts. The instructor’s revised email of 13 November 2026 defines the project scope. Assessment of both optional extensions remains with the instructor.
