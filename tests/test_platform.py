import threading
import unittest
from unittest.mock import patch

from PIL import Image

from replica.platform import PlatformConfig, fill_and_submit, image_fingerprint, wait_for_new_page


class Driver:
    def __init__(self): self.actions=[]
    def click(self,p): self.actions.append(('click',p))
    def clear(self): self.actions.append(('clear',))
    def text(self,t): self.actions.append(('text',t))
    def enter(self): self.actions.append(('enter',))


class PlatformTests(unittest.TestCase):
    def test_fill_clears_old_score_and_submits_once(self):
        driver=Driver()
        cfg=PlatformConfig((0,0,10,10),(20,20),(30,30),settle_seconds=0)
        fill_and_submit(2.5,cfg,threading.Event(),driver=driver)
        self.assertEqual(driver.actions,[('click',(20,20)),('clear',),('text','2.5'),('click',(30,30))])

    def test_stop_prevents_desktop_changes(self):
        driver=Driver(); stop=threading.Event(); stop.set()
        with self.assertRaises(InterruptedError):
            fill_and_submit(2,PlatformConfig((0,0,10,10),(20,20),(30,30)),stop,driver=driver)
        self.assertEqual(driver.actions,[])

    def test_invalid_configuration_does_not_click(self):
        driver=Driver()
        with self.assertRaises(ValueError):
            fill_and_submit(2,PlatformConfig((0,0,10,10),(20,20)),threading.Event(),driver=driver)
        self.assertEqual(driver.actions,[])

    def test_page_must_change_and_stabilize(self):
        before=Image.new('RGB',(100,100),'white')
        after=Image.new('RGB',(100,100),'black')
        event=unittest.mock.Mock()
        event.wait.return_value=False
        with patch('replica.platform.capture_region',side_effect=[before,after,after,after]):
            self.assertEqual(wait_for_new_page((0,0,100,100),image_fingerprint(before),event),image_fingerprint(after))

    def test_unchanged_page_stops(self):
        before=Image.new('RGB',(100,100),'white')
        with patch('replica.platform.capture_region',return_value=before):
            with self.assertRaises(RuntimeError):
                wait_for_new_page((0,0,100,100),image_fingerprint(before),threading.Event(),timeout=.01)


if __name__=='__main__': unittest.main()
