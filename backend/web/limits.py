"""The longest text staff can enter in each field, how many client addresses a
project keeps, how much a share link holds, how many names an upload's version
check takes and the largest amount a proposal takes: the limits the server enforces.

`make api-types` writes them to `frontend/src/api/limits.json`, which the screens'
inputs (maxLength) and the preview page read. So a limit changes here, in the
constant the server checks, and the screens follow; a test fails if the committed
file no longer matches. Some limits are for names entered from now on: the
database allows more, and a name saved before the limit stays as it is.
"""

from __future__ import annotations

from backend.comments.models import BODY_MAX as COMMENT_BODY_MAX
from backend.comments.models import NAME_MAX as COMMENT_NAME_MAX
from backend.documents.comparisons import LABEL_MAX as COMPARISON_LABEL_MAX
from backend.documents.comparisons import TITLE_MAX as COMPARISON_TITLE_MAX
from backend.identity.emails import EMAIL_LIMIT
from backend.notifications.models import RECIPIENTS_MAX
from backend.notifications.whatsapp import PHONE_MAX
from backend.projects.creation import CLIENT_NAME_LIMIT, CUSTOM_TYPE_LIMIT, SLUG_MAX
from backend.projects.creation import NAME_MAX as PROJECT_NAME_MAX
from backend.projects.models import MEETING_LOCATION_MAX, MEETING_TITLE_MAX, STAGE_TITLE_MAX
from backend.proposals import content as proposal
from backend.proposals.models import SERVICE_DESCRIPTION_MAX, SERVICE_TITLE_MAX
from backend.shares.models import LABEL_MAX as SHARE_LABEL_MAX
from backend.web.office import NAME_LIMIT as OFFICE_NAME_LIMIT
from backend.web.page_edit import DESCRIPTION_MAX, DETAIL_TEXT_MAX, NOTES_MAX
from backend.web.page_uploads import CHECK_NAMES_MAX, FILE_NAME_MAX, SECTION_NAME_MAX
from backend.web.project_settings import PAGE_PASSWORD_MAX, PAGE_PASSWORD_MIN
from backend.web.shares import FILES_MAX as SHARE_FILES_MAX
from backend.web.shares import SIZE_MAX as SHARE_BYTES_MAX
from backend.web.team import NAME_MAX as STAFF_NAME_MAX

FIELD_LIMITS: dict[str, int] = {
    "projectName": PROJECT_NAME_MAX,
    "clientName": CLIENT_NAME_LIMIT,
    "slug": SLUG_MAX,
    "customType": CUSTOM_TYPE_LIMIT,
    "description": DESCRIPTION_MAX,
    "stageTitle": STAGE_TITLE_MAX,
    "stageNotes": NOTES_MAX,
    "sectionName": SECTION_NAME_MAX,
    "fileName": FILE_NAME_MAX,  # "Renomear", without the extension
    "uploadCheckNames": CHECK_NAMES_MAX,  # file names one version check takes
    "comparisonTitle": COMPARISON_TITLE_MAX,  # A46
    "comparisonLabel": COMPARISON_LABEL_MAX,
    "commentBody": COMMENT_BODY_MAX,  # A49
    "commentName": COMMENT_NAME_MAX,
    "detailText": DETAIL_TEXT_MAX,
    "meetingTitle": MEETING_TITLE_MAX,
    "meetingLocation": MEETING_LOCATION_MAX,
    "officeName": OFFICE_NAME_LIMIT,
    "staffName": STAFF_NAME_MAX,
    "email": EMAIL_LIMIT,
    "pagePassword": PAGE_PASSWORD_MAX,
    "pagePasswordMin": PAGE_PASSWORD_MIN,  # the shortest: a page's, a share link's
    "recipients": RECIPIENTS_MAX,
    "phone": PHONE_MAX,  # a client's WhatsApp number as typed (A47)
    "shareLabel": SHARE_LABEL_MAX,
    "shareBytes": SHARE_BYTES_MAX,
    "shareFiles": SHARE_FILES_MAX,  # a comparison counts as its two images
    # Proposals (A42).
    "proposalClient": proposal.CLIENT_MAX,
    "proposalLocation": proposal.LOCATION_MAX,
    "proposalCity": proposal.CITY_MAX,
    "proposalAddress": proposal.ADDRESS_MAX,
    "proposalPhone": proposal.PHONE_MAX,
    "proposalSignatory": proposal.SIGNATORY_MAX,
    "proposalIntro": proposal.INTRO_MAX,
    "proposalNotes": proposal.NOTES_MAX,
    "proposalLine": proposal.LINE_MAX,
    "proposalServices": proposal.SERVICES_MAX,
    "proposalPayments": proposal.PAYMENTS_MAX,
    "proposalNotIncluded": proposal.NOT_INCLUDED_MAX,
    "proposalAmount": proposal.AMOUNT_MAX,  # in centavos: a fee's, an instalment's
    "serviceTitle": SERVICE_TITLE_MAX,
    "serviceDescription": SERVICE_DESCRIPTION_MAX,
}
