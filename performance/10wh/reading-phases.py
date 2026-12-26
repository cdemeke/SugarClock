"""Measure a change in each second of the Wi-Fi dashboard heartbeat on macOS."""
import re
import statistics
import subprocess
import tempfile
from pathlib import Path

# Both arms use the same code and fixtures. The legacy peer omits the revision.
revision = '139c8fd9'
with tempfile.TemporaryDirectory() as directory:
    archive = subprocess.check_output(['git', 'archive', revision, 'ios', 'protocol/fixtures'])
    subprocess.run(['tar', '-xf', '-', '-C', directory], input=archive, check=True)
    ios = Path(directory) / 'ios'
    replay = ios / 'ReadingReplay.swift'
    source = replay.read_text()
    source = source.replace('run(_ scenario: String)', 'run(_ scenario: String, phase: Int)')
    source = source.replace('.milliseconds(400)', '.milliseconds(phase)')
    source = source[:source.index('        print(scenario, "picture"')] + """
        guard let tile, let picture else { fatalError("No tile or picture for phase \\(phase)") }
        print(scenario, phase, tile, picture, clock.reads, clock.frames)
    }

    static func main() async {
        await withTaskGroup(of: Void.self) { group in
            for phase in stride(from: 400, to: 20000, by: 1000) {
                for scenario in ["legacy", "changed"] {
                    group.addTask { await run(scenario, phase: phase) }
                }
            }
        }
    }
}
"""
    replay.write_text(source)
    output = subprocess.check_output(['sh', 'check_reading.sh'], cwd=ios, text=True)
    pairs = {}
    for line in output.splitlines():
        match = re.fullmatch(r'(legacy|changed) (\d+) ([\d.e+-]+) seconds ([\d.e+-]+) seconds (\d+) (\d+)', line)
        if not match:
            raise ValueError(line)
        arm, phase, tile, picture, reads, frames = match.groups()
        assert int(reads) in ([1] if arm == 'legacy' else [1, 2])
        pairs.setdefault(int(phase), {})[arm] = float(tile)
        print(line)
    assert len(pairs) == 20
    for arm in ['legacy', 'changed']:
        times = [pair[arm] for pair in pairs.values()]
        print(arm, 'median %.3f s, max %.3f s' % (statistics.median(times), max(times)))
