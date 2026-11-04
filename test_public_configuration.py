"""Regression tests with synthetic configuration, never a real class timetable."""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import schedule_overrides
import supplies
import vacation_calendar
from formatters import homework_subject_name
from school_reminders import SchoolReminders, load_calendar


class PublicConfigurationTests(unittest.TestCase):
    def test_school_configuration_ships_empty(self):
        self.assertEqual(schedule_overrides.OVERRIDES, {})
        self.assertEqual(supplies.BY_SUBJECT, {})
        self.assertEqual(supplies.BY_WEEKDAY, {})
        self.assertEqual(vacation_calendar.VACATIONS, [])
        self.assertEqual(vacation_calendar.SHORT_DAYS, [])
        self.assertEqual(load_calendar()['events'], [])

    def test_subject_is_not_reclassified_by_a_private_weekday_assumption(self):
        for weekday in range(1, 8):
            self.assertEqual(homework_subject_name({'subject_name': 'Mathematics'}, weekday), 'Mathematics')
            self.assertEqual(homework_subject_name({'subject_name': 'מתמטיקה'}, weekday), 'מתמטיקה')

    def test_supplies_follow_synthetic_lessons_and_weekday_configuration(self):
        with patch.object(supplies, 'BY_SUBJECT', {'Science': ('Notebook',)}), \
                patch.object(supplies, 'BY_WEEKDAY', {2: ('Extra notebook',)}):
            result = dict(supplies.for_lessons([('Science', '', '')], day_idx=2))
            self.assertEqual(result['Science'], ('Notebook',))
            self.assertIn(('Extra notebook',), result.values())
            self.assertEqual(supplies.for_lessons([], day_idx=2), [])

    def test_missing_explicit_calendar_path_is_not_silently_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                load_calendar(Path(directory) / 'missing.json')

    def test_reminder_plan_uses_only_synthetic_supplied_dates(self):
        data = {'class_name': 'Example class', 'timezone': 'Asia/Jerusalem',
                'reminder_hour': 17, 'days_before': [7, 1], 'notes': [],
                'events': [{'id': 'example-exam', 'kind': 'exam',
                            'date': '2030-02-20', 'title': 'Example assessment'}]}
        engine = SchoolReminders(data, ':memory:', '123456789@g.us')
        try:
            self.assertEqual({when.date() for _, _, _, when in engine.plan},
                             {date(2030, 2, 13), date(2030, 2, 19)})
        finally:
            engine.close()
