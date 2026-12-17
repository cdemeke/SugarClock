"""Generate a public example from a synthetic TLS exercise only."""

from pathlib import Path
from tempfile import TemporaryDirectory

from hil.evidence import load, render
from hil.tests.test_reliability import simulate


def example():
    with TemporaryDirectory() as tmp:
        simulate(Path(tmp))
        report = load(Path(tmp) / "report.json")
    report["frames"] = []
    report["latest"].pop("frame", None)
    return render(report)


if __name__ == "__main__":
    print(example())
