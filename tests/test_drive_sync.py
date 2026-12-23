import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from moodle_study_sync.drive_sync import sync_drive, prepare_group, DriveError
from moodle_study_sync.storage import atomic_json
from moodle_study_sync.planner import _filesystem_path


class FakeDrive:
    def __init__(self):
        self.directories = {}
        self.files = {}
        self.changes = 0
        self.fail_name = None

    def ensure_folder(self, name, parent=None, expected_id=None):
        if name == self.fail_name:
            raise DriveError('copy')
        if expected_id:
            if expected_id not in self.directories.values():
                raise DriveError('folder_missing')
            return expected_id
        key = (parent, name)
        if key not in self.directories:
            self.directories[key] = str(len(self.directories) + 1)
        return self.directories[key]

    def copy_and_check(self, source, manifest, folder_id):
        for relative in manifest.read_text(encoding='utf-8').splitlines():
            data = (source / relative).read_bytes()
            key = (folder_id, relative)
            if self.files.get(key) != data:
                self.changes += 1
                self.files[key] = data


class DriveSyncTest(unittest.TestCase):
    def setUp(self):
        scratch = Path(__file__).parent / '.tmp'
        scratch.mkdir(exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.course = {'course_id': '10', 'name': 'REDES DE COMPUTADORES', 'notebook_id': 'notebook',
            'semester': '5º SEMESTRE', 'room': 'Teoria', 'inventory': 'private/theory.json', 'enabled': True}
        self.inventory = {'course_id': '10', 'google_notebook_id': 'notebook', 'resources': []}
        atomic_json(self.root / 'private/drive-settings.json', {'enabled': True})

    def material(self, identifier, title, name, data, **extra):
        path = self.root / 'data/materials' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.inventory['resources'].append(dict(resource_id=identifier, title=title, section='Aula 1',
            local_path=path.relative_to(self.root).as_posix(), sha256=hashlib.sha256(data).hexdigest(), **extra))
        atomic_json(self.root / self.course['inventory'], self.inventory)

    def test_labs_original_pdfs_and_readable_names_are_uploaded_without_duplicates(self):
        self.material('20', 'Aula de redes', '20.pdf', b'original PDF')
        self.material('21', 'Laboratório', '21.pkt', b'lab binary')
        client = FakeDrive()
        first = sync_drive(self.root, [self.course], client=client)
        second = sync_drive(self.root, [self.course], client=client)
        self.assertEqual(first['status'], 'ok')
        self.assertEqual(second['status'], 'ok')
        self.assertEqual(first['files_verified'], 2)
        self.assertEqual(first['laboratory_files'], 1)
        self.assertEqual(client.changes, 2)
        self.assertTrue(any(path.endswith('Aula de redes.pdf') for _, path in client.files))
        self.assertIn(b'original PDF', client.files.values())
        self.assertIn((None, 'Meus Estudos'), client.directories)
        self.assertTrue(any(name == 'Redes de Computadores' for _, name in client.directories))

    def test_trailing_dot_in_original_filename_is_not_used_in_drive_payload_name(self):
        original = self.root / 'data/materials/project.'
        original.parent.mkdir(parents=True, exist_ok=True)
        _filesystem_path(original).write_bytes(b'lab project')
        # A normal Windows cleanup cannot remove a literal trailing-dot name.
        self.addCleanup(_filesystem_path(original).unlink, missing_ok=True)
        self.inventory['resources'].append({'resource_id': '20', 'title': 'Projeto.',
            'local_path': original.relative_to(self.root).as_posix(),
            'sha256': hashlib.sha256(b'lab project').hexdigest()})
        atomic_json(self.root / self.course['inventory'], self.inventory)
        record = {'entries': {json.dumps(['10', '20', '']): 'Teoria/Geral/Projeto.'}}
        stage, manifest, info = prepare_group(self.root, [self.course], record)
        relative = manifest.read_text(encoding='utf-8').strip()
        self.assertFalse(relative.endswith('.'))
        self.assertEqual((stage / relative).read_bytes(), b'lab project')
        self.assertEqual(info['files'], 1)
        self.assertEqual(_filesystem_path(original).read_bytes(), b'lab project')

    def test_updated_file_uses_same_path_and_preserves_extras_and_removed_materials(self):
        self.material('20', 'Aula', '20.pdf', b'first')
        client = FakeDrive()
        sync_drive(self.root, [self.course], client=client)
        key = next(iter(client.files))
        client.files[(key[0], 'anotacoes.txt')] = b'colleague notes'
        self.inventory['resources'] = []
        self.material('20', 'Aula', '20.pdf', b'updated')
        sync_drive(self.root, [self.course], client=client)
        self.assertEqual(client.files[key], b'updated')
        self.inventory['resources'][0]['moodle_removed'] = True
        atomic_json(self.root / self.course['inventory'], self.inventory)
        sync_drive(self.root, [self.course], client=client)
        self.assertEqual(client.files[key], b'updated')
        self.assertIn(b'colleague notes', client.files.values())

    def test_extensionless_files_with_dots_in_titles_keep_their_names(self):
        self.material('20', 'Projeto 1.2', 'project', b'lab project')
        client = FakeDrive()
        first = sync_drive(self.root, [self.course], client=client)
        before = dict(client.files)
        second = sync_drive(self.root, [self.course], client=client)
        self.assertEqual(first['status'], 'ok')
        self.assertEqual(second['status'], 'ok')
        self.assertEqual(client.files, before)
        self.assertEqual(client.changes, 1)

    def test_changed_extensions_are_recorded_without_deleting_old_remote_files(self):
        self.material('20', 'Projeto 1.2', 'project', b'lab project')
        client = FakeDrive()
        sync_drive(self.root, [self.course], client=client)
        original = next(iter(client.files))
        self.inventory['resources'] = []
        self.material('20', 'Projeto 1.2', 'project.txt', b'new project')
        sync_drive(self.root, [self.course], client=client)
        sync_drive(self.root, [self.course], client=client)
        self.assertEqual(client.files[original], b'lab project')
        self.assertEqual(len(client.files), 2)
        self.assertEqual(client.changes, 2)
        self.assertTrue(any(path.endswith('.txt') for _, path in client.files))

    def test_changed_or_outside_files_never_reach_drive(self):
        self.material('20', 'Aula', '20.pdf', b'first')
        (self.root / 'data/materials/20.pdf').write_bytes(b'changed')
        secret = self.root / 'private/token-secret.txt'
        secret.write_bytes(b'synthetic private data')
        self.inventory['resources'].append({'resource_id': '21', 'title': 'Outside',
            'local_path': 'private/token-secret.txt', 'sha256': hashlib.sha256(secret.read_bytes()).hexdigest()})
        atomic_json(self.root / self.course['inventory'], self.inventory)
        client = FakeDrive()
        report = sync_drive(self.root, [self.course], client=client)
        self.assertEqual(report['status'], 'attention_required')
        self.assertEqual(client.files, {})
        self.assertEqual(len(report['groups'][0]['issues']), 2)

    def test_theory_and_practice_share_folder_but_keep_distinct_files(self):
        self.material('20', 'Aula', '20.pdf', b'theory')
        practice = dict(self.course, course_id='11', room='Prática', inventory='private/practice.json')
        path = self.root / 'data/materials/21.py'
        path.write_bytes(b'lab code')
        atomic_json(self.root / practice['inventory'], {'course_id': '11', 'google_notebook_id': 'notebook',
            'resources': [{'resource_id': '21', 'title': 'Aula', 'local_path': 'data/materials/21.py',
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}]})
        client = FakeDrive()
        report = sync_drive(self.root, [self.course, practice], client=client)
        self.assertEqual(len(report['groups']), 1)
        self.assertEqual(len({folder for folder, _ in client.files}), 1)
        self.assertEqual(report['files_verified'], 2)
        self.assertTrue(any(name.startswith('Prática/') for _, name in client.files))

    def test_collisions_keep_stable_names_when_more_files_are_added(self):
        self.material('20', 'Aula', '20.txt', b'one')
        self.material('21', 'Aula', '21.txt', b'two')
        client = FakeDrive()
        sync_drive(self.root, [self.course], client=client)
        previous = dict(client.files)
        self.material('22', 'Aula', '22.txt', b'three')
        sync_drive(self.root, [self.course], client=client)
        self.assertTrue(previous.items() <= client.files.items())
        self.assertEqual(len(client.files), 3)

    def test_missing_known_folder_requires_review_instead_of_recreating(self):
        self.material('20', 'Aula', '20.pdf', b'PDF')
        client = FakeDrive()
        sync_drive(self.root, [self.course], client=client)
        client.directories.clear()
        report = sync_drive(self.root, [self.course], client=client)
        self.assertEqual(report['status'], 'attention_required')
        self.assertEqual(report['error_stage'], 'folder_missing')
        self.assertEqual(client.changes, 1)

    def test_temporary_local_lock_is_retried_without_duplicate_files(self):
        self.material('20', 'Aula', '20.txt', b'one')
        client = FakeDrive()
        attempts = 0

        def sometimes_locked(*args):
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise PermissionError('temporary local lock')
            return prepare_group(*args)

        with patch('moodle_study_sync.drive_sync.prepare_group', side_effect=sometimes_locked), \
                patch('moodle_study_sync.drive_sync.time.sleep'):
            report = sync_drive(self.root, [self.course], client=client)
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(attempts, 3)
        self.assertEqual(client.changes, 1)
        self.assertEqual(len(client.files), 1)

    def test_persistent_local_lock_stops_after_bounded_retries(self):
        self.material('20', 'Aula', '20.txt', b'one')
        client = FakeDrive()
        with patch('moodle_study_sync.drive_sync.prepare_group', side_effect=PermissionError('locked')) as prepare, \
                patch('moodle_study_sync.drive_sync.time.sleep'):
            report = sync_drive(self.root, [self.course], client=client)
        self.assertEqual(prepare.call_count, 4)
        self.assertEqual(report['status'], 'attention_required')
        self.assertEqual(report['groups'][0]['error_stage'], 'local_access')
        self.assertEqual(client.files, {})

    def test_paused_courses_and_unlisted_staging_files_are_not_uploaded(self):
        self.material('20', 'Aula', '20.txt', b'one')
        record = {}
        stage, _, _ = prepare_group(self.root, [self.course], record)
        (stage / 'not-listed.txt').write_bytes(b'not a selected material')
        client = FakeDrive()
        sync_drive(self.root, [self.course], client=client)
        self.assertNotIn(b'not a selected material', client.files.values())
        self.course['enabled'] = False
        self.assertEqual(sync_drive(self.root, [self.course], client=client)['files_verified'], 0)
