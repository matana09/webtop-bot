"""Optional supplies configuration. Add your own values locally; none are shipped."""

BY_SUBJECT: dict[str, tuple[str, ...]] = {}
BY_WEEKDAY: dict[int, tuple[str, ...]] = {}


def for_subjects(subjects) -> list[tuple[str, tuple[str, ...]]]:
    """(subject, items) for the day's lessons — in lesson order, without repeats."""
    seen: set[str] = set()
    out: list[tuple[str, tuple[str, ...]]] = []
    for subject in subjects:
        items = BY_SUBJECT.get(subject)
        if items and subject not in seen:
            seen.add(subject)
            out.append((subject, items))
    return out

def for_lessons(lessons, day_idx: int | None = None) -> list[tuple[str, tuple[str, ...]]]:
    """Include unit materials and weekday extras, without repeating notebooks."""
    lessons = list(lessons)
    grouped = dict(for_subjects(subject for subject, _, _ in lessons))
    for subject, _, topic in lessons:
        if subject in grouped and topic:
            item = f"חומרי הלימוד בנושא ״{topic}״"
            items = grouped.get(subject, ())
            if item not in items:
                grouped[subject] = (*items, item)
    if lessons and day_idx in BY_WEEKDAY:
        grouped["ציוד נוסף"] = BY_WEEKDAY[day_idx]
    return list(grouped.items())

def to_remove(previous, tomorrow) -> list[tuple[str, tuple[str, ...]]]:
    """Compare subject-specific materials; equal notebook labels may differ."""
    needed = dict(tomorrow)
    result = []
    for subject, items in previous:
        removed = tuple(item for item in items if item not in needed.get(subject, ()))
        if removed:
            result.append((subject, removed))
    return result
