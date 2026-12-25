import argparse
import hashlib
import json
import struct
from pathlib import Path

from PIL import ImageFont
from pycdlib import PyCdlib

from build_scda_font_capacity import CapacityFont
from build_scda_full_text_iso import LIN_LIMIT, align_sector, catalog_plan, stock_file_extent, verify_image, write_sequential
from build_scda_noto_font_iso import STARTUP_ELF, STARTUP_FONT, rasterize, startup_map
from build_scda_playtest_iso import ISO_LENGTH, SECTOR, UMD_LBA, UMD_LENGTH, View, decode, filesystem_report
from build_scda_trimmed_font_probe import NATIVE, STOCK_COUNT
from repack_scda_off_lins import read_catalog
from scan_scda_english import sha
from scda_hybrid_font import make_delta, paired_glyphs, replace_body_font, verify_delta
from scda_hybrid_renderer import patch_elf
from scda_startup_text import TABLE, TABLE_SIZE, decode_atlas, draw_han, encode_atlas


class RebuiltLins:
    def __init__(self, source, members, deltas):
        self.source = source
        self.members = members
        self.deltas = deltas

    def __contains__(self, name):
        return name in self.deltas

    def __getitem__(self, name):
        member = self.members[name]
        return self.deltas[name].materialize(self.source.read(member.offset, member.size))


def patch_executable_extent(path, source, transform=patch_elf, next_file=None):
    name = 'SC4_OFF.ELF'
    address, size = stock_file_extent(source.stream, name)
    patched, hooks = transform(source.read(address, size))
    end_limit = address + align_sector(size)
    if next_file is not None:
        end_limit, _ = stock_file_extent(source.stream, next_file)
    if (len(patched) < size or address + align_sector(len(patched)) > end_limit or
            any(source.read(address + size, len(patched) - size))):
        raise ValueError('The texture dispatcher does not fit within the existing ELF sector allocation')
    fs = PyCdlib()
    fs.open(str(path))
    try:
        iso = fs.get_record(iso_path='/SC4_OFF.ELF;1')
        udf = fs.get_record(udf_path='/SC4_OFF.elf')
        if (iso.extent_location() * SECTOR, iso.get_data_length(), udf.get_data_length()) != (address, size, size):
            raise ValueError('ISO9660 and UDF disagree about the ELF extent')
        root = iso.parent
        root_at = root.extent_location() * SECTOR
        listing = source.read(root_at, root.get_data_length())
        cursor = 0
        while cursor < len(listing):
            length = listing[cursor]
            if not length:
                cursor = align_sector(cursor + 1)
                continue
            item = listing[cursor:cursor + length]
            if item[33:33 + item[32]] == b'SC4_OFF.ELF;1':
                break
            cursor += length
        else:
            raise ValueError('Missing ISO9660 ELF directory entry')
        if item[10:18] != struct.pack('<I', size) + struct.pack('>I', size):
            raise ValueError('Unexpected ISO9660 file length')
        iso_size = struct.pack('<I', len(patched)) + struct.pack('>I', len(patched))

        udf_at = udf.orig_extent_loc * SECTOR
        udf_record = udf.record()
        if (len(udf.alloc_descs) != 1 or udf.alloc_descs[0].extent_length != size or
                source.read(udf_at, len(udf_record)) != udf_record):
            raise ValueError('The UDF ELF descriptor could not be reproduced exactly')
        udf.info_len = len(patched)
        udf.alloc_descs[0].extent_length = len(patched)
        udf.log_block_recorded += (align_sector(len(patched)) - align_sector(size)) // SECTOR
        new_udf = udf.record()
        if len(new_udf) != len(udf_record):
            raise ValueError('Editing the UDF descriptor moved its boundaries')
        return {address: patched, root_at + cursor + 10: iso_size, udf_at: new_udf}, hooks, sha(patched)
    finally:
        fs.close()


def startup_fusion(source, fusion, ledger):
    exe_at, exe_size = stock_file_extent(source.stream, STARTUP_ELF)
    executable = source.read(exe_at, exe_size)
    table = executable[TABLE:TABLE + TABLE_SIZE]
    codes = startup_map(executable, ledger)
    base_at, base_size = stock_file_extent(source.stream, STARTUP_FONT)
    base_data = source.read(base_at, base_size)
    atlas, rows = decode_atlas(base_data, table)
    glyphs = draw_han(fusion, map(chr, codes.values()))
    atlas.update({slot: glyphs[chr(code)] for slot, code in codes.items()})
    pixel, pixel_table, pixel_rows, _ = encode_atlas(base_data, [(slot, atlas[slot]) for slot in table if slot])
    if (len(pixel), pixel_table, pixel_rows) != (base_size, table, rows):
        raise ValueError('The rebuilt startup sheet changed its layout')
    return base_at, bytes(pixel), len(codes)


