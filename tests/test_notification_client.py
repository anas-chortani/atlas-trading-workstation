"""Exercise the actual browser delivery module with a dependency-free Node harness."""
from pathlib import Path
import shutil
import subprocess
import unittest


class NotificationClientTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'),'Node is unavailable; browser delivery harness skipped')
    def test_delivery_backlog_recovery_permissions_and_inbox(self):
        script=Path(__file__).with_name('notification_client.test.js')
        result=subprocess.run([shutil.which('node'),str(script)],capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)


if __name__=='__main__':unittest.main()
