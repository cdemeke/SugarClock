"""Replay Fleet traffic from the repository root with Fleet dependencies installed.

Use the host clock from #220 across all cases. Apply one production diff at
a time in scratch space. Pass the path to PlatformIO's ArduinoJson directory.
"""
from collections import Counter
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


BASE = '1a34abf9'


def measure():
    sys.path.insert(0, str(Path.cwd()))
    fixture = runpy.run_path('tests/test_ota_retry.py')
    from fleet.sugarfleet.validation import CONFIG_FIELDS

    clock = fixture['OtaRetryTests']
    start, hour = fixture['WINDOW'], fixture['HOUR']
    clock.setUpClass()
    try:
        for size in (1, 12, 16, 0):
            case = clock()
            try:
                case.setUp()
                case.nvs.write_text(case.identity)
                publish = case.publish
                post = case.service.post
                calls = Counter()
                sizes, results = [], []

                def queue(digest):
                    publish(digest)
                    case.admin('/admin/api/rollouts/1', {'paused': True}, method='PATCH')
                    changes = {k: ('OFFICE' if cls is str else False if cls is bool else high)
                               for k, (cls, _, high) in CONFIG_FIELDS.items()}
                    for i in range(size):
                        changes['brightness'] = 120 + i
                        case.admin('/admin/api/devices/1/commands', {
                            'type': 'config_patch', 'payload': {'changes': changes}})

                def record(path, *args, **kwargs):
                    response = post(path, *args, **kwargs)
                    key = path.rsplit('/', 1)[-1]
                    calls[key] += 1
                    if key == 'check-in':
                        sizes.append(len(response.data))
                    elif key == 'result':
                        results.append(case.now - start)
                    return response

                if size:
                    case.publish = queue
                case.service.post = record
                log = case.boot(start=start, seconds=(2 if size else 24) * hour, automatic=False)
                if size:
                    done = case.query("SELECT count(*) FROM commands WHERE status='succeeded'")[0][0]
                    print(f'{size} patches, first reply {sizes[0]} bytes, {done} completed, '
                          f'first and last result (seconds) {results[:1] + results[-1:]}')
                else:
                    assert case.target() == ('deferred', 'auto_update_disabled')
                    assert not case.times(log)
                    print('Automatic updates off, 24 h', dict(calls), 'readings', len(case.times(log, 'READING')))
            finally:
                case.doCleanups()
    finally:
        clock.doClassCleanups()


def replay(library, revision):
    print(revision or BASE, flush=True)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        archive = subprocess.check_output(['git', 'archive', BASE, 'src', 'include', 'fleet', 'tests'])
        subprocess.run(['tar', '-xf', '-'], input=archive, cwd=root, check=True)
        if revision:
            patch = subprocess.check_output(['git', 'diff', BASE + '...' + revision, '--', 'src', 'fleet'])
            subprocess.run(['git', 'apply', '-'], input=patch, cwd=root, check=True)
        dependency = root / '.pio/libdeps/esp32dev/ArduinoJson'
        dependency.parent.mkdir(parents=True)
        dependency.symlink_to(library)
        # Keep Flask's encoding. The line-oriented pipe supplies its own final newline.
        test = root / 'tests/test_ota_retry.py'
        source = test.read_text()
        assert source.count('json.dumps(response.get_json())') == 1
        test.write_text(source.replace('json.dumps(response.get_json())',
                                       r'response.get_data(as_text=True).rstrip("\n")'))
        subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--fixture'], cwd=root, check=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--fixture']:
        measure()
    else:
        if len(sys.argv) != 2 or not (Path(sys.argv[1]) / 'src/ArduinoJson.h').is_file():
            raise SystemExit('Pass the path to the ArduinoJson library directory')
        for revision in [None, 'cb84f4f3', '8e767056']:
            replay(Path(sys.argv[1]).resolve(), revision)
