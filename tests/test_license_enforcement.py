import threading
import unittest
from unittest.mock import patch
from replica.core import GradingService, DEFAULTS
from replica.platform import fill_and_submit, PlatformConfig


class Denied(RuntimeError): pass


def deny(): raise Denied('授权已停用')


class FakeDriver:
    def __init__(self): self.actions=[]
    def click(self,p): self.actions.append(('click',p))
    def clear(self): self.actions.append(('clear',))
    def text(self,t): self.actions.append(('text',t))
    def enter(self): self.actions.append(('enter',))


class EnforcementTests(unittest.TestCase):
    def test_grading_denial_prevents_model_request(self):
        service=GradingService(dict(DEFAULTS,base_url='http://127.0.0.1:1',question='q'),authorize=deny)
        with patch('replica.core.requests.Session.post') as post:
            with self.assertRaises(Denied): service.grade(student_text='answer')
            post.assert_not_called()

    def test_connection_and_criteria_also_obey_gate(self):
        service=GradingService(dict(DEFAULTS,base_url='http://127.0.0.1:1',question='q'),authorize=deny)
        with patch('replica.core.requests.Session.post') as post:
            for fn in [service.test_connection,service.generate_criteria]:
                with self.assertRaises(Denied): fn()
            post.assert_not_called()

    def test_platform_denial_before_any_input(self):
        driver=FakeDriver()
        with self.assertRaises(Denied):
            fill_and_submit(2,PlatformConfig((0,0,10,10),(20,20),(30,30),settle_seconds=0),
                            threading.Event(),driver=driver,authorize=deny)
        self.assertEqual(driver.actions,[])

    def test_revoke_between_fill_and_submit_never_clicks_submit(self):
        driver=FakeDriver();calls=[]
        def authorize():
            calls.append(True)
            if len(calls)>1: deny()
        with self.assertRaises(Denied):
            fill_and_submit(2,PlatformConfig((0,0,10,10),(20,20),(30,30),settle_seconds=0),
                            threading.Event(),driver=driver,authorize=authorize)
        self.assertEqual(driver.actions,[('click',(20,20)),('clear',),('text','2')])


if __name__=='__main__': unittest.main()
