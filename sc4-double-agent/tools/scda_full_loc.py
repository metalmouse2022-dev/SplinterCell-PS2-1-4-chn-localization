import struct

from scan_scda_english import CONTROL, LOC_MAGIC, loc_candidates, loc_directory, match_language, parse_loc, sha


NO_VALUE = 0xFFFFFFFF


def pad_string(data):
    return data + b'\0' * (-len(data) % 4)


def rebuild_loc(original, targets):
    parsed_size, rows = parse_loc(original, 0, {len(original)}, len(original))
    if not targets.keys() <= set(range(len(rows))):
        raise ValueError('An offset refers to an absent localization row')
    raw_size, = struct.unpack_from('<I', original, 8)
    raw_index = 12 + raw_size
    sections, = struct.unpack_from('<I', original, raw_index)
    pool = bytearray()
    index = bytearray(struct.pack('<I', sections))
    cursor = raw_index + 4
    ordinal = 0

    def add(data):
        offset = len(pool)
        pool.extend(pad_string(data))
        return offset

    for _ in range(sections):
        section_offset, item_count = struct.unpack_from('<II', original, cursor)
        cursor += 8
        start = 12 + section_offset
        name_end = original.index(0, start, raw_index)
        relocated = add(original[start:name_end + 1])
        index.extend(struct.pack('<II', relocated, item_count))
        for _ in range(item_count):
            section, key, text, value_offset, value_size = rows[ordinal]
            replacement = targets.get(ordinal, text)
            if value_offset is None and ordinal in targets:
                raise ValueError(f'Translation assigned to an absent value: {section}/{key}')
            if CONTROL.findall(replacement) != CONTROL.findall(text) or '\0' in replacement:
                raise ValueError(f'Translation damages the string contract: {section}/{key}')
            name = add(key.encode('ascii') + b'\0')
            value = add(replacement.encode('utf-16-le') + b'\0\0') if value_offset is not None else NO_VALUE
            index.extend(struct.pack('<II', name, value))
            cursor += 8
            ordinal += 1
    if (cursor, ordinal) != (parsed_size, len(rows)):
        raise ValueError('LOC index does not match parsed entry boundaries')
    result = LOC_MAGIC + struct.pack('<I', len(pool)) + pool + index
    resulting_rows = parse_loc(result, 0, {len(result)}, len(result))[1]
    expected = [(section, key, targets.get(ordinal, text), location is None)
                for ordinal, (section, key, text, location, _) in enumerate(rows)]
    if [(section, key, text, location is None) for section, key, text, location, _ in resulting_rows] != expected:
        raise ValueError('Repacked LOC does not match the expected texts, keys and empty slots')
    return result


def directory_entries(plain):
    cursor = 22
    positions = {}
    while 0 < plain[cursor] < 128:
        size = plain[cursor]
        end = cursor + size + 1
        name = bytes(plain[cursor + 1:end])
        if not name.endswith(b'\0') or b'\0' in name[:-1]:
            break
        positions[name[:-1]] = end
        cursor = end + 12
    return positions


def rebuild_english(common, translations, verified_sources):
    catalog = loc_directory(common)
    candidates, rejected = loc_candidates(common, catalog)
    if rejected:
        raise ValueError(f'Invalid LOC resources in the source LIN: {rejected}')
    english = match_language(candidates, catalog)
    entries = directory_entries(common)
    indexed_arenas = [struct.unpack_from('<I', common, offset)[0] for offset in entries.values()]
    indexed_arenas = sorted(set(indexed_arenas))
    arena_limits = dict(zip(indexed_arenas, indexed_arenas[1:] + [struct.unpack_from('<I', common, 8)[0]], strict=True))
    arena = struct.unpack_from('<I', common, 8)[0]
    edits, covered, moved = [], set(), []
    modified = bytearray(common)
    for name, offset, size, rows in english:
        original = memoryview(common)[offset:offset + size]
        source_id = (name, sha(original))
        if source_id not in verified_sources:
            raise ValueError(f'The original resource is missing from the source ledger: {name}')
        targets = {}
        for ordinal, (section, key, text, location, _) in enumerate(rows):
            if location is None or not text.strip():
                continue
            if text not in translations:
                raise ValueError(f'Untranslated source at {name}/{section}/{key}')
            covered.add(text)
            target = translations[text]
            if target is not None and target != text:
                targets[ordinal] = target
        if not targets:
            continue
        replacement = rebuild_loc(original.tobytes(), targets)
        directory = entries[fr'DataPSX2\System\Localization\{name}_int.loc'.encode('ascii')]
        virtual, indexed_size = struct.unpack_from('<II', common, directory)
        if indexed_size != size:
            raise ValueError(f'Unexpected indexed size for {name}')
        if virtual + len(replacement) > arena_limits[virtual]:
            arena = (arena + 15) & ~15
            virtual = arena
            arena += len(replacement)
            moved.append(name)
        struct.pack_into('<II', modified, directory, virtual, len(replacement))
        edits.append((offset, size, replacement))
    struct.pack_into('<I', modified, 8, arena)
    for offset, size, replacement in reversed(edits):
        modified[offset:offset + size] = replacement
    return modified, covered, moved
