"""Hebrew free-text requests for WhatsApp. No model, API key or Telegram changes."""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


HELP = (
    '🎒 אני ילקוטון, הבוט שלכם לבית הספר. אפשר לכתוב לי בחופשיות בעברית.\n\n'
    'למשל:\n'
    'ילקוטון מערכת — המערכת למחר\n'
    'מה יש מחר? — שיעורים והציוד לתיק\n'
    'ילקוטון שיעורי בית — שיעורי הבית של היום\n'
    'מה היו שיעורי הבית ביום שני?\n'
    'היו שיעורי בית בכפל וחילוק? — חיפוש ב־7 הימים האחרונים\n'
    'שיעורי בית למחר או ליום חמישי\n'
    'ילקוטון סיכום — סיכום היום\n'
    'ילקוטון מערכת שעות — תמונת המערכת השבועית\n\n'
    'ילקוטון מבחנים ומשימות הצלחה — לוח המועדים והתזכורות\n'
    'לוח חופשות — החופשות והקייטנות כמו בטלגרם\n'
    'מתי חנוכה? מתי חוזרים מפסח? מה החופש הבא?\n'
    'אפשר גם לשאול: האם התקבלה מילה טובה?\n'
    'יש חדש היום? — מילים טובות, שיעורי בית והודעות מהיום\n'
    'החיבור עובד? — בדיקה חיה של החיבור לבית הספר\n'
    'אפשר גם לציין תאריך, למשל: שיעורי בית ל־25/10.\n'
    'אין צורך לכתוב את השם שלי בכל הודעה.'
)


def israel_today():
    return datetime.now(ZoneInfo('Asia/Jerusalem')).date()


@dataclass(frozen=True)
class Request:
    kind: str
    day: date | None = None
    week: int = 0
    error: str = ''
    vacation: str = ''
    topic: str = ''


def _homework_topic(text):
    """Extract a subject/topic without treating query and date words as keywords."""
    text = re.sub(r'\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.]\d{1,2}(?:[/.]\d{2,4})?', ' ', text)
    text = re.sub(r'ש(?:י)?עורי\s+(?:ה)?בית|ש[.\s]*ב\b|homework|ש(?:י)?עורים', ' ', text)
    text = re.sub(r'(?:^|\s)(?:ב|ל|ו)?(?:יום\s+)?(?:ראשון|שני|שלישי|רביעי|חמישי|שישי|שבת|[אבגדהו][׳\'])(?=\s|$)', ' ', text)
    ignored = {'האם', 'היה', 'היו', 'יש', 'מה', 'הם', 'של', 'את', 'לי', 'לנו', 'הילד',
               'נתנו', 'ניתנו', 'קיבלנו', 'קיבל', 'אפשר', 'לבדוק', 'תבדוק', 'חפש', 'תחפש',
               'בבקשה', 'בנושא', 'במקצוע', 'ב', 'ל', 'היום', 'להיום', 'אתמול', 'מאתמול',
               'מחר', 'למחר', 'מחרתיים', 'שלשום', 'ביום', 'ליום', 'יום', 'בתאריך', 'לתאריך',
               'השבוע', 'שבוע', 'שעבר', 'הבא', 'האחרון', 'האחרונה',
               'were', 'was', 'there', 'any', 'is', 'in', 'on', 'for', 'the', 'please',
               'today', 'tomorrow', 'yesterday'}
    words = [word for word in text.split() if word not in ignored and word.strip('בל־')]
    if words and words[0].startswith('ב') and len(words[0]) > 2:
        words[0] = words[0][1:]
    return ' '.join(words)


def week_offset(day, today):
    return ((day - timedelta(days=(day.weekday() + 1) % 7)) -
            (today - timedelta(days=(today.weekday() + 1) % 7))).days // 7


