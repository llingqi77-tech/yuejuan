from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from license_server.store import LicenseStore, LicenseError, add_months


def utc(text): return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp())


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = utc('2028-01-31T10:00:00')
        self.store = LicenseStore('sqlite:///' + (Path(self.temp.name)/'test.db').as_posix(), 'p'*48, clock=lambda:self.now)
        self.machine = 'A'*64

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def issue(self, plan='monthly', machine=None):
        return self.store.issue(machine or self.machine, plan)

    def test_month_end_and_prices(self):
        self.assertEqual(add_months(self.now,1), utc('2028-02-29T10:00:00'))
        self.assertEqual(add_months(utc('2027-08-31T10:00:00'),6), utc('2028-02-29T10:00:00'))
        self.assertEqual([p['price_cents'] for p in self.store.plans()], [1500,7000,12000])

    def test_activation_starts_at_redemption_not_issue(self):
        code=self.issue()['code']; self.now += 86400*10
        active=self.store.activate(self.machine,code)
        self.assertEqual(active['expires_at'], add_months(self.now,1))
        self.assertTrue(self.store.verify(self.machine,active['session_token'])['active'])

    def test_replay_and_concurrent_activation_dont_extend(self):
        code=self.issue()['code']
        with ThreadPoolExecutor(max_workers=5) as pool:
            rows=list(pool.map(lambda _:self.store.activate(self.machine,code),range(5)))
        self.assertEqual({r['expires_at'] for r in rows},{add_months(self.now,1)})
        self.assertEqual(len(self.store.licenses()),1)

    def test_concurrent_replay_across_stores_all_successful_tokens_remain_usable(self):
        issued=self.issue()
        other=LicenseStore(str(self.store.engine.url),'p'*48,clock=lambda:self.now)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(store.activate,self.machine,issued['code']) for store in (self.store,other)]
                results=[f.result() for f in futures]
            for result in results:
                self.assertTrue(self.store.verify(self.machine,result['session_token'])['active'])
            self.assertEqual(results[0]['session_token'],results[1]['session_token'])
        finally: other.close()

    def test_renewal_before_and_after_expiry(self):
        first=self.store.activate(self.machine,self.issue()['code'])
        second=self.store.activate(self.machine,self.issue('halfyear')['code'])
        self.assertEqual(second['expires_at'],add_months(first['expires_at'],6))
        self.now=second['expires_at']+100
        with self.assertRaises(LicenseError): self.store.verify(self.machine,second['session_token'])
        third=self.store.activate(self.machine,self.issue()['code'])
        self.assertEqual(third['expires_at'],add_months(self.now,1))

    def test_machine_mismatch_and_bad_code_are_safe_errors(self):
        code=self.issue()['code']
        for machine,key in [('B'*64,code),(self.machine,'bad-code')]:
            with self.assertRaises(LicenseError) as exc: self.store.activate(machine,key)
            self.assertNotIn(code,str(exc.exception))

    def test_blocked_license_cannot_renew_itself(self):
        active=self.store.activate(self.machine,self.issue()['code'])
        self.store.set_status(active['license_id'],True,'退款')
        for fn in [lambda:self.store.verify(self.machine,active['session_token']),
                   lambda:self.store.activate(self.machine,self.issue()['code'])]:
            with self.assertRaises(LicenseError): fn()
        self.store.set_status(active['license_id'],False,'恢复')
        # Old sessions stay invalid after stop/restore; buyer can reactivate.
        with self.assertRaises(LicenseError): self.store.verify(self.machine,active['session_token'])

    def test_upgrade_permanent_cannot_downgrade(self):
        self.store.activate(self.machine,self.issue()['code'])
        forever=self.store.activate(self.machine,self.issue('permanent')['code'])
        self.assertIsNone(forever['expires_at'])
        with self.assertRaises(LicenseError): self.store.activate(self.machine,self.issue()['code'])

    def test_price_snapshot_old_code_unchanged(self):
        code=self.issue()
        self.store.update_plan('monthly',1800,2)
        newer=self.issue()
        self.assertEqual((newer['price_cents'],newer['months']),(1800,2))
        active=self.store.activate(self.machine,code['code'])
        self.assertEqual(active['expires_at'],add_months(self.now,1))
        self.assertEqual(self.store.codes()[-1]['price_cents'],1500)

    def test_rebind_preserves_expiry_revokes_old_tokens_and_unused_codes(self):
        active=self.store.activate(self.machine,self.issue()['code'])
        unused=self.issue()['code']
        transfer=self.store.rebind(active['license_id'],'B'*64,'换电脑')
        with self.assertRaises(LicenseError): self.store.verify(self.machine,active['session_token'])
        with self.assertRaises(LicenseError): self.store.activate(self.machine,unused)
        moved=self.store.activate('B'*64,transfer['code'])
        self.assertEqual(moved['expires_at'],active['expires_at'])
        with self.assertRaises(LicenseError): self.store.activate(self.machine,self.store.codes()[-1].get('code','invalid'))

    def test_reissue_unused_only_and_old_code_revoked(self):
        old=self.issue(); newer=self.store.reissue(old['id'],'丢失补发')
        with self.assertRaises(LicenseError): self.store.activate(self.machine,old['code'])
        self.store.activate(self.machine,newer['code'])
        with self.assertRaises(LicenseError): self.store.reissue(newer['id'],'重复补发')

    def test_revoke_unused_and_audit_without_codes(self):
        issued=self.issue()
        self.store.revoke_code(issued['id'],'订单取消')
        with self.assertRaises(LicenseError): self.store.activate(self.machine,issued['code'])
        self.assertTrue(self.store.audit())
        self.assertNotIn(issued['code'],str(self.store.codes())+str(self.store.audit()))

    def test_invalid_machine_prices_and_blank_reasons(self):
        with self.assertRaises(LicenseError): self.store.issue('random','monthly')
        for price,months in [(True,1),(-10,1),(1500,0),(1500,True)]:
            with self.assertRaises(LicenseError): self.store.update_plan('monthly',price,months)
        active=self.store.activate(self.machine,self.issue()['code'])
        with self.assertRaises(LicenseError): self.store.set_status(active['license_id'],True,'')


if __name__=='__main__': unittest.main()
