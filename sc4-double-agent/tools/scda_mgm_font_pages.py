import struct
from dataclasses import dataclass, replace

from build_scda_font_capacity import encode_size
from scda_full_loc import directory_entries


MAGIC = b'\xC1\x83\x2A\x9E'
SYSTEM_TEXTURES = b'DataPSX2\\Textures\\system_mgm.utx'
PAGE_NAMES = tuple(f'Text_Regular_18_{page}'.encode('ascii') for page in range(4))


def compact(data, start):
    first = data[start]
    value, more, shift = first & 63, first & 64, 6
    start += 1
    while more and shift <= 27:
        part = data[start]
        value |= (part & 127) << shift
        more = part & 128
        start += 1
        shift += 7
    if more:
        raise ValueError('Invalid Magma texture package compact index')
    return (-value if first & 128 else value), start


@dataclass(frozen=True)
class Export:
    prefix: bytes
    name: int
    flags: bytes
    size: int
    start: int

    def encode(self):
        return self.prefix + encode_size(self.name) + self.flags + encode_size(self.size) + (
            encode_size(self.start) if self.size else b'')


def texture_tables(data):
    named = data.index(PAGE_NAMES[0] + b'\0')
    base = data.rindex(MAGIC, 0, named)
    ncount, nofs, ecount, eofs, icount, iofs = struct.unpack_from('<6I', data, base + 16)
    cursor = base + nofs
    if not (1 <= ncount <= 1024 and 1 <= ecount <= 2048 and 0 <= icount <= 256 and cursor < named):
        raise ValueError('Invalid system_mgm summary')
    names, name_data, exports = [], [], []
    for _ in range(ncount):
        length, start = compact(data, cursor)
        end = start + length
        if not 0 < length <= 255 or data[end] != 0:
            raise ValueError('Invalid Magma texture name')
        names.append(bytes(data[start:end]))
        name_data.append(bytes(data[cursor:end + 5]))
        cursor = end + 5
    import_at = cursor
    for _ in range(icount):
        _, cursor = compact(data, cursor)
        _, cursor = compact(data, cursor)
        _, cursor = compact(data, cursor + 4)
    export_at = cursor
    if eofs != iofs + export_at - import_at:
        raise ValueError('Magma texture import extent is inconsistent')
    for _ in range(ecount):
        start = cursor
        _, cursor = compact(data, cursor)
        _, cursor = compact(data, cursor)
        cursor += 4
        prefix = bytes(data[start:cursor])
        name, cursor = compact(data, cursor)
        flags = bytes(data[cursor:cursor + 4])
        size, cursor = compact(data, cursor + 4)
        offset, cursor = compact(data, cursor) if size else (0, cursor)
        if not 0 <= name < ncount or size < 0 or (size and not nofs <= offset <= iofs - size):
            raise ValueError('Invalid Magma texture export')
        exports.append(Export(prefix, name, flags, size, offset))
    return (base, nofs, import_at, export_at, cursor, ncount, ecount, iofs, eofs,
            names, name_data, exports)


def register_fourth_page(data, serialized_size):
    (base, nofs, import_at, export_at, end, ncount, ecount, iofs, eofs,
     names, name_data, exports) = texture_tables(data)
    if any(name not in names for name in PAGE_NAMES[:3]) or PAGE_NAMES[3] in names:
        raise ValueError('Unexpected regular font page registrations')
    matches = [entry for entry in exports if names[entry.name] == PAGE_NAMES[2]]
    if len(matches) != 1 or matches[0].size <= 0:
        raise ValueError('Expected one registered third-page texture')
    third = matches[0]
    serial_at = third.start + third.size
    added_name = name_data[third.name].replace(PAGE_NAMES[2], PAGE_NAMES[3])
    grown_names = len(added_name)
    changed_exports = [replace(entry, start=entry.start + grown_names + (
        serialized_size if entry.start >= serial_at else 0)) if entry.size else entry for entry in exports]
    changed_exports.append(replace(third, name=ncount, size=serialized_size, start=serial_at + grown_names))
    encoded = b''.join(entry.encode() for entry in changed_exports)
    logical_shift = grown_names + serialized_size

    summary = bytearray(data[base:base + nofs])
    generation = nofs - 12
    if struct.unpack_from('<3I', summary, generation) != (1, ecount, ncount):
        raise ValueError('Unexpected Magma texture package generation')
    struct.pack_into('<I', summary, 16, ncount + 1)
    struct.pack_into('<2I', summary, 24, ecount + 1, eofs + logical_shift)
    struct.pack_into('<I', summary, 36, iofs + logical_shift)
    struct.pack_into('<2I', summary, generation + 4, ecount + 1, ncount + 1)
    old_tables = bytes(data[base:end])
    new_tables = summary + b''.join(name_data) + added_name + data[import_at:export_at] + encoded
    directory = directory_entries(data)[SYSTEM_TEXTURES]
    virtual, size = struct.unpack_from('<II', data, directory)
    if size != eofs + end - export_at:
        raise ValueError('Magma texture package size disagrees with its export table')
    arena, = struct.unpack_from('<I', data, 8)
    virtual_next = (arena + 15) & ~15
    new_size = eofs + logical_shift + len(encoded)
    struct.pack_into('<II', data, directory, virtual_next, new_size)
    struct.pack_into('<I', data, 8, virtual_next + new_size)
    data[base:end] = new_tables
    actual = texture_tables(data)
    if (actual[9] != names + [PAGE_NAMES[3]] or actual[11] != changed_exports or
            actual[4] != base + len(new_tables) or actual[7:9] != (iofs + logical_shift, eofs + logical_shift)):
        raise ValueError('Fourth-page Magma export did not read back')
    spans = (base, bytes(new_tables), old_tables, directory, struct.pack('<II', virtual, size))
    return spans