def _target_day(text, today, default):
    iso = re.search(r'(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)', text)
    numeric = re.search(r'(?<!\d)(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2}|\d{4}))?(?!\d)', text)
    if iso or numeric:
        try:
            if iso:
                year, month, day = map(int, iso.groups())
            else:
                day, month = map(int, numeric.groups()[:2])
                year = int(numeric[3]) if numeric[3] else today.year
                if year < 100:
                    year += 2000
            return date(year, month, day), True
        except ValueError:
            raise ValueError('התאריך אינו תקין. כתבו יום וחודש, למשל 25/10.')
    if 'מחרתיים' in text or 'day after tomorrow' in text:
        return today + timedelta(days=2), True
    if 'שלשום' in text:
        return today - timedelta(days=2), True
    for words, delta in ((('אתמול', 'yesterday'), -1), (('מחר', 'tomorrow'), 1),
                         (('היום', 'today'), 0)):
        if any(word in text for word in words):
            return today + timedelta(days=delta), True
    days = (('ראשון', 'sunday'), ('שני', 'monday'), ('שלישי', 'tuesday'),
            ('רביעי', 'wednesday'), ('חמישי', 'thursday'), ('שישי', 'friday'), ('שבת', 'saturday'))
    weekday = None
    for index, aliases in enumerate(days):
        if any(re.search(r'(?:^|\s)(?:וב|ול|ביום\s*|ליום\s*|יום\s*|ב|ל|ו)?' +
                         re.escape(alias) + r'(?:\s|$)', text) for alias in aliases):
            weekday = (index + 6) % 7
            break
    if weekday is None:
        letter = re.search(r'(?:ל?יום|ביום)\s+([אבגדהו])(?:[\s\'׳״]|$)', text)
        if letter:
            weekday = ('אבגדהו'.index(letter[1]) + 6) % 7
    next_week = 'שבוע הבא' in text or 'next week' in text
    last_week = 'שבוע שעבר' in text or 'last week' in text
    if weekday is not None:
        if next_week or last_week or 'השבוע' in text:
            sunday = today - timedelta(days=(today.weekday() + 1) % 7)
            return sunday + timedelta(days=(weekday + 1) % 7 + 7 * (1 if next_week else -1 if last_week else 0)), True
        past = bool(re.search(r'היו|היה|שעבר|האחרון|past|last', text))
        delta = -((today.weekday() - weekday) % 7) if past else (weekday - today.weekday()) % 7
        if delta == 0 and ('שעבר' in text or 'last' in text):
            delta = -7
        elif delta == 0 and ('הבא' in text or 'next' in text):
            delta = 7
        return today + timedelta(days=delta), True
    if next_week or last_week:
        raise ValueError('לאיזה יום בשבוע? למשל: שיעורי בית ליום ראשון בשבוע הבא.')
    if re.search(r'ל?יום\s+[xא-ת]|לתאריך|בתאריך|\d', text):
        raise ValueError('לאיזה יום או תאריך התכוונתם? למשל: ליום רביעי או ל־25/10.')
    return default, False


