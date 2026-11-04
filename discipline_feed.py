"""Supplement the delayed pupil card with this student's live lesson notifications."""
from datetime import datetime
import re
from urllib.parse import parse_qs


def discipline_key(event):
    """Keep one identity when a notification later appears in the pupil card."""
    group = event.get('studyGroupID')
    owner = f'group:{group}' if group not in (None, '') else event.get('teacherName') or ''
    return '|'.join([(event.get('eventDate') or '')[:10], event.get('eventType') or '',
                     event.get('subjectName') or '', owner])


def legacy_discipline_key(event):
    return '|'.join([(event.get('eventDate') or '')[:10], event.get('eventType') or '',
                     event.get('subjectName') or '', event.get('teacherName') or ''])


def merge_discipline_notifications(card, preview, student_id):
    if (not student_id or not isinstance(card, dict) or not card.get('status') or
            not isinstance(card.get('data'), dict) or not isinstance(preview, dict) or
            not preview.get('status') or not isinstance(preview.get('data'), dict)):
        return card
    events = list(card['data'].get('diciplineEvents') or [])
    seen = {discipline_key(event) for event in events}
    groups = {str(event['studyGroupID']): event for event in events
              if event.get('studyGroupID') not in (None, '')}
    for notice in preview['data'].get('personalNotifications') or []:
        if (not isinstance(notice, dict) or notice.get('moduleName') != 'lessonEvents' or
                notice.get('studentID') != student_id):
            continue
        message = notice.get('message')
        extra = notice.get('extra_data')
        if not isinstance(message, str) or not isinstance(extra, str):
            continue
        match = re.search(r'נרשם לך (.+?) ב(.+?) בתאריך (\d{2}/\d{2}/\d{4}) בשיעור (\d+)', message)
        if not match:
            continue
        event_type, subject, display_date, hour = match.groups()
        fields = parse_qs(extra)
        raw_date = fields.get('date', [''])[0]
        group = fields.get('studyGroupID', [''])[0]
        code = fields.get('eventCode', [''])[0]
        if raw_date != display_date or not group.isdigit() or not code.isdigit():
            continue
        try:
            day = datetime.strptime(raw_date, '%d/%m/%Y').date()
        except ValueError:
            continue
        template = groups.get(group, {})
        event = {'eventDate': day.isoformat() + 'T00:00:00', 'eventType': event_type.strip(),
                 'subjectName': subject.strip(), 'teacherName': template.get('teacherName') or '',
                 'studyGroupID': int(group), 'eventCode': int(code), 'hourNum': int(hour),
                 'remark': None, 'source': 'school-notification'}
        key = discipline_key(event)
        if key not in seen:
            events.append(event)
            seen.add(key)
    return {**card, 'data': {**card['data'], 'diciplineEvents': events}}
