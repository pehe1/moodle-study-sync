import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from moodle_study_sync.drive_sync import DriveError, Rclone


class DriveMetadataTest(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).parent / '.tmp'
        scratch.mkdir(exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name).resolve()
        (self.home / 'bin').mkdir()
        (self.home / 'bin/rclone.exe').touch()
        (self.home / 'drive').mkdir()
        (self.home / 'drive/rclone.conf').write_text('[study-drive]\ntoken = ' +
            json.dumps({'access_token': 'synthetic-access'}) + '\n', encoding='utf-8')

    def client(self):
        with patch('moodle_study_sync.drive_sync.private_home', return_value=self.home):
            return Rclone()

    def test_official_link_is_read_back_with_the_existing_scoped_authorization(self):
        response = Mock()
        response.json.return_value = {'id': 'folder-id', 'mimeType': 'application/vnd.google-apps.folder',
            'webViewLink': 'https://drive.google.com/drive/folders/folder-id'}
        with patch('moodle_study_sync.drive_sync.requests.get', return_value=response) as get:
            self.assertEqual(self.client().folder_url('folder-id'), response.json.return_value['webViewLink'])
        self.assertEqual(get.call_args.kwargs['headers'], {'Authorization': 'Bearer synthetic-access'})
        self.assertEqual(get.call_args.kwargs['params']['fields'], 'id,mimeType,webViewLink')

    def test_unrelated_links_and_wrong_folder_identity_are_rejected(self):
        for data in [{'id': 'folder-id', 'mimeType': 'application/vnd.google-apps.folder',
                      'webViewLink': 'https://example.org/folders/folder-id'},
                     {'id': 'other-id', 'mimeType': 'application/vnd.google-apps.folder',
                      'webViewLink': 'https://drive.google.com/drive/folders/other-id'}]:
            response = Mock()
            response.json.return_value = data
            with patch('moodle_study_sync.drive_sync.requests.get', return_value=response):
                with self.assertRaises(DriveError):
                    self.client().folder_url('folder-id')

    def test_missing_authorization_does_not_make_an_unauthenticated_request(self):
        (self.home / 'drive/rclone.conf').write_text('[study-drive]\n', encoding='utf-8')
        with patch('moodle_study_sync.drive_sync.requests.get') as get:
            with self.assertRaises(DriveError):
                self.client().folder_url('folder-id')
            get.assert_not_called()
