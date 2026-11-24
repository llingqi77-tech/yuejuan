from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock,patch

from PIL import Image

from replica.platform import PlatformConfig
from replica.workflow import screen_batch


class ScreenBatchTests(unittest.TestCase):
    def setUp(self):
        self.stop=threading.Event(); self.gate=threading.Event(); self.gate.set()
        self.cfg=PlatformConfig((0,0,10,10),(20,20),(30,30),settle_seconds=0)
        self.image=Image.new('RGB',(10,10),'white')
        self.service=Mock();self.service.grade.return_value=dict(score=5,student_answer='a',analysis='b')
        self.status=Mock()

    def test_persistence_precedes_submission_and_page_check(self):
        actions=[]
        def persist(result,path):
            self.assertTrue(Path(path).is_file()); actions.append('saved')
        with tempfile.TemporaryDirectory() as temp, patch('replica.workflow.capture_region',return_value=self.image), patch('replica.workflow.fill_and_submit',side_effect=lambda *a:actions.append('submitted')), patch('replica.workflow.wait_for_new_page',side_effect=lambda *a,**kw:actions.append('changed')):
            self.assertEqual(screen_batch(self.service,self.cfg,1,temp,self.stop,self.gate,persist,self.status),1)
        self.assertEqual(actions,['saved','submitted','changed'])

    def test_save_failure_blocks_submission(self):
        with tempfile.TemporaryDirectory() as temp, patch('replica.workflow.capture_region',return_value=self.image),patch('replica.workflow.fill_and_submit') as submit:
            with self.assertRaises(OSError):
                screen_batch(self.service,self.cfg,1,temp,self.stop,self.gate,Mock(side_effect=OSError('full disk')),self.status)
            submit.assert_not_called()

    def test_page_changes_during_grading_blocks_stale_score(self):
        changed=Image.new('RGB',(10,10),'black')
        with tempfile.TemporaryDirectory() as temp, patch('replica.workflow.capture_region',side_effect=[self.image,changed]),patch('replica.workflow.fill_and_submit') as submit:
            with self.assertRaisesRegex(RuntimeError,'页面发生变化'):
                screen_batch(self.service,self.cfg,1,temp,self.stop,self.gate,Mock(),self.status)
            submit.assert_not_called()

    def test_cancelled_task_never_captures(self):
        self.stop.set()
        with tempfile.TemporaryDirectory() as temp,patch('replica.workflow.capture_region') as capture:
            with self.assertRaises(InterruptedError):
                screen_batch(self.service,self.cfg,1,temp,self.stop,self.gate,Mock(),self.status)
            capture.assert_not_called()

if __name__=='__main__':unittest.main()
