"""Execute actual chart-study geometry without a provider or browser dependency."""
from pathlib import Path
import shutil
import subprocess
import unittest


class IndicatorChartFrontendTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'),'Node is optional; browser geometry checks need the local JS runtime.')
    def test_real_study_module_causal_geometry(self):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run(['node',str(root/'tests'/'indicator_chart.test.js')],cwd=root,
                              capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__=='__main__':unittest.main()
