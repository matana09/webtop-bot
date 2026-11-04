"""Hebrew vacation questions backed by the same school calendar as Telegram."""
from datetime import date, timedelta
from html import escape
import re

import vacation_calendar as calendar


ALIASES = {
    'ראש השנה': ('ראש השנה', 'rosh hashanah'),
    'יום כיפור וסוכות': ('יום כיפור', 'כיפור', 'סוכות', 'sukkot', 'yom kippur'),
    'חנוכה': ('חנוכה', 'חנוקה', 'hanukkah', 'hanukah', 'chanukah'),
    'פורים': ('פורים', 'purim'),
    'פסח': ('פסח', 'passover', 'pesach'),
    'יום העצמאות': ('יום העצמאות', 'עצמאות', 'independence day'),
    'שבועות': ('שבועות', 'shavuot'),
    'יום הזיכרון': ('יום הזיכרון', 'יום הזכרון', 'memorial day'),
}


def vacation_topic(text):
    if re.search(r'חופש\s+(?:ה)?גדול|חופשת\s+(?:ה)?קיץ|summer\s+(?:vacation|break)', text):
        return 'summer'
    if re.search(r'(?:נגמרת|מסתיימת|סיום|סוף)\s+שנת\s+הלימודים|יום\s+(?:ה)?לימודים\s+(?:ה)?אחרון', text):
        return 'last-day'
    for name, aliases in ALIASES.items():
        if any(re.search(r'(?<!\w)(?:[בכלמהו]|וב|ול|ומ)?' + re.escape(alias) + r'(?!\w)', text)
               for alias in aliases):
            return name
    if re.search(r'חופש|חופשה|חופשות|vacations?|holidays?', text):
        return 'next' if re.search(r'הבא|הקרוב|next', text) else 'list'
    return None


def _day(day):
    return f'{calendar.fmt_day(day)}/{day.year}'


def _holiday(vacation, today):
    span = _day(vacation.start) if vacation.start == vacation.end else f'{_day(vacation.start)} – {_day(vacation.end)}'
    lines = [f'{vacation.emoji} <b>חופשת {escape(vacation.name)}</b>',
             f'📅 {span}', calendar.fmt_days_off(vacation.days_off),
             f'🎒 חוזרים ללימודים: {_day(vacation.resume)}']
    if vacation.camp:
        lines.extend([calendar.fmt_camp(vacation),
                      f'🏠 ללא מסגרת: {calendar.fmt_days_off(vacation.free_days)}'])
    else:
        lines.append('🏠 הצהרון סגור')
    if today >= vacation.resume:
        lines.append('החופשה הזו כבר הסתיימה. המועדים הם לפי לוח שנת הלימודים הנוכחית.')
    return '\n'.join(lines)


def vacation_text(topic='list', target=None, today=None):
    today = today or date.today()
    if target:
        label = _day(target)
        if target < calendar.YEAR_FIRST_DAY or target > calendar.YEAR_LAST_DAY:
            return f'📅 {label}\nהתאריך מחוץ לשנת הלימודים שבלוח. אין מידע על חופשות לתאריך זה.'
        vacation = calendar.on_date(target)
        if vacation:
            return f'📅 {label} — אין לימודים בבית הספר.\n\n' + _holiday(vacation, today)
        short = calendar.short_day_on(target)
        if short:
            return (f'{short.emoji} {label} — {escape(short.name)}\n'
                    f'יש לימודים, עד השעה {short.ends_at}.' +
                    ('\n🏠 הצהרון סגור' if short.afterschool_closed else ''))
        if target.weekday() == 5:
            return f'✡️ {label} — שבת, אין לימודים.'
        return f'📅 {label}\nלא רשומה חופשה ביום זה בלוח בית הספר.'
    if topic in ('summer', 'last-day'):
        text = f'🎒 יום הלימודים האחרון: {_day(calendar.YEAR_LAST_DAY)}'
        if topic == 'summer':
            text += f'\n🌞 החופש הגדול מתחיל: {_day(calendar.YEAR_LAST_DAY + timedelta(days=1))}'
        return text
    if topic == 'next':
        vacation = calendar.on_date(today) or calendar.next_after(today)
        return _holiday(vacation, today) if vacation else 'לא רשומות חופשות נוספות בלוח של השנה הזו.'
    if topic == 'list':
        return calendar.format_list(today)
    for vacation in calendar.VACATIONS:
        if vacation.name == topic:
            return _holiday(vacation, today)
    for short in calendar.SHORT_DAYS:
        if short.name == topic:
            return vacation_text(target=short.day, today=today)
    return 'לא נמצאה החופשה בלוח בית הספר. אפשר לבקש לוח חופשות או לציין את שם החג.'