def parse_request(body, today=None, previous=None):
    today = today or israel_today()
    text = re.sub(r'[\u0591-\u05c7]', '', body.lower())
    text = re.sub(r'(?<!\w)(?:ילקוטון|ילקוטן|yalkuton)(?!\w)', ' ', text)
    text = re.sub(r'[?!,;:־–—"״]', ' ', text)
    text = ' '.join(text.split())
    if text in ('', '0', '/start', '/menu', 'menu', 'תפריט', 'התחלה', 'עזרה', 'help', 'שלום', 'היי', 'הי', 'hello'):
        return Request('help')
    if re.fullmatch(r'(?:האם\s+)?(?:החיבור עובד|הבוט עובד|אתה עובד|אתה מחובר|החיבור תקין|בדיקת חיבור|בדוק חיבור|connection status|status|are you working)', text):
        return Request('connection')
    news = bool(re.search(r'(?:יש|מה)\s+חדש|עדכונים|חדשות|any news|anything new', text))
    homework = bool(re.search(r'ש(?:י)?עורי\s+(?:ה)?בית|ש[.\s]*ב\b|homework', text))
    summary = bool(re.search(r'סיכום|סכם|מה\s+למד(?:ו|נו)|summary', text))
    praise = bool(re.search(r'מיל(?:ה|ים)\s+טוב(?:ה|ות)|שבח|good word', text))
    image = bool(re.search(r'מערכת\s+(?:ה)?שעות|מערכת\s+שבועית|תמונ[הת].*מערכת|מערכת.*תמונ[הת]|timetable', text))
    # Parents commonly abbreviate homework to "שיעורים". Only explicit lesson/
    # timetable language should turn that word into a schedule request.
    lessons = bool(re.search(r'מערכת|schedule|לומדים|לומד|אילו\s+שיעורים|איזה\s+שיעורים|מתי\s+מסיימים|ציוד|לתיק', text))
    shorthand = bool(re.search(r'(?:^|\s)[והבל]?ש(?:י)?עורים(?:\s|$)', text))
    homework = homework or (shorthand and not lessons)
    schedule = lessons or bool(re.search(r'מה\s+(?:יש|יהיה|למחר|להביא)', text))
    calendar = bool(re.search(r'מבחן|מבחנ|בחינ|משימ(?:ת|ות)\s+הצלחה|exams?|success tasks?', text))
    from vacation_queries import vacation_topic
    vacation = vacation_topic(text)
    if vacation and not (homework or summary or praise or calendar):
        # A named holiday bypasses weekday/date parsing (e.g. יום העצמאות).
        if vacation not in ('list', 'next'):
            years = {int(year) for year in re.findall(r'(?<!\d)(20\d{2})(?!\d)', text)}
            if years:
                import vacation_calendar
                known = [day for item in vacation_calendar.VACATIONS if item.name == vacation
                         for day in (item.start, item.end)]
                known += [item.day for item in vacation_calendar.SHORT_DAYS if item.name == vacation]
                if vacation in ('summer', 'last-day'):
                    known = [vacation_calendar.YEAR_LAST_DAY]
                if not years.issubset({day.year for day in known}):
                    return Request('clarify', error='אין בלוח בית הספר מועדים מאושרים לחופשה הזו בשנה שביקשתם. אפשר לבקש לוח חופשות של שנת הלימודים הנוכחית.')
            return Request('vacations', vacation=vacation)
        try:
            target, explicit = _target_day(text, today, today)
        except ValueError as exc:
            return Request('clarify', error=str(exc))
        if (explicit and re.search(r'\d{1,2}[/.]\d{1,2}', text) and
                not re.search(r'\d{4}|\d{1,2}[/.]\d{1,2}[/.]\d{2}', text)):
            # A day/month in this school year may fall in the following civil year.
            import vacation_calendar
            for year in range(vacation_calendar.YEAR_FIRST_DAY.year, vacation_calendar.YEAR_LAST_DAY.year + 1):
                try:
                    candidate = target.replace(year=year)
                except ValueError:
                    continue
                if vacation_calendar.YEAR_FIRST_DAY <= candidate <= vacation_calendar.YEAR_LAST_DAY:
                    target = candidate
                    break
        return Request('vacations', day=target if explicit else None, vacation=vacation)
    kind = ('homework' if homework else 'calendar' if calendar else 'summary' if summary else 'praise' if praise else
            'news' if news else 'timetable' if image else 'schedule' if schedule else None)
    if kind == 'timetable':
        # An explicitly dated timetable is a day's text; bare "מערכת שעות" is the PNG.
        date_text = re.sub(r'שבוע (?:הבא|שעבר)|השבוע|next week|last week', '', text)
        try:
            target, explicit = _target_day(date_text, today, today)
        except ValueError as exc:
            return Request('clarify', error=str(exc))
        if not explicit:
            return Request('timetable', week=1 if 'שבוע הבא' in text or 'next week' in text else -1 if 'שבוע שעבר' in text or 'last week' in text else 0)
        if abs((target - today).days) > 366:
            return Request('clarify', error='אפשר לבקש מידע בטווח של שנה מהיום. איזה תאריך תרצו?')
        return Request('schedule', day=target)
    try:
        target, explicit = _target_day(text, today, today + timedelta(days=1) if kind == 'schedule' else today)
    except ValueError as exc:
        return Request('clarify', error=str(exc)) if kind or previous else Request('unknown')
    if kind is None and explicit and previous in ('homework', 'summary', 'schedule', 'praise', 'calendar', 'vacations', 'news'):
        kind = previous
    if kind is None:
        return Request('unknown')
    if abs((target - today).days) > 366:
        return Request('clarify', error='אפשר לבקש מידע בטווח של שנה מהיום. איזה תאריך תרצו?')
    if kind == 'calendar' and explicit and re.search(r'(?<!\d)\d{1,2}[/.]\d{1,2}(?![/.\d])', text):
        from school_reminders import load_calendar
        matching = sorted(date.fromisoformat(event['date']) for event in load_calendar()['events']
                          if date.fromisoformat(event['date']).month == target.month
                          and date.fromisoformat(event['date']).day == target.day
                          and event['date'] >= today.isoformat())
        if matching:
            target = matching[0]
    topic = _homework_topic(text) if kind == 'homework' else ''
    return Request(kind, day=None if topic and not explicit else
                   target if kind not in ('praise', 'calendar') or explicit else None,
                   topic=topic)


