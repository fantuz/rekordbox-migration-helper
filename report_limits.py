"""Limits shared by saved Library lab reports."""

# Findings a report keeps. Checks still count every finding beyond it and say how many were not kept.
REPORT_ROW_LIMIT = 50_000

# Rows on one page of a saved report.
REPORT_PAGE_SIZE = 50

# The largest page offset a report request accepts.
REPORT_MAX_OFFSET = 10_000_000
