"""The fill driver. It fills, it screenshots, it stops.

There is no function in this package that submits an application, and
``guard.assert_not_submit`` is the single place every click passes through so
that stays true as the package grows.
"""

from shortlist.browser.context import (
    BrowserUnavailableError,
    open_tab,
    test_session,
    user_session,
)
from shortlist.browser.detect import Confidence, Detection, detect_from_url
from shortlist.browser.fieldmap import AtsFieldMap, FieldKind, FieldSpec, load_all_field_maps
from shortlist.browser.fill import (
    AttentionItem,
    BlockReason,
    FilledField,
    FillResult,
    FormFiller,
    Outcome,
    detect_blockers,
    detect_vendor,
)
from shortlist.browser.guard import (
    ControlDescription,
    SubmissionRefusedError,
    assert_not_submit,
    may_fill,
)
from shortlist.browser.session import ApplicationInput, drive_one

__all__ = [
    "ApplicationInput",
    "AtsFieldMap",
    "AttentionItem",
    "BlockReason",
    "BrowserUnavailableError",
    "Confidence",
    "ControlDescription",
    "Detection",
    "FieldKind",
    "FieldSpec",
    "FillResult",
    "FilledField",
    "FormFiller",
    "Outcome",
    "SubmissionRefusedError",
    "assert_not_submit",
    "detect_blockers",
    "detect_from_url",
    "detect_vendor",
    "drive_one",
    "load_all_field_maps",
    "may_fill",
    "open_tab",
    "test_session",
    "user_session",
]