async def send_connection_status(bot, chat_id):
    import httpx
    from login_backoff import LoginRetryPending
    from resilience import SessionExpired
    from webtop import WebtopLoginError
    from webtop_service import webtop
    whatsapp = '✅ החיבור ל־WhatsApp עובד.\n'
    try:
        data = await webtop.get_raw_dashboard()
        if not (isinstance(data, dict) and data.get('status') and
                isinstance(data.get('data'), dict) and data['data'].get('childrens')):
            raise RuntimeError('Invalid dashboard')
        checked = datetime.now(ZoneInfo('Asia/Jerusalem')).strftime('%H:%M')
        school = f'✅ החיבור ל־WEBTOP עובד. בדקתי עכשיו בשעה {checked}.'
    except (LoginRetryPending, SessionExpired, WebtopLoginError):
        school = '⚠️ החיבור ל־WEBTOP דורש חידוש. התחברו לאתר במחשב ותנו למסייע Chrome לסנכרן את החיבור.'
    except httpx.HTTPStatusError as exc:
        school = ('⚠️ החיבור ל־WEBTOP דורש חידוש. התחברו לאתר במחשב ותנו למסייע Chrome לסנכרן את החיבור.'
                  if exc.response.status_code in (401, 403) else
                  '⚠️ לא הצלחתי לבדוק את החיבור ל־WEBTOP כרגע. נסו שוב בעוד רגע.')
    except Exception:
        school = '⚠️ לא הצלחתי לבדוק את החיבור ל־WEBTOP כרגע. נסו שוב בעוד רגע.'
    await bot.send_message(chat_id, whatsapp + school)


