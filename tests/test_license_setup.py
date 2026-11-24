import json
from pathlib import Path
import tempfile
import unittest
from license_server.cli import initialize
from license_server.settings import Settings


class SetupTests(unittest.TestCase):
    def test_init_is_durable_and_public_config_has_no_secrets(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            result=initialize(root,'seller','long-test-password-123')
            settings=Settings.from_file(result['settings_path'])
            public=json.loads(Path(result['client_config_path']).read_text(encoding='utf8'))
            self.assertEqual(public['public_key'],settings.public_key)
            self.assertTrue(public['allow_loopback'])
            self.assertNotIn('private',str(public));self.assertNotIn('pepper',str(public))
            before=Path(result['settings_path']).read_bytes()
            with self.assertRaises(FileExistsError): initialize(root,'other','another-long-password')
            self.assertEqual(Path(result['settings_path']).read_bytes(),before)


if __name__=='__main__': unittest.main()
