"""Time Fleet PATCH and SQLite write transactions on identical local rollout copies."""
import math
import runpy
import sqlite3
import sys
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

helpers = runpy.run_path(str(Path(__file__).with_name("compare-rollout-summary.py")))
connect = sqlite3.connect


class TimedConnection(sqlite3.Connection):
    start = None

    def execute(self, sql, *args):
        result = super().execute(sql, *args)
        if sql == "BEGIN IMMEDIATE":
            self.start = perf_counter_ns()
        return result

    def commit(self):
        super().commit()
        if self.start is not None:
            TimedConnection.times.append((perf_counter_ns() - self.start) / 1e6)
            self.start = None


def prepare(directory, src, size, start, end):
    path = directory / "db"
    app, client, db = helpers["open_app"](src, path)
    with app.app_context():
        conn = db.get_db()
        helpers["create"](conn, size, 1)
        conn.execute("UPDATE rollouts SET percentage=?", (start,))
        conn.execute(
            """DELETE FROM rollout_targets WHERE installation_id IN
               (SELECT installation_id FROM rollout_cohort WHERE rank>=?)""",
            (math.ceil(size * start / 100),),
        )
        conn.commit()
        snapshot = connect(":memory:")
        conn.backup(snapshot)
        previous = set(map(tuple, conn.execute("SELECT * FROM rollout_targets")))
        cohort = conn.execute(
            "SELECT installation_id FROM rollout_cohort WHERE rank<?",
            (math.ceil(size * end / 100),)
        )
        expected = {row[0] for row in cohort}

    def run(compact):
        # A second connection keeps the WAL open throughout each request.
        anchor = connect(path)
        try:
            snapshot.backup(anchor)
            TimedConnection.times = []
            url = "/admin/api/rollouts/1" + ("?include_targets=0" if compact else "")
            with patch("sqlite3.connect", lambda *a, **kw: connect(*a, **kw, factory=TimedConnection)):
                begin = perf_counter_ns()
                result = client.patch(
                    url, json={"percentage": end}, headers={"X-CSRF-Token": "fixture"}
                )
                elapsed = (perf_counter_ns() - begin) / 1e6
            assert result.status_code == 200, result.data[:300]
            rollout = result.json["rollout"]
            assert rollout["percentage"] == end and rollout["target_count"] == len(expected)
            assert ("targets" not in rollout) == compact
            assert previous <= set(anchor.execute("SELECT * FROM rollout_targets"))
            assert expected == {r[0] for r in anchor.execute("SELECT installation_id FROM rollout_targets")}
            writer, = TimedConnection.times
            return elapsed, writer
        finally:
            anchor.close()

    return run, snapshot


def measure(sources, size, start, end):
    with tempfile.TemporaryDirectory() as tmp:
        roots = [Path(tmp) / str(i) for i in range(len(sources))]
        for root in roots:
            root.mkdir()
        pairs = [prepare(root, src, size, start, end) for root, src in zip(roots, sources)]
        for compact in [True, False]:
            samples = [[] for _ in sources]
            for i in range(9):
                for j in (i % 2, 1 - i % 2):
                    result = pairs[j][0](compact)
                    if i >= 2:
                        samples[j].append(result)
            print(size, start, end, "compact" if compact else "full", *[
                [round(median(v), 3) for v in zip(*sample)] for sample in samples
            ], flush=True)
        for _, snapshot in pairs:
            snapshot.close()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Pass the two combined trees with compact PATCH support")
    print("clocks start% end% reply before[request, writer] after[request, writer] in ms")
    for case in [(3, 90, 100), (10003, 99, 100), (10003, 90, 91), (10003, 10, 100), (10003, 1, 99)]:
        measure(sys.argv[1:], *case)
