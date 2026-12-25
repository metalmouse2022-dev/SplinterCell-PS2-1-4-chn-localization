import argparse
import hashlib
import json
import struct
from pathlib import Path

from PIL import ImageFont

from build_scda_full_text_iso import stock_file_extent
from build_scda_hybrid_font_iso import patch_executable_extent
from build_scda_image_iso import copy_ranges, readback
from build_scda_playtest_iso import ISO_LENGTH, View, filesystem_report
from repack_scda_off_lins import read_catalog
from scda_full_movie_renderer import CODE, STATE, install, renderer
from scda_movie_cue_data import compile_movies
from verify_scda_movie_hooks import verify_all


BASE_HASH = 'c56f452da566d431a902e3b40d11d369fef8b5e8dfb4596af8fccb7d232c0b6c'


def sources(stream, directory):
    offset, size = stock_file_extent(stream, 'VIDEOS.UMD')
    view = View(stream, offset, size)
    movies, training, background = {}, [], []
    for member in read_catalog(view.read, size).entries:
        name = member.name.rsplit('\\', 1)[-1].removesuffix('.int').lower()
        _, fps, _, chunks, tracks, _, _, _, _, _ = struct.unpack('<If8I', view.read(member.offset, 40))
        if name.startswith('fv-'):
            training.append(name)
        elif name == 'back_menu' and tracks == 0:
            background.append(name)
        else:
            video = member.offset + 40 + (chunks + 1) * 4
            w, h, _, _, frames = struct.unpack('<5I', view.read(video + 100, 20))
            meta = dict(width=w * 16, height=h * 16, frames=frames, fps=fps)
            cues = json.loads((directory / (name + '.json')).read_text(encoding='utf-8'))
            if not cues or any(not c['en_reference'].strip() or not c['zh'].strip() for c in cues):
                raise ValueError(f'Missing spoken content in {name}')
            movies[name] = meta, cues
    if (len(movies), len(training), background) != (25, 19, ['back_menu']):
        raise ValueError('Unexpected movie catalogue')
    if movies.keys() != {p.stem for p in directory.glob('*.json')}:
        raise ValueError('Movie scripts do not match the English disc catalogue')
    return movies, sorted(training)


def main():
    parser = argparse.ArgumentParser()
    for arg in ('base', 'directory', 'font', 'output', 'report'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    pending = args.output.with_suffix('.iso.incomplete')
    if any(p.exists() for p in (pending, args.output, args.report)):
        raise ValueError('Use new output paths')
    fonts = {width: ImageFont.truetype(str(args.font), size) for width, size in ((640, 24), (368, 16))}
    if fonts[640].getname() != ('Noto Sans SC', 'Medium'):
        raise ValueError('Use the verified Noto Sans SC Medium font')
    with args.base.open('rb') as stream:
        if args.base.stat().st_size != ISO_LENGTH or hashlib.file_digest(stream, 'sha256').hexdigest() != BASE_HASH:
            raise ValueError('Expected the verified v013 ISO')
        movies, training = sources(stream, args.directory)
        payload, xtable, films, glyph_count = compile_movies(movies, fonts)
        hooks, code = renderer(xtable)
        tested = verify_all(movies, fonts, hooks, code, payload)
        source = View(stream, 0, ISO_LENGTH)
        placement = {}

        def transform(original):
            patched, labels, new_end = install(original, payload, xtable)
            placement.update(heap_start=hex(new_end), movie_arena_start=hex(new_end + 4096),
                             extra_vs_v013_bytes=len(patched) - len(original))
            return patched, labels

        edits, labels, elf_sha = patch_executable_extent(args.base, source, transform, next_file='EXPORT.MAP')
        before = filesystem_report(args.base)
        with pending.open('xb') as out:
            copy_ranges(source, out, edits)
        with pending.open('rb') as out:
            if out.seek(0, 2) != ISO_LENGTH:
                raise ValueError('Incorrect output image length')
            sha = readback(source, View(out, 0, ISO_LENGTH), edits)
        after = filesystem_report(pending)
        if after != dict(before, offline=elf_sha):
            raise ValueError('Dual-filesystem readback failed')
        pending.rename(args.output)
    report = dict(status='FULL_MOVIE_SUBTITLES_VERIFIED_OFFLINE', image=args.output.name, sha256=sha,
                  baseline=args.base.name, baseline_sha256=BASE_HASH, bytes=ISO_LENGTH,
                  movie_count=len(films), cues=sum(len(f['cues']) for f in films.values()),
                  compiled_glyph_shapes=glyph_count, subtitle_data_bytes=len(payload),
                  font=args.font.name, native_training_movies=training, silent_menu='back_menu',
                  original_movie_bundle_identical=True, original_level_bundle_identical=True,
                  all_other_disc_bytes_identical=True, executable_sha256=elf_sha,
                  packed_cues_pixel_checked=True, instruction_test_movies=tested, user_runtime_test_pending=True,
                  compiled_code_bytes=STATE - CODE, **placement,
                  hooks={k:hex(labels[k]) for k in ('movie_opened','close_movie','draw_movie')}, movies=films)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'{args.output.name} {sha} ({report["movie_count"]} films, {report["cues"]} cues)')


if __name__ == '__main__':
    main()
