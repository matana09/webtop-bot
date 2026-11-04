import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from grade_alerts import GradeAlerts


GROUP = '123456@g.us'
GRADE = {'evaluationID': 123, 'subject': 'מתמטיקה', 'title': 'מבדק',
         'date': '2026-10-25T00:00:00', 'type': 'בוחן', 'grade': None,
         'assessment': 'עלייך לחזור על החומר הנלמד'}


class GradeAlertTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'grades.sqlite'
        self.gateway = SimpleNamespace(send=AsyncMock(return_value={'id': 'sent'}))
        self.notice = {'moduleName': 'grades', 'studentID': 'selected',
                       'date': datetime.now(ZoneInfo('Asia/Jerusalem')).isoformat(),
                       'extra_data': 'evaluationEventID=123&divisionID=1'}
        self.service = SimpleNamespace(encrypted_student_id='selected',
            get_grades=AsyncMock(return_value={'status': True, 'data': [GRADE]}),
            get_notifications=AsyncMock(return_value={'status': True, 'data': {'personalNotifications': [self.notice]}}))
        self.alerts = GradeAlerts(self.path, self.gateway, GROUP, self.service)
        self.addCleanup(lambda: self.alerts.close())

    async def test_recent_notice_delivers_written_assessment_once_to_group(self):
        await self.alerts.run_due()
        self.gateway.send.assert_awaited_once()
        call = self.gateway.send.await_args
        self.assertEqual(call.args[1]['chatId'], GROUP)
        text = call.args[1]['text']
        for expected in ('מתמטיקה', '25/10/2026', GRADE['assessment']):
            self.assertIn(expected, text)
        self.assertIn('school-grade:', call.kwargs['idempotency_key'])
        await self.alerts.run_due()
        self.gateway.send.assert_awaited_once()

    async def test_history_is_baselined_and_new_grades_and_changes_alert(self):
        self.service.get_notifications.return_value['data']['personalNotifications'] = []
        await self.alerts.run_due()
        self.gateway.send.assert_not_awaited()
        self.service.get_grades.return_value = {'status': True, 'data': [GRADE, {**GRADE, 'evaluationID': 456, 'grade': 0}]}
        await self.alerts.run_due()
        self.gateway.send.assert_awaited_once()
        self.assertIn('→ 0', self.gateway.send.await_args.args[1]['text'])
        self.service.get_grades.return_value['data'][0] = {**GRADE, 'assessment': 'Updated assessment'}
        await self.alerts.run_due()
        self.assertEqual(self.gateway.send.await_count, 2)
        self.assertIn('Updated assessment', self.gateway.send.await_args.args[1]['text'])

    async def test_bootstrap_uses_posted_date_not_exam_date_and_filters_student(self):
        for changes in ({'studentID': 'another'}, {'moduleName': 'lessonEvents'},
                        {'date': (datetime.now(ZoneInfo('Asia/Jerusalem')) - timedelta(days=8)).isoformat()}):
            with self.subTest(changes=changes):
                other = GradeAlerts(':memory:', self.gateway, GROUP, self.service)
                self.service.get_notifications.return_value['data']['personalNotifications'] = [{**self.notice, **changes}]
                await other.run_due()
                other.close()
        self.gateway.send.assert_not_awaited()

    async def test_delivery_failure_retries_same_key_after_restart_even_if_feed_fails(self):
        self.gateway.send.side_effect = TimeoutError('uncertain')
        await self.alerts.run_due()
        key = self.gateway.send.await_args.kwargs['idempotency_key']
        self.alerts.close()
        self.alerts = GradeAlerts(self.path, self.gateway, GROUP, self.service)
        self.gateway.send.side_effect = None
        self.service.get_grades.side_effect = OSError('offline')
        await self.alerts.run_due()
        self.assertEqual(self.gateway.send.await_args.kwargs['idempotency_key'], key)
        self.assertEqual(self.alerts.db.execute('SELECT status FROM deliveries').fetchone()[0], 'sent')

    async def test_failed_initial_read_retries_instead_of_marking_initialized(self):
        self.service.get_notifications.return_value = {'status': False}
        await self.alerts.run_due()
        self.assertIsNone(self.alerts.db.execute("SELECT value FROM meta WHERE key='initialized'").fetchone())
        self.gateway.send.assert_not_awaited()
        self.service.get_notifications.return_value = {'status': True, 'data': {'personalNotifications': [self.notice]}}
        await self.alerts.run_due()
        self.gateway.send.assert_awaited_once()

    async def test_deleted_and_unpublished_grades_do_not_alert(self):
        self.service.get_grades.return_value = {'status': True, 'data': [
            {**GRADE, 'isDeleted': 1}, {**GRADE, 'evaluationID': 456, 'assessment': None}]}
        await self.alerts.run_due()
        self.gateway.send.assert_not_awaited()
        self.service.get_grades.return_value = {'status': True, 'data': [{**GRADE, 'evaluationID': 456}]}
        await self.alerts.run_due()
        self.gateway.send.assert_awaited_once()

    async def test_old_uncertain_delivery_is_held_for_review(self):
        self.gateway.send.side_effect = TimeoutError()
        await self.alerts.run_due()
        with self.alerts.db:
            self.alerts.db.execute('UPDATE deliveries SET first_attempt=0')
        await self.alerts.run_due()
        self.gateway.send.assert_awaited_once()
        self.assertEqual(self.alerts.db.execute('SELECT status FROM deliveries').fetchone()[0], 'needs_review')

    def test_private_recipient_is_rejected(self):
        with self.assertRaises(ValueError):
            GradeAlerts(':memory:', self.gateway, '972521234567@c.us', self.service)


if __name__ == '__main__':
    unittest.main()
