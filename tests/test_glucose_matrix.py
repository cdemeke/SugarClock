"""Check every logical LED against firmware, before any driver clipping."""
import itertools
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class GlucoseMatrixTests(unittest.TestCase):
    def test_demo_and_companion_frames(self):
        cases = list(itertools.product(
            [1, 62, 68, 85, 86, 118, 150, 245, 333, 400, 600],
            range(8), [-599, -180, -100, -50, -18, -8, -5, 0, 4, 12, 100, 105, 599], range(2)))
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "matrix"
            subprocess.run(["c++", "-std=c++11", "-Iinclude", "tests/glucose_matrix.cpp",
                            "src/glucose_render.cpp", "-o", exe], cwd=ROOT, check=True)
            frames = subprocess.check_output([exe], text=True, input="".join(
                "%d %d %d %d\n" % case for case in cases)).splitlines()
        script = """
import { renderFrame } from './docs/demo/pixel-renderer.js';
import fs from 'node:fs';
const trends = ['double-up','up','flat','down','double-down','up-right','down-right','unknown'];
for (const [value, t, delta, mmol] of JSON.parse(fs.readFileSync(0, 'utf8'))) {
  const state = {mode:'glucose', glucose:{value,trend:trends[t],delta,mmol}};
  console.log(renderFrame(state).map(c => c ? '#' : '.').join(''));
}
"""
        demo = subprocess.check_output(["node", "--input-type=module", "-e", script],
                                       cwd=ROOT, text=True, input=json.dumps(cases)).splitlines()
        self.assertEqual(len(frames), len(cases))
        self.assertEqual(len(demo), len(cases))
        for case, frame, preview in zip(cases, frames, demo):
            self.assertEqual(frame, preview, case)
        for delta in [-50, 105]:
            self.assertEqual(len({frames[cases.index((150, t, delta, 0))] for t in range(8)}), 8)
        example = frames[cases.index((150, 3, -50, 0))]
        # Blank columns between the three groups and full minus at x=21..23.
        self.assertEqual(example[14::32], '.' * 8)
        self.assertEqual(example[20::32], '.' * 8)
        self.assertEqual(example[117:120], '###')
        for file in [ROOT / 'ios/SugarClock/App/LiveClockDisplayCard.swift',
                     next((ROOT / 'android/app/src/main').rglob('LiveDisplayPoller.kt'))]:
            self.assertEqual(''.join(re.findall(r'"([.#]{32})"', file.read_text())), example)