async def send_news(bot, chat_id, target):
    import asyncio
    from html import escape
    from webtop_service import webtop
    from formatters import homework_files, homework_subject
    from notifier import _fmt_discipline, _fmt_message
    from handlers.homework_attachments import send_homework_attachments

    discipline, homework, messages = await asyncio.gather(
        webtop.get_discipline_events(),
        webtop.get_homework(week_index=week_offset(target, israel_today())),
        webtop.get_messages(), return_exceptions=True,
    )
    day = target.isoformat()
    lines = [f'📰 <b>עדכונים ליום {target.strftime("%d/%m/%Y")}</b>',
             'נבדק עכשיו. מוצגים עדכונים לתאריך שביקשתם, כולל עדכונים שכבר נשלחו.']
    sections = []
    events = []
    if isinstance(discipline, dict) and discipline.get('status') and isinstance(discipline.get('data'), dict):
        events = [_fmt_discipline(event) for event in discipline['data'].get('diciplineEvents') or []
                  if (event.get('eventDate') or '')[:10] == day]
        sections.append(('מילים טובות ואירועים', events, True))
    else:
        sections.append(('מילים טובות ואירועים', [], False))

    entries = []
    day_homework = None
    day_has_files = False
    if isinstance(homework, dict) and homework.get('status') and isinstance(homework.get('data'), list):
        matching_days = [row for row in homework['data'] if (row.get('date') or '')[:10] == day]
        if matching_days:
            day_homework = {**homework, 'data': matching_days}
        for row in matching_days:
            if (row.get('date') or '')[:10] != day:
                continue
            for slot in row.get('hoursData') or []:
                for lesson in slot.get('scheduale') or []:
                    topic = (lesson.get('descClass') or '').strip()
                    assignment = (lesson.get('homeWork') or '').strip()
                    files = homework_files(lesson)
                    if not (topic or assignment or files):
                        continue
                    subject = homework_subject(lesson, target.isoweekday() % 7 + 1)
                    block = [f'<b>{subject}</b>']
                    if topic:
                        block.append('📖 נושא שיעור: ' + escape(topic))
                    if assignment:
                        block.append('✏️ שיעורי בית: ' + escape(assignment))
                    if files:
                        day_has_files = True
                        block.append(f'📎 {len(files)} קבצים מצורפים')
                    entries.append('\n'.join(block))
        sections.append(('שיעורי בית ונושאי שיעור', entries, day_homework is not None))
    else:
        sections.append(('שיעורי בית ונושאי שיעור', [], False))

    if isinstance(messages, dict) and messages.get('status', True) and isinstance(messages.get('data'), list):
        messages = messages['data']
    if isinstance(messages, list):
        entries = [_fmt_message(message) for message in messages
                   if isinstance(message, dict) and (message.get('sendingDate') or message.get('msgTime') or message.get('date') or '')[:10] == day]
        sections.append(('הודעות מבית הספר', entries, True))
    else:
        sections.append(('הודעות מבית הספר', [], False))

    for label, entries, available in sections:
        lines.append(f'\n<b>{label}</b>')
        lines.extend(entries[:10] if available and entries else
                     ['אין עדכונים לתאריך זה.'] if available else
                     ['⚠️ לא הצלחתי לטעון את המידע כרגע. אפשר לבדוק: החיבור עובד?'])
        if len(entries) > 10:
            lines.append('מוצגים עשרת העדכונים הראשונים.')
    text = '\n\n'.join(lines)
    if day_homework and day_has_files:
        await send_homework_attachments(bot, chat_id, day_homework,
                                        week_offset(target, israel_today()),
                                        target.isoweekday() % 7 + 1,
                                        date_str=day, text=text)
    else:
        await bot.send_message(chat_id, text, parse_mode='HTML')


async def send_day_schedule(bot, chat_id, target):
    today = israel_today()
    if target == today + timedelta(days=1):
        from notifier import _build_evening_messages
        from formatters import split_telegram_html

        for message in await _build_evening_messages(today):
            for chunk in split_telegram_html(message):
                await bot.send_message(chat_id, chunk, parse_mode='HTML')
        return

    from handlers import start
    import vacation_calendar
    index = target.isoweekday() % 7 + 1
    label = target.strftime('%d/%m/%Y')
    if index == 7:
        text = f'✡️ {label} — שבת, אין לימודים.'
    else:
        text = start._vacation_text(target, label)
        if not text:
            short = vacation_calendar.short_day_on(target)
            text = start._format_day(index, await start._lessons_for_day(index),
                                     f'🗓️ <b>יום {start.ISRAELI_DAYS[index]} {label}</b>',
                                     'סיום הלימודים', short.ends_at if short else '',
                                     f'ליום {start.ISRAELI_DAYS[index]}', True)
            text = start._with_short_day_note(target, text)
    from school_reminders import load_calendar, format_event
    from html import escape
    events = [event for event in load_calendar()['events'] if event['date'] == target.isoformat()]
    if events:
        text += '\n\n📚 <b>מבחנים ומשימות הצלחה:</b>\n' + '\n'.join(escape(format_event(event)) for event in events)
    await bot.send_message(chat_id, text or 'לא נמצאה מערכת ליום זה.', parse_mode='HTML')


