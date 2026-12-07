"""Execute the real frontend renderer with isolated offline DOM fixtures."""
from pathlib import Path
import shutil
import subprocess
import unittest


class ChartPresentationTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is optional for frontend checks.')
    def test_renderer_reuses_only_unchanged_visual_inputs(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(['node', str(root / 'tests' / 'chart_presentation.test.js')],
                                cwd=root, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
