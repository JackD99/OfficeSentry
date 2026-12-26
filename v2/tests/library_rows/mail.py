"""Email entries the demo has no rows for: their own tests hold them to data as Microsoft sends it."""

from tests.mail_filters import FILTERS
from tests.test_specific_mail import CASES
from tests.test_specific_mail_checks import CASES as CHECKS
from tests.test_specific_mail_details import CASES as DETAILS
from tests.test_specific_mail_details import WHOLE as TABLES
from tests.test_specific_mail_growth import OVER_TIME
from tests.test_specific_mail_joined import JOINED
from tests.test_specific_mail_rules import CASES as RULES
from tests.test_specific_mail_rules import WHOLE

TESTED = {case[0] for case in (*CASES, *JOINED, *RULES, *WHOLE, *CHECKS, *DETAILS, *TABLES)}
TESTED = (TESTED | OVER_TIME) - FILTERS.keys()
