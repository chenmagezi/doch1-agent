"""טסטים לכללים (CLAUDE.md 6.1, 6.3). התוצאות הצפויות הועתקו ביד מטבלאות המפרט."""
import pytest

from tools import rules

# ---- 6.1: מעברים מותרים (שורה אחת לכל תא בטבלה שמותר) ----
ALLOWED = [
    ("present", "present"), ("returned", "present"), ("shamap_closed", "present"), ("will_report", "present"),
    ("present", "leaving_home"), ("returned", "leaving_home"),
    ("leaving_home", "home"), ("home", "home"),
    ("leaving_home", "returned"), ("home", "returned"), ("abroad", "returned"), ("gimelim", "returned"),
    ("leaving_home", "abroad"), ("home", "abroad"), ("close_shamap", "abroad"), ("abroad", "abroad"),
    ("leaving_home", "org_days"), ("home", "org_days"), ("org_days", "org_days"),
    ("present", "close_shamap"), ("returned", "close_shamap"), ("leaving_home", "close_shamap"),
    ("home", "close_shamap"), ("org_days", "close_shamap"),
    ("close_shamap", "shamap_closed"), ("shamap_closed", "shamap_closed"),
    ("abroad", "gimelim"), ("present", "gimelim"), ("home", "attached"),
    ("will_report", "will_report"),
    (None, "present"), (None, "will_report"),
]

FORBIDDEN = [
    ("present", "returned"),        # "חזר מהבית" אצל מי שאתמול היה נוכח
    ("present", "home"),
    ("home", "present"),
    ("present", "abroad"),          # טיסה ישר מהבסיס
    ("present", "org_days"),
    ("present", "shamap_closed"),   # בלי "לסגור שמ"פ" קודם
    ("shamap_closed", "returned"),
    ("present", "will_report"),
    ("abroad", "present"),
    (None, "home"),                 # יום ראשון לגיוס
    (None, "gimelim"),
]


@pytest.mark.parametrize("prev,status", ALLOWED)
def test_allowed_transitions(prev, status):
    assert rules.is_allowed(prev, status)


@pytest.mark.parametrize("prev,status", FORBIDDEN)
def test_forbidden_transitions(prev, status):
    assert not rules.is_allowed(prev, status)


# ---- 6.3: גזירת סטטוס מאירוע ומאתמול ----
DERIVE_CASES = [
    ("here", "present", "present", True),
    ("here", "returned", "present", True),
    ("here", "will_report", "present", True),
    ("here", None, "present", True),
    ("here", "shamap_closed", "present", True),
    ("here", "home", "returned", True),
    ("here", "leaving_home", "returned", True),
    ("here", "abroad", "returned", True),
    ("here", "gimelim", "returned", True),
    ("leaving", "present", "leaving_home", True),
    ("leaving", "returned", "leaving_home", True),
    ("at_home", "present", "leaving_home", True),   # "בבית" כשאתמול נוכח = יוצא היום
    ("at_home", "leaving_home", "home", True),
    ("at_home", "home", "home", True),
    ("back", "home", "returned", True),
    ("back", "abroad", "returned", True),
    ("back", "gimelim", "returned", True),
    ("abroad", "home", "abroad", True),
    ("not_arrived", None, "will_report", True),
    ("shamap_closed", "close_shamap", "shamap_closed", True),
    # צירופים שלא בטבלה: הסטטוס כפי שדווח, ומסומן לא תקין
    ("back", "present", "returned", False),
    ("leaving", "home", "leaving_home", False),
    ("at_home", "abroad", "home", False),
]


@pytest.mark.parametrize("event,prev,expected,known", DERIVE_CASES)
def test_derive_status(event, prev, expected, known):
    assert rules.derive_status(event, prev) == (expected, known)


@pytest.mark.parametrize("streak,expected", [(0, 0), (6, 0), (7, 1), (13, 1), (14, 2), (20, 2), (21, 3), (60, 3)])
def test_org_days_entitled(streak, expected):
    assert rules.org_days_entitled(streak) == expected


@pytest.mark.parametrize("status,expected", [
    ("present", True), ("leaving_home", True), ("returned", True),
    ("home", False), ("gimelim", False), ("attached", False), ("will_report", False), (None, False),
])
def test_counts_as_present(status, expected):
    assert rules.counts_as_present(status) is expected


def test_every_event_derives_a_known_status():
    for event in rules.EVENTS:
        for prev in [*rules.STATUSES, None]:
            status, _ = rules.derive_status(event, prev)
            assert status in rules.STATUSES
