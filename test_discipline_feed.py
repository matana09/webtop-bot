import copy
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import notifier
from discipline_feed import discipline_key, legacy_discipline_key, merge_discipline_notifications
from webtop_service import WebtopService

STUDENT = 'selected-student'
GROUP = '123456@g.us'
OLD = {'eventDate': '2026-10-08T00:00:00', 'eventType': 'מילה טובה',
       'subjectName': 'מתמטיקה', 'teacherName': 'מורה למתמטיקה', 'studyGroupID': 123}
CARD = {'status': True, 'data': {'diciplineEvents': [OLD]}}
NOTICE = {'moduleName': 'lessonEvents', 'studentID': STUDENT,
          'message': 'מיה, נרשם לך מילה טובה במתמטיקה בתאריך 23/10/2026 בשיעור 3',
          'extra_data': 'date=23/10/2026&hour=3&studyGroupID=123&eventCode=787026'}


def preview(*rows):
    return {'status': True, 'data': {'personalNotifications': list(rows)}}


class MergeTests(unittest.TestCase):
    def test_today_is_added_while_pupil_card_lags_without_mutating_it(self):
        original = copy.deepcopy(CARD)
        data = merge_discipline_notifications(CARD, preview(NOTICE), STUDENT)
        event = data['data']['diciplineEvents'][-1]
        self.assertEqual(event['eventDate'], '2026-10-23T00:00:00')
        self.assertEqual(event['subjectName'], 'מתמטיקה')
        self.assertEqual(event['teacherName'], OLD['teacherName'])
        self.assertEqual(event['hourNum'], 3)
        self.assertEqual(CARD, original)

    def test_card_catches_up_without_duplicating_the_notification(self):
        data = merge_discipline_notifications(CARD, preview(NOTICE, NOTICE), STUDENT)
        self.assertEqual(len(data['data']['diciplineEvents']), 2)
        data['data']['diciplineEvents'][-1]['teacherName'] = 'שם מעודכן'
        again = merge_discipline_notifications(data, preview(NOTICE), STUDENT)
        self.assertEqual(len(again['data']['diciplineEvents']), 2)

    def test_other_children_and_non_lesson_notifications_are_excluded(self):
        for change in ({'studentID': 'another-child'}, {'studentID': None},
                       {'moduleName': 'lessonSubjectHomework'}):
            with self.subTest(change=change):
                data = merge_discipline_notifications(CARD, preview({**NOTICE, **change}), STUDENT)
                self.assertEqual(data, CARD)

    def test_missing_student_or_invalid_dates_cannot_generate_alerts(self):
        self.assertEqual(merge_discipline_notifications(CARD, preview(NOTICE), ''), CARD)
        for extra in ('date=24/10/2026&studyGroupID=123&eventCode=787026',
                      'date=23/10/2026&studyGroupID=invalid&eventCode=787026', ''):
            with self.subTest(extra=extra):
                self.assertEqual(merge_discipline_notifications(CARD, preview({**NOTICE, 'extra_data': extra}), STUDENT), CARD)

    def test_first_event_in_a_subject_keeps_its_key_when_teacher_appears_later(self):
        data = merge_discipline_notifications({'status': True, 'data': {}}, preview(NOTICE), STUDENT)
        event = data['data']['diciplineEvents'][0]
        self.assertEqual(discipline_key(event), discipline_key({**event, 'teacherName': 'המורה'}))


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_service_merges_the_selected_students_notification(self):
        service = WebtopService()
        client = SimpleNamespace(request=AsyncMock(return_value=SimpleNamespace(status_code=200, json=lambda: CARD)),
                                 get_preview_unread_notifications=AsyncMock(return_value=preview(NOTICE)))
        service._ensure_client = AsyncMock(return_value=client)
        service._student_data = {'id': STUDENT}
        result = await service.get_discipline_events()
        self.assertEqual(len(result['data']['diciplineEvents']), 2)
        client.get_preview_unread_notifications.assert_awaited_once()

    async def test_menu_failure_preserves_the_existing_pupil_card(self):
        service = WebtopService()
        client = SimpleNamespace(request=AsyncMock(return_value=SimpleNamespace(status_code=200, json=lambda: CARD)),
                                 get_preview_unread_notifications=AsyncMock(side_effect=RuntimeError('offline')))
        service._ensure_client = AsyncMock(return_value=client)
        self.assertEqual(await service.get_discipline_events(), CARD)


class AlertTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_math_praise_delivers_once_and_legacy_history_does_not_replay(self):
        state = {'initialized': True, 'discipline': [legacy_discipline_key(OLD)],
                 'homework': [], 'messages': [], 'pending_messages': {}}
        data = merge_discipline_notifications(CARD, preview(NOTICE), STUDENT)
        bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=1)))
        with (patch.object(notifier, '_load', return_value=state),
              patch.object(notifier, '_save'), patch.object(notifier, 'ALLOWED_CHAT_IDS', [GROUP]),
              patch.object(notifier.webtop, 'get_discipline_events', AsyncMock(return_value=data)),
              patch.object(notifier.webtop, 'get_homework', AsyncMock(return_value={'status': True, 'data': []})),
              patch.object(notifier.webtop, 'get_messages', AsyncMock(return_value=[])),
              patch.object(notifier.main_screen_state, 'add_notification_msg'),
              patch.object(notifier.asyncio, 'sleep', AsyncMock())):
            await notifier.check_notifications(SimpleNamespace(bot=bot))
            bot.send_message.assert_awaited_once()
            self.assertEqual(bot.send_message.await_args.kwargs['chat_id'], GROUP)
            self.assertIn('23/10/2026', bot.send_message.await_args.kwargs['text'])
            self.assertIn('מילה טובה', bot.send_message.await_args.kwargs['text'])
            # A later pupil-card result has the same identity even with a new teacher label.
            data['data']['diciplineEvents'][-1]['teacherName'] = 'שם מעודכן'
            await notifier.check_notifications(SimpleNamespace(bot=bot))
            bot.send_message.assert_awaited_once()
        self.assertEqual(len(state['discipline']), 2)
