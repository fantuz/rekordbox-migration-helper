"""Limits shared by saved Library lab reports."""

import resource_policy

# Findings each capped list of a report keeps unless the person chooses more: Native source insights, STEMS
# eligibility and provider cache evidence. Checks still count every finding beyond the limit and say how many
# were not kept. Folder and ZIP checks also keep findings for the files and folders they inspect and for missing
# analysis folders; no limit caps those, and the inventory reads at most INVENTORY_FILE_LIMIT files.
REPORT_ROW_LIMIT = 50_000
INVENTORY_FILE_LIMIT = resource_policy.caps()['inventory_files']

# The limits a person can choose in Library lab. A choice applies to reports saved after it.
REPORT_ROW_LIMITS = (50_000, 100_000, 250_000, 500_000)
REPORT_ROW_LIMIT_SETTING = 'report_row_limit'

# The cost of one list that reaches a limit, measured on invented libraries of 100,000 to 300,000 tracks, three
# runs each on 4 cores. Each kept finding took 1,482 bytes of database (source insights) to 2,177 bytes (STEMS
# eligibility). The seconds are typical values ("about"): saving the list, and the slowest page view, a search
# sorted by title or detail. At 50,000 findings saving took 1.0-1.3 s at a 1-minute load of 0.7-2.9 and
# 1.3-1.9 s at 5-10, the slowest view 0.15-0.24 s; at 500,000, 11.3-13.6 s and 1.3-2.0 s.
FINDING_BYTES = (1_482, 2_177)
# A check holds the findings it keeps in memory until the report is saved. Resident memory per kept finding,
# from the difference between two limits on the same invented data, three runs each: STEMS eligibility 489-490
# bytes, Native source insights 568-569, provider chunk sets 1,028-1,049 and provider manifest entries
# 2,216-2,230. For Native source insights and STEMS eligibility of a 200,000-track library this did not raise the
# peak, which reading the library sets; a check of folders or ZIPs reads less, and there it does.
FINDING_MEMORY_BYTES = (490, 2_230)
REPORT_ROW_LIMIT_COSTS = {
    50_000: {'save_seconds': 1.5, 'view_seconds': 0.2},
    100_000: {'save_seconds': 2.5, 'view_seconds': 0.3},
    250_000: {'save_seconds': 6, 'view_seconds': 0.8},
    500_000: {'save_seconds': 13, 'view_seconds': 1.5},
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
            'memory_bytes': [FINDING_MEMORY_BYTES[0] * limit, FINDING_MEMORY_BYTES[1] * limit],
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