async def send_homework(bot, chat_id, target, topic=''):
    if topic:
        await send_homework_search(bot, chat_id, topic, target)
        return
    from webtop_service import webtop
    from formatters import format_homework_day
    from handlers.homework_attachments import send_homework_attachments
    index = target.isoweekday() % 7 + 1
    week = week_offset(target, israel_today())
    data = await webtop.get_homework(week_index=week)
    # Never display another date merely because its weekday matches a stale API result.
    filtered = data
    if isinstance(data, dict) and data.get('status'):
        filtered = {**data, 'data': [day for day in data.get('data') or []
                                   if (day.get('date') or '')[:10] == target.isoformat()]}
    text = f'📅 {target:%d/%m/%Y}\n' + format_homework_day(filtered, index)
    await send_homework_attachments(bot, chat_id, filtered, week, index,
                                    date_str=target.isoformat(), text=text)


def _matches_homework_topic(lesson, day_index, topic):
    from html import unescape
    from formatters import homework_subject, homework_subject_name
    def tokens(value):
        value = re.sub(r'[\u0591-\u05c7]', '', value.lower())
        value = re.sub(r'מתמטיקה|חשבון', 'מתמטיקה', value)
        words = set(re.findall(r'[א-תa-z0-9]+', value))
        return {'רבבה' if re.fullmatch(r'ו?[בכלמ]?ה?רבבה', word) else
                'גאומטריה' if word == 'גיאומטריה' else word for word in words}
    # Teacher notes take precedence over today's saved timetable: older math
    # lessons can cover a different unit on the same weekday.
    subject = homework_subject_name(lesson, day_index) if lesson.get('descClass') else unescape(homework_subject(lesson, day_index))
    content = tokens(' '.join((subject,
                               lesson.get('descClass') or '', lesson.get('homeWork') or '')))
    content |= {word[1:] for word in content if word.startswith('ו') and len(word) > 2}
    # Hebrew conjunctions commonly attach to the second topic word (וחילוק).
    return all(word in content or (word.startswith('ו') and word[1:] in content)
               for word in tokens(topic))


