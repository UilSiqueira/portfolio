"""What the storm measures on the client side, for Prometheus (`/metrics` of the storm
app) and the demo page. The cluster's own view comes from redis_exporter."""

from prometheus_client import Counter, Gauge, Histogram

READS = Counter(
    "rcluster_reads_total",
    "Product reads by outcome: cache (answered by Redis), database (a miss, loaded through "
    "the bulkhead), fallback (Redis did not answer: the database, through the bulkhead), "
    "shed (the bulkhead was full: refused at once), limited (over the user's rate limit), "
    "error",
    ["outcome"],
)
READ_SECONDS = Histogram(
    "rcluster_read_seconds",
    "Time to answer a product read, shed ones included",
    buckets=(0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
DB_READS = Counter("rcluster_db_reads_total", "Reads that reached the database")
DB_IN_FLIGHT = Gauge("rcluster_db_in_flight", "Database reads running now")
DB_IN_FLIGHT_PEAK = Gauge(
    "rcluster_db_in_flight_peak", "Most database reads at once since the run started"
)
DB_CAP = Gauge("rcluster_db_cap", "The bulkhead: most database reads allowed at once")
WRITES = Counter(
    "rcluster_writes_total",
    "Writes by shard and outcome: confirmed (WAIT: a replica has it), acknowledged "
    "(the primary only), failed",
    ["shard", "outcome"],
)
LIMITER = Counter(
    "rcluster_limiter_total",
    "Rate limiter decisions: allowed, limited, fail_open (Redis did not answer: let through)",
    ["outcome"],
)
REDIRECTS = Counter(
    "rcluster_redirects_total",
    "Redirects the writers followed: moved (the slot has a new owner), ask (the slot is "
    "moving and the key already left), tryagain (a multi-key command mid-move)",
    ["kind"],
)
SLOTS = Gauge("rcluster_slots", "Slots each primary serves (0 for a replica), by address",
              ["node"])  # fmt: skip
RUNNING = Gauge("rcluster_storm_running", "1 while a storm runs")

# Every label value exported at 0 from the start: a counter that first appears at 11 has
# no earlier sample, so rate() would never show those first 11 (a burst of ASKs is all
# of it).
for _outcome in ("cache", "database", "fallback", "shed", "limited", "error"):
    READS.labels(_outcome)
for _shard in "ABC":
    for _outcome in ("confirmed", "acknowledged", "failed"):
        WRITES.labels(_shard, _outcome)
for _outcome in ("allowed", "limited", "fail_open"):
    LIMITER.labels(_outcome)
for _kind in ("moved", "ask", "tryagain"):
    REDIRECTS.labels(_kind)
