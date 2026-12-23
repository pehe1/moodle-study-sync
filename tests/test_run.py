from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from moodle_study_sync.run import execute


class RunTest(unittest.TestCase):
    def test_drive_failure_does_not_stop_notebook_and_requires_attention(self):
        scratch = Path(__file__).parent / '.tmp'
        scratch.mkdir(exist_ok=True)
        courses = [{'course_id': '1', 'notebook_id': 'destination', 'name': 'Matéria'}]
        with tempfile.TemporaryDirectory(dir=scratch) as temporary, \
                patch('moodle_study_sync.run.load_settings', return_value=({}, courses)), \
                patch('moodle_study_sync.run.set_allowed_courses'), patch('moodle_study_sync.run.collect'), \
                patch('moodle_study_sync.run.import_materials'), \
                patch('moodle_study_sync.run.sync_drive', return_value={'status': 'attention_required'}), \
                patch('moodle_study_sync.run.send_all', new_callable=AsyncMock,
                      return_value=[dict(courses[0], status='ok', summary={'current': 1})]) as send:
            report, code = execute(temporary)
            self.assertEqual(code, 3)
            self.assertEqual(report['drive']['status'], 'attention_required')
            send.assert_awaited_once()

    def test_notebook_failure_preserves_completed_drive_report(self):
        scratch = Path(__file__).parent / '.tmp'
        scratch.mkdir(exist_ok=True)
        courses = [{'course_id': '1', 'notebook_id': 'destination', 'name': 'Matéria'}]
        with tempfile.TemporaryDirectory(dir=scratch) as temporary, \
                patch('moodle_study_sync.run.load_settings', return_value=({}, courses)), \
                patch('moodle_study_sync.run.set_allowed_courses'), patch('moodle_study_sync.run.collect'), \
                patch('moodle_study_sync.run.import_materials'), \
                patch('moodle_study_sync.run.sync_drive', return_value={'status': 'ok', 'files_verified': 2}), \
                patch('moodle_study_sync.run.send_all', new_callable=AsyncMock, side_effect=PermissionError('expired')):
            report, code = execute(temporary)
            self.assertEqual(code, 3)
            self.assertEqual(report['drive']['status'], 'ok')
            self.assertEqual(report['courses'][0]['error_type'], 'PermissionError')

    def test_drive_only_does_not_collect_moodle_or_send_to_notebook(self):
        scratch = Path(__file__).parent / '.tmp'
        scratch.mkdir(exist_ok=True)
        courses = [{'course_id': '1', 'notebook_id': 'destination', 'name': 'Matéria'}]
        with tempfile.TemporaryDirectory(dir=scratch) as temporary, \
                patch('moodle_study_sync.run.load_settings', return_value=({}, courses)), \
                patch('moodle_study_sync.run.collect') as collect, \
                patch('moodle_study_sync.run.sync_drive', return_value={'status': 'ok', 'files_verified': 2}), \
                patch('moodle_study_sync.run.send_all', new_callable=AsyncMock) as send:
            report, code = execute(temporary, drive_only=True)
            self.assertEqual(code, 0)
            self.assertEqual(report['drive']['files_verified'], 2)
            collect.assert_not_called()
            send.assert_not_awaited()

    def test_import_timeout_keeps_other_courses_and_does_not_send_stale_inventory(self):
        scratch = Path(__file__).parent / '.tmp'
        scratch.mkdir(exist_ok=True)
        courses = [{'course_id': str(i), 'notebook_id': f'destination-{i}', 'name': f'Matéria {i}'} for i in range(1, 4)]
        good = [courses[0], courses[2]]
        reports = [dict(c, status='ok', summary={'current': 2}) for c in good]
        with tempfile.TemporaryDirectory(dir=scratch) as temporary, \
                patch('moodle_study_sync.run.load_settings', return_value=({}, courses)), \
                patch('moodle_study_sync.run.set_allowed_courses'), patch('moodle_study_sync.run.collect'), \
                patch('moodle_study_sync.run.import_materials', side_effect=[None, subprocess.TimeoutExpired('import', 300), None]), \
                patch('moodle_study_sync.run.send_all', new_callable=AsyncMock, return_value=reports) as send:
            root = Path(temporary).resolve()
            report, code = execute(root)
            send.assert_awaited_once_with(root, {}, good, 300)
            self.assertEqual(code, 3)
            self.assertEqual(report['summary'], {'current': 4})
            failure = next(row for row in report['courses'] if row['course_id'] == '2')
            self.assertEqual(failure['error_stage'], 'organizing')
            self.assertEqual(failure['error_type'], 'TimeoutExpired')
            self.assertTrue((root / 'private/last-course-2.json').is_file())
