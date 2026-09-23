"""Optional packing-list configuration.

The public repository intentionally contains no real class list. Add your own
subject names and supplies locally. Keep personal copies out of Git if they
identify a child, class, teacher, or school.
"""

BY_SUBJECT: dict[str, tuple[str, ...]] = {
    # "Mathematics": ("Notebook", "Workbook"),
    # "Science": ("Notebook",),
}


def for_subjects(subjects) -> list[tuple[str, tuple[str, ...]]]:
    """Return configured supplies in lesson order, without duplicate subjects."""
    seen: set[str] = set()
    result: list[tuple[str, tuple[str, ...]]] = []
    for subject in subjects:
        items = BY_SUBJECT.get(subject)
        if items and subject not in seen:
            seen.add(subject)
            result.append((subject, items))
    return result


def for_lessons(lessons) -> list[tuple[str, tuple[str, ...]]]:
    """Add an optional lesson topic to the configured subject supplies."""
    lessons = list(lessons)
    grouped = dict(for_subjects(subject for subject, _, _ in lessons))
    for subject, _, topic in lessons:
        if subject in grouped and topic:
            item = f"Topic materials: {topic}"
            if item not in grouped[subject]:
                grouped[subject] = (*grouped[subject], item)
    return list(grouped.items())


def to_remove(previous, tomorrow) -> list[tuple[str, tuple[str, ...]]]:
    """Return supplies present previously but unnecessary tomorrow."""
    needed = dict(tomorrow)
    result = []
    for subject, items in previous:
        removed = tuple(item for item in items if item not in needed.get(subject, ()))
        if removed:
            result.append((subject, removed))
    return result
