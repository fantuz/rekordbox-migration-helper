"""Read the oldest macOS version each Mach-O binary in a bundle accepts, without Apple's tools.

The macOS build declares a minimum macOS version per architecture. A binary linked for a later
release (its ``minos``) would make the app quit at start-up on the older versions it claims to
support, so the build fails when any binary in the bundle asks for more than the declared minimum.
"""

import os
from pathlib import Path
import struct

# The oldest macOS each build supports. These are the targets of the Python runtime and of the
# NumPy wheels the build installs on purpose (macosx_11_0_arm64 and macosx_10_13_x86_64).
MINIMUM_MACOS = {"arm64": (11, 0), "x86_64": (10, 13)}
NUMPY_PLATFORMS = {"arm64": "macosx_11_0_arm64", "x86_64": "macosx_10_13_x86_64"}

CPU_TYPES = {"x86_64": 0x01000007, "arm64": 0x0100000C}
THIN_MAGIC = {
    b"\xce\xfa\xed\xfe": ("<", 28),  # MH_MAGIC, little-endian
    b"\xcf\xfa\xed\xfe": ("<", 32),  # MH_MAGIC_64, little-endian
    b"\xfe\xed\xfa\xce": (">", 28),  # MH_MAGIC, big-endian
    b"\xfe\xed\xfa\xcf": (">", 32),  # MH_MAGIC_64, big-endian
}
FAT_MAGIC = {b"\xca\xfe\xba\xbe": 20, b"\xca\xfe\xba\xbf": 32}  # fat_arch and fat_arch_64 entry sizes
# Java class files share the fat magic; their next word (the class version) is above this.
MAXIMUM_FAT_ARCHES = 16
LC_VERSION_MIN_MACOSX = 0x24
LC_BUILD_VERSION = 0x32
PLATFORM_MACOS = 1


def version_text(version):
    return ".".join(str(part) for part in version) if version else "not stated"


def _decode(value):
    """Mach-O versions are packed as xxxx.yy.zz; a zero patch level is left out."""
    version = (value >> 16, (value >> 8) & 0xFF, value & 0xFF)
    return version[:2] if version[2] == 0 else version


def _slice_minimum(data, offset):
    """The minimum macOS version of one thin Mach-O at ``offset``, or None when it states none."""
    order, header_size = THIN_MAGIC[bytes(data[offset : offset + 4])]
    if offset + header_size > len(data):
        raise ValueError("Truncated Mach-O header")
    count, size = struct.unpack_from(order + "II", data, offset + 16)
    position, end = offset + header_size, offset + header_size + size
    if end > len(data):
        raise ValueError("Truncated Mach-O load commands")
    minimum = None
    for _ in range(count):
        if position + 8 > end:
            raise ValueError("Truncated Mach-O load command")
        command, command_size = struct.unpack_from(order + "II", data, position)
        if command_size < 8 or position + command_size > end:
            raise ValueError("Malformed Mach-O load command")
        if command == LC_BUILD_VERSION and command_size >= 24:
            platform, value = struct.unpack_from(order + "II", data, position + 8)
            if platform != PLATFORM_MACOS:
                raise ValueError(f"Mach-O built for platform {platform}, not macOS")
            minimum = _decode(value)
        elif command == LC_VERSION_MIN_MACOSX and command_size >= 16:
            minimum = _decode(struct.unpack_from(order + "I", data, position + 8)[0])
        position += command_size
    return minimum


def _slices(data):
    """(cputype, offset) of each architecture in a thin or fat Mach-O; empty for any other file."""
    magic = bytes(data[:4])
    if magic in THIN_MAGIC:
        order, _ = THIN_MAGIC[magic]
        if len(data) < 8:
            raise ValueError("Truncated Mach-O header")
        return [(struct.unpack_from(order + "I", data, 4)[0], 0)]
    entry = FAT_MAGIC.get(magic)
    if entry is None or len(data) < 8:
        return []
    count = struct.unpack_from(">I", data, 4)[0]
    if not 0 < count <= MAXIMUM_FAT_ARCHES or 8 + count * entry > len(data):
        return []
    slices = []
    for index in range(count):
        start = 8 + index * entry
        cputype = struct.unpack_from(">I", data, start)[0]
        offset = struct.unpack_from(">I" if entry == 20 else ">Q", data, start + 8)[0]
        if bytes(data[offset : offset + 4]) not in THIN_MAGIC:
            return []  # Not a universal binary after all, such as a Java class file.
        slices.append((cputype, offset))
    return slices


def minimum_versions(data):
    """{cputype: minimum macOS version or None} for each architecture in ``data``; {} if not Mach-O."""
    return {cputype: _slice_minimum(data, offset) for cputype, offset in _slices(data)}


def scan_bundle(root, architecture):
    """[(path, minimum)] for every Mach-O under ``root`` that contains ``architecture``."""
    cputype = CPU_TYPES[architecture]
    found = []
    for folder, _, names in os.walk(root):
        for name in sorted(names):
            path = Path(folder, name)
            if path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as stream:
                magic = stream.read(4)
                if magic not in THIN_MAGIC and magic not in FAT_MAGIC:
                    continue
                data = magic + stream.read()
            try:
                versions = minimum_versions(data)
            except (ValueError, struct.error) as error:
                raise ValueError(f"{path.relative_to(root).as_posix()}: {error}") from None
            if cputype in versions:
                found.append((path, versions[cputype]))
    return found


def check_bundle(root, architecture):
    """Fail when a binary needs a newer macOS than the declared minimum; return the highest found."""
    root = Path(root)
    floor = MINIMUM_MACOS[architecture]
    binaries = scan_bundle(root, architecture)
    if not binaries:
        raise RuntimeError(f"No {architecture} Mach-O binaries found under {root}")
    newer = sorted(
        ((path, version) for path, version in binaries if version and version > floor),
        key=lambda item: (item[1], str(item[0])),
        reverse=True,
    )
    if newer:
        listed = "\n".join(
            f"  {version_text(version)}  {path.relative_to(root).as_posix()}" for path, version in newer[:20]
        )
        raise RuntimeError(
            f"{len(newer)} {architecture} binaries need a newer macOS than the declared minimum "
            f"{version_text(floor)}:\n{listed}"
        )
    return max((version for _, version in binaries if version), default=None), len(binaries)
