"""Limits shared by saved Library lab reports."""

# Findings a report keeps unless the person chooses more. Checks still count every finding beyond the
# limit and say how many were not kept.
REPORT_ROW_LIMIT = 50_000

# The limits a person can choose in Library lab. A choice applies to reports saved after it.
REPORT_ROW_LIMITS = (50_000, 100_000, 250_000, 500_000)
REPORT_ROW_LIMIT_SETTING = 'report_row_limit'

# Measured on invented libraries of 100,000 to 300,000 tracks, three runs each on 4 cores with a 1-minute
# load of 0.7 to 3.0: each kept finding took 1,482 bytes of database (source insights) to 2,177 bytes
# (STEMS evidence). The seconds below are rounded up from the slowest run: saving the report, and the
# slowest page view, which is a search sorted by title. First and last pages took under 0.05 s at every
# size. Peak memory did not change with the limit; reading the library sets it.
FINDING_BYTES = (1_482, 2_177)
REPORT_ROW_LIMIT_COSTS = {
    50_000: {'save_seconds': 1.5, 'view_seconds': 0.2},
    100_000: {'save_seconds': 3, 'view_seconds': 0.4},
    250_000: {'save_seconds': 7, 'view_seconds': 1},
    500_000: {'save_seconds': 15, 'view_seconds': 1.5},
}

# Rows on one page of a saved report.
REPORT_PAGE_SIZE = 50

# The largest page offset a report request accepts.
REPORT_MAX_OFFSET = 10_000_000


def row_limit_choices():
    """Every limit a person can choose, with its measured cost."""
    return [
        {
            'limit': limit,
            'default': limit == REPORT_ROW_LIMIT,
            'disk_bytes': [FINDING_BYTES[0] * limit, FINDING_BYTES[1] * limit],
            **REPORT_ROW_LIMIT_COSTS[limit],
        }
        for limit in REPORT_ROW_LIMITS
    ]


def offered_row_limit(value):
    """Return the value when it is one of the offered limits; anything else is refused."""
    if type(value) is not int or value not in REPORT_ROW_LIMITS:
        raise ValueError('Choose one of the offered findings limits')
    return value


def chosen_row_limit(store):
    """The limit new reports keep; a stored value that is not offered reads as the default."""
    value = store.setting(REPORT_ROW_LIMIT_SETTING)
    return value if type(value) is int and value in REPORT_ROW_LIMITS else REPORT_ROW_LIMIT
