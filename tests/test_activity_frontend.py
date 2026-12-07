"""Behavioral JavaScript checks with an isolated offline DOM/API fixture."""
from pathlib import Path
import shutil
import subprocess
import unittest


class ActivityFrontendTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is optional for frontend checks; Atlas has no Node runtime dependency.')
    def test_personal_journal_interaction_contracts(self):
        script=Path(__file__).with_name('activity_frontend_checks.js')
        result=subprocess.run([shutil.which('node'),str(script)],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)


if __name__=='__main__':unittest.main()
