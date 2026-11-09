from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from moodle_study_sync.run import execute


class RunTest(unittest.TestCase):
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
