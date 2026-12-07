"""rekordbox's 64-colour cue palette, read from djmdCue.ColorTableIndex (#231).

ColorTableIndex n (1..64) is entry n-1. 0 or NULL means the cue has no colour
of its own: rekordbox then draws its default (green for hot cues, orange for
loops) or the colour its hot cue colour preference assigns, so it is not
decoded here. djmdCue.Color is a different field and is never read as RGB
(#174).

The table follows HOTCUE_PALETTE in fantuz/recordbox (app/src/model.rs).
CONFIRMED holds the indices whose RGB rekordbox itself showed: the values it
wrote to an XML export for the same cues (XML_CONFIRMED), and the solid swatch
pixels of its 16-colour cue picker (PICKER). For every index in both sets the
swatch equals the XML value exactly. Only CONFIRMED entries are written to an
exported XML; the other entries are used for display only.
"""

PALETTE = (
    0x305AFF,
    0x5073FF,
    0x508CFF,
    0x50A0FF,
    0x50B4FF,
    0x50B0F2,
    0x50AEE8,
    0x45ACDB,
    0x00E0FF,
    0x19DAF0,
    0x32D2E6,
    0x21B4B9,
    0x20AAA0,
    0x1FA392,
    0x19A08C,
    0x14A584,
    0x14AA7D,
    0x10B176,
    0x30D26E,
    0x37DE5A,
    0x3CEB50,
    0x28E214,
    0x7DC13D,
    0x8CC832,
    0x9BD723,
    0xA5E116,
    0xA5DC0A,
    0xAAD208,
    0xB4C805,
    0xB4BE04,
    0xBAB404,
    0xC3AF04,
    0xE1AA00,
    0xFFA000,
    0xFF9600,
    0xFF8C00,
    0xFF7500,
    0xE0641B,
    0xE0461E,
    0xE0301E,
    0xE02823,
    0xE62828,
    0xFF376F,
    0xFF2D6F,
    0xFF127B,
    0xF51E8C,
    0xEB2DA0,
    0xE637B4,
    0xDE44CF,
    0xDE448D,
    0xE630B4,
    0xE619DC,
    0xE600FF,
    0xDC00FF,
    0xCC00FF,
    0xB432FF,
    0xB93CFF,
    0xC542FF,
    0xAA5AFF,
    0xAA72FF,
    0x8272FF,
    0x6473FF,
    0x000000,
    0xFFFFFF,
)

# The 16 colours of rekordbox's cue colour picker, row by row.
PICKER = (49, 56, 60, 62, 1, 5, 9, 14, 18, 22, 26, 30, 32, 38, 42, 45)

# Indices whose RGB matched rekordbox's own XML export.
XML_CONFIRMED = frozenset((1, 5, 9, 14, 22, 36, 42, 49, 56, 60, 62))
# Indices whose RGB rekordbox confirmed: its XML export or its picker swatches.
CONFIRMED = XML_CONFIRMED | frozenset(PICKER)


def palette_index(value):
    """The ColorTableIndex as an int in 1..64, or None."""
    return value if type(value) is int and 1 <= value <= len(PALETTE) else None


def palette_rgb(value):
    """(red, green, blue) for a ColorTableIndex, or None."""
    index = palette_index(value)
    if index is None:
        return None
    rgb = PALETTE[index - 1]
    return (rgb >> 16, (rgb >> 8) & 255, rgb & 255)


def palette_colour(value):
    """#rrggbb for a ColorTableIndex, or None."""
    index = palette_index(value)
    return '#%06x' % PALETTE[index - 1] if index is not None else None


def confirmed_rgb(value):
    """XML Red, Green and Blue strings, only for an index confirmed against rekordbox."""
    rgb = palette_rgb(value)
    return dict(zip(('Red', 'Green', 'Blue'), map(str, rgb))) if rgb and value in CONFIRMED else None
