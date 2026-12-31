"""Career Site Alarm: reads the job lists of employers you choose and tells you about new roles."""

import sys

# Older versions of Python can ignore robots.txt rules with a wildcard, such as "Disallow: /*.xml$".
if sys.version_info < (3, 15):
    raise SystemExit("Career Site Alarm needs Python 3.15 or later. Older versions can misread robots.txt.")

USER_AGENT = "career-site-alarm/1.0 (personal job search; low volume)"
ROBOTS_NAME = "career-site-alarm"