def prepare_lins(umd, members, fusion, noto):
    pairs, deltas, stats = {}, {}, []
    for entry in members.values():
        if entry.size > LIN_LIMIT:
            raise ValueError(f'Oversized LIN {entry.name}')
        payload = umd.read(entry.offset, entry.size)
        plain = decode(payload)
        font = CapacityFont(plain)
        missing = set(font.codes[STOCK_COUNT:]) - pairs.keys()
        noto_masks = rasterize(noto, missing)
        for glyph, first, second in paired_glyphs(fusion, noto_masks, missing):
            pairs[glyph.code] = glyph, first, second
        edits, layout, guards, legacy = replace_body_font(plain, font, pairs)
        delta = make_delta(payload, plain, edits)
        rebuilt = delta.materialize(payload)
        verify_delta(payload, plain, font, rebuilt, edits, layout, guards, legacy, pairs)
        if not layout or len(rebuilt) > LIN_LIMIT:
            raise ValueError(f'Unexpected output size or repertoire for {entry.name}')
        deltas[entry.name] = delta
        stats.append(dict(name=entry.name, glyphs_per_face=len(layout), bytes_before=entry.size,
                          bytes_after=len(rebuilt), sha256=sha(rebuilt)))
        print(f'{entry.name}: {len(layout)} glyphs per face', flush=True)
    return deltas, stats, len(pairs)


def main():
    parser = argparse.ArgumentParser()
    for name in ('base', 'base_receipt', 'fusion', 'noto', 'ledger', 'output', 'report'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    base_receipt = json.loads(args.base_receipt.read_text(encoding='utf-8'))
    pending = args.output.with_suffix('.iso.incomplete')
    if any(path.exists() for path in (args.output, args.report, pending)):
        raise ValueError('Use fresh output paths')
    if (base_receipt['status'] != 'NOTO12_ISO_VERIFIED_OFFLINE' or base_receipt['image'] != args.base.name or
            args.base.stat().st_size != ISO_LENGTH):
        raise ValueError('Expected the verified v009 image')
    noto = ImageFont.truetype(str(args.noto), NATIVE)
    if noto.getname() != ('Noto Sans SC', 'Medium') or not ImageFont.truetype(str(args.fusion), NATIVE).getname()[0].startswith('Fusion Pixel'):
        raise ValueError('The fonts do not match the selected faces')

    with args.base.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != base_receipt['sha256']:
            raise ValueError('The v009 image differs from its verification receipt')
        source = View(stream, 0, ISO_LENGTH)
        umd = View(stream, UMD_LBA * SECTOR, UMD_LENGTH)
        catalog = read_catalog(umd.read, umd.size)
        if (len(catalog.entries), len(catalog.lins)) != (681, 39):
            raise ValueError('Unexpected offline resource inventory')
        members = {entry.name: entry for entry in catalog.lins}
        iso_edits, hooks, elf_hash = patch_executable_extent(args.base, source)
        start, font, startup_codes = startup_fusion(source, args.fusion, args.ledger)
        iso_edits[start] = font
        deltas, stats, unique = prepare_lins(umd, members, args.fusion, noto)
        plan = catalog_plan(umd, catalog, deltas)
        changes = RebuiltLins(umd, members, deltas)
        with pending.open('xb') as output:
            write_sequential(source, output, catalog, plan, changes, iso_edits)
        with pending.open('rb') as output:
            digest = verify_image(source, View(output, 0, ISO_LENGTH), catalog, plan, changes, iso_edits)
        original_fs = filesystem_report(args.base)
        rebuilt_fs = filesystem_report(pending)
        if rebuilt_fs.pop('offline') != elf_hash or rebuilt_fs != {k: v for k, v in original_fs.items() if k != 'offline'}:
            raise ValueError('Finished ISO9660/UDF extents or the patched SC4_OFF.ELF differ')
        pending.rename(args.output)

    report = dict(status='HYBRID_FONT_ISO_VERIFIED_OFFLINE', image=args.output.name, sha256=digest,
                  baseline=args.base.name, baseline_sha256=base_receipt['sha256'],
                  native_source=args.fusion.name, scaled_source=args.noto.name, native_raster_px=12,
                  atlas_pages=3, unique_glyphs_per_face=unique, startup_glyphs=startup_codes,
                  lin_members=stats, umd_members=len(catalog.entries),
                  aliases=plan[2], sc4_off_sha256=elf_hash, renderer_hooks=hooks, emulator_run=False)
    with args.report.open('x', encoding='utf-8') as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write('\n')
    print(f'{args.output.name} {digest}', flush=True)


if __name__ == '__main__':
    main()
