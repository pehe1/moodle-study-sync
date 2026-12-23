import configparser
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from moodle_study_sync.drive_login import connect, prepare_config, save_client, validate_client
from moodle_study_sync.storage import atomic_json


class DriveLoginTest(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).parent / '.tmp'
        scratch.mkdir(exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.home = self.root / 'separate-private-home'
        self.home.mkdir()
        patcher = patch('moodle_study_sync.drive_login.private_home', return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.document = {'installed': {'client_id': '123-synthetic.apps.googleusercontent.com',
            'client_secret': 'synthetic-secret', 'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
            'token_uri': 'https://oauth2.googleapis.com/token', 'redirect_uris': ['http://localhost']}}

    def test_rejects_web_clients_and_unexpected_authorization_endpoints(self):
        for bad in [{'web': self.document['installed']},
                    {'installed': dict(self.document['installed'], token_uri='https://example.org/token')},
                    {'installed': dict(self.document['installed'], redirect_uris=['https://example.org/return'])},
                    {'installed': dict(self.document['installed'], client_secret='secret\nnew-setting=value')}]:
            with self.assertRaises(ValueError):
                save_client(bad, self.root)
        self.assertFalse((self.home / 'drive/oauth-client.json').exists())

    def test_replaces_unusable_shared_token_and_keeps_secrets_in_private_config(self):
        path = self.home / 'drive/rclone.conf'
        path.parent.mkdir()
        path.write_text('[study-drive]\ntype = drive\ntoken = old-shared-token\n', encoding='utf-8')
        save_client(self.document, self.root)
        output = prepare_config(self.root)
        config = configparser.RawConfigParser()
        config.read(output, encoding='utf-8')
        self.assertFalse(config.has_option('study-drive', 'token'))
        self.assertEqual(config.get('study-drive', 'client_id'), self.document['installed']['client_id'])
        self.assertEqual(config.get('study-drive', 'scope'), 'drive.file')
        self.assertFalse((self.root / 'private/oauth-client.json').exists())

    def test_refuses_to_switch_client_after_folders_are_linked(self):
        save_client(self.document, self.root)
        prepare_config(self.root)
        atomic_json(self.root / 'private/drive-settings.json', {'enabled': True, 'root_folder_id': 'existing-folder'})
        different = deepcopy(self.document)
        different['installed']['client_id'] = '456-other.apps.googleusercontent.com'
        with self.assertRaises(ValueError):
            save_client(different, self.root)
        self.assertEqual(json.loads((self.home / 'drive/oauth-client.json').read_text())['installed']['client_id'],
                         self.document['installed']['client_id'])

    def test_missing_client_configuration_fails_before_opening_browser(self):
        (self.home / 'bin').mkdir()
        (self.home / 'bin/rclone.exe').touch()
        with patch('moodle_study_sync.drive_login.subprocess.run') as run:
            with self.assertRaises(ValueError):
                connect(self.root)
            run.assert_not_called()

    def test_reconnect_uses_saved_client_without_secrets_in_process_arguments(self):
        (self.home / 'bin').mkdir()
        (self.home / 'bin/rclone.exe').touch()
        save_client(self.document, self.root)
        with patch('moodle_study_sync.drive_login.subprocess.run', return_value=SimpleNamespace(returncode=0)) as run, \
                patch('moodle_study_sync.drive_login.Rclone') as rclone:
            connect(self.root)
        args = run.call_args.args[0]
        self.assertIn('reconnect', args)
        self.assertNotIn(self.document['installed']['client_secret'], args)
        self.assertIsNotNone(run.call_args.kwargs['stdout'])
        self.assertTrue(json.loads((self.root / 'private/drive-settings.json').read_text())['enabled'])
        rclone.return_value.folders.assert_called_once()
