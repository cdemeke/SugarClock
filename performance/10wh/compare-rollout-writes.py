"""Compare Fleet check-ins and status writes against throwaway local Gunicorn databases."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from statistics import median


def prepare(path, ref):
    path.mkdir()
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", ref + "^{commit}"], text=True
    ).strip()
    subprocess.run(
        ["tar", "-xf", "-", "-C", str(path)],
        input=subprocess.check_output(["git", "archive", commit, "fleet"]),
        check=True,
    )
    source = path / "fleet/load_test.py"
    code = source.read_text()

    def change(old, new):
        nonlocal code
        assert code.count(old) == 1, old
        code = code.replace(old, new)

    change(
        "def checkin(index):",
        """targets = {}
                def checkin(index, kind):
                    if kind != 'all':
                        index = 2*index+1""",
    )
    change(
        "request = urllib.request.Request(base + '/device/v1/check-in',",
        """url = '/device/v1/check-in'
                    if kind == 'result':
                        url = '/device/v1/updates/' + targets[identity] + '/result'
                        body = {'installation_id': identity, 'status': 'deferred' if index%4==1 else 'failed'}
                    request = urllib.request.Request(base + url,""",
    )
    change(
        "if 'commands' not in result:",
        """if kind == 'result':
                        assert result['status']=='recorded'
                    elif kind == 'repeat':
                        targets[identity] = result['update_offer']['target_id']
                    elif 'commands' not in result:""",
    )
    change("def phase(count, paced):", "def phase(count, paced, kind='all'):")
    change("pool.submit(checkin, index)", "pool.submit(checkin, index, kind)")
    change(
        "'reconnect_burst': phase(args.devices, False)}",
        """'reconnect_burst': phase(args.devices, False),
                          'repeat': phase(args.devices//2, False, 'repeat'),
                          'result': phase(args.devices//2, False, 'result')}""",
    )
    change(
        "source.close()",
        """assert dict(backup.execute('SELECT status,COUNT(*) FROM rollout_targets GROUP BY status')) == {'failed':250,'deferred':250}
                source.close()""",
    )
    source.write_text(code)


def compare(refs, pairs):
    with tempfile.TemporaryDirectory() as tmp:
        roots = [Path(tmp) / str(i) for i in range(len(refs))]
        for root, ref in zip(roots, refs, strict=True):
            prepare(root, ref)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("FLEET_", "PYTHONPATH"))
        }
        env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1"
        results = [[] for _ in refs]
        for run in range(pairs):
            for i in range(len(refs)) if run % 2 == 0 else reversed(range(len(refs))):
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "fleet.load_test",
                        "--devices",
                        "1000",
                        "--seconds",
                        "1",
                        "--rate",
                        "50",
                        "--output",
                        "report.json",
                    ],
                    cwd=roots[i],
                    env=env,
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
                report = json.loads((roots[i] / "report.json").read_text())
                assert all(
                    report[key]["errors"] == 0
                    for key in ("paced", "reconnect_burst", "repeat", "result")
                )
                results[i].append(report)
                print(run, refs[i], report["result"]["requests_per_second"], flush=True)
        for phase in ("paced", "reconnect_burst", "repeat", "result"):
            for ref, reports in zip(refs, results, strict=True):
                print(
                    phase,
                    ref,
                    *[
                        round(median(r[phase][key] for r in reports), 2)
                        for key in ("requests_per_second", "p95_ms")
                    ],
                )


if __name__ == "__main__":
    compare(sys.argv[1:] or ["83be67ac", "bcdfa06b"], 6)