async def send_homework_search(bot, chat_id, topic, target=None):
    """Search real lesson records; keep lesson notes distinct from assignments."""
    from html import escape
    from webtop_service import webtop
    from formatters import homework_files, homework_subject, split_telegram_html
    from handlers.homework_attachments import send_homework_attachments
    from vacation_calendar import YEAR_FIRST_DAY
    today = israel_today()
    start = target or max(YEAR_FIRST_DAY, today - timedelta(days=6))
    end = target or today
    matches, seen = [], set()
    incomplete = False
    for week in range(week_offset(end, today), week_offset(start, today) - 1, -1):
        try:
            data = await webtop.get_homework(week_index=week)
            if not isinstance(data, dict) or not data.get('status') or not isinstance(data.get('data'), list):
                raise RuntimeError('Homework unavailable')
        except Exception:
            incomplete = True
            continue
        for row in data['data']:
            try:
                day = date.fromisoformat((row.get('date') or '')[:10])
            except ValueError:
                continue
            if not start <= day <= end:
                continue
            index = day.isoweekday() % 7 + 1
            lessons = []
            for slot in row.get('hoursData') or []:
                for lesson in slot.get('scheduale') or []:
                    if not _matches_homework_topic(lesson, index, topic):
                        continue
                    if not (lesson.get('homeWork') or lesson.get('descClass') or homework_files(lesson)):
                        continue
                    key = (day, repr(lesson))
                    if key not in seen:
                        seen.add(key)
                        lessons.append(lesson)
            if lessons:
                matches.append((day, week, index, lessons))
    matches.sort(key=lambda match: match[0], reverse=True)
    lines = [f'🔎 <b>חיפוש שיעורי בית: {escape(topic)}</b>',
             f'טווח החיפוש: {start:%d/%m/%Y}–{end:%d/%m/%Y}']
    assignments = any(lesson.get('homeWork') or homework_files(lesson)
                      for _, _, _, lessons in matches for lesson in lessons)
    if not matches:
        lines.append('לא נמצאו רישומים תואמים בטווח שנבדק.' if not incomplete else
                     'לא הצלחתי להשלים את החיפוש. אי אפשר לקבוע אם ניתנו שיעורי בית.')
    elif assignments:
        lines.append('נמצאו שיעורי בית או קבצים בנושא:')
    else:
        lines.append('נמצאו נושאי שיעור בלבד; לא נרשמו בהם שיעורי בית או קבצים.')
    for day, _, index, lessons in matches:
        for lesson in lessons:
            lines.append(f'\n📅 <b>{day:%d/%m/%Y} — {homework_subject(lesson, index)}</b>')
            if lesson.get('descClass'):
                lines.append('📖 נושא שיעור: ' + escape(lesson['descClass']))
            if lesson.get('homeWork'):
                lines.append('✏️ שיעורי בית: ' + escape(lesson['homeWork']))
            elif not homework_files(lesson):
                lines.append('לא נרשמו שיעורי בית בשיעור זה.')
            if homework_files(lesson):
                lines.append(f'📎 {len(homework_files(lesson))} קבצים מצורפים')
    if incomplete and matches:
        lines.append('⚠️ חלק מהמידע לא נטען; התוצאות חלקיות.')
    for part in split_telegram_html('\n'.join(lines)):
        await bot.send_message(chat_id, part, parse_mode='HTML')
    for day, week, index, lessons in matches:
        if not any(homework_files(lesson) for lesson in lessons):
            continue
        filtered = {'status': True, 'data': [{'date': day.isoformat(), 'dayIndex': index,
                     'hoursData': [{'scheduale': lessons}]}]}
        await send_homework_attachments(bot, chat_id, filtered, week, index,
                                       date_str=day.isoformat(),
                                       text=f'📎 {escape(topic)} — {day:%d/%m/%Y}')


async def send_praise(bot, chat_id, target=None):
    from html import escape
    from webtop_service import webtop
    from notifier import _before_year_start
    data = await webtop.get_discipline_events()
    if not isinstance(data, dict) or not data.get('status'):
        raise RuntimeError('School events unavailable')
    events = []
    for event in (data.get('data') or {}).get('diciplineEvents') or []:
        raw = (event.get('eventDate') or '')[:10]
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            continue
        if _before_year_start(raw) or (target and day != target):
            continue
        if re.search(r'מילה טובה|מילים טובות|לשבח|חיובי|כל הכבוד', event.get('eventType') or ''):
            events.append((day, event))
    events.sort(key=lambda item: item[0], reverse=True)
    title = '🌟 <b>מילים טובות' + (f' ליום {target:%d/%m/%Y}' if target else ' השנה') + '</b>'
    lines = [title]
    for day, event in events[:30]:
        details = ' — '.join(escape(str(event.get(key) or '')) for key in ('subjectName', 'teacherName') if event.get(key))
        lines.append(f'\n🌟 {day:%d/%m/%Y} — {escape(event.get("eventType") or "")}\n{details}')
        if event.get('remark'):
            lines.append(escape(str(event['remark'])[:500]))
    if not events:
        lines.append('לא נמצאו מילים טובות בתאריך זה.' if target else 'לא נמצאו מילים טובות השנה.')
    elif len(events) > 30:
        lines.append('\nמוצגות 30 המילים הטובות האחרונות. אפשר לבקש תאריך מסוים.')
    await bot.send_message(chat_id, '\n'.join(lines), parse_mode='HTML')
