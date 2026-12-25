"""Extract and time the English movie track using the project's local whisper.cpp."""
import concurrent.futures
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from pycdlib import PyCdlib

from extract_scda_movie_voice import View, extract, read_catalog, stock_file_extent


ROOT = Path('work/movie_v014')
ISO = Path('work/SCDA_PS2_ZH_ICELAND_SUBS_v013_TEST_ONLY.iso')
MOVIES = ('iceland_intro prison_intro conclusion iceland_outro cozumel_intro end_la_explo '
          'hq1_intro_a okhotsk_intro_a end_nv_explo hq1_intro_b okhotsk_intro_b end_save_all '
          'hq2_intro_a okhotsk_torture ny_intro_a hq2_intro_b kinshasa_intro ny_intro_b '
          'moneytrain_intro_a moneytrain_outro ny_halojump moneytrain_intro_b ny_enrica_death ny_outro end_intro').split()


def run(name):
    prefix = ROOT / name
    if prefix.with_suffix('.ready').exists():
        return
    with ISO.open('rb') as stream:
        if name in ('teaser', 'logos'):
            disc = PyCdlib()
            disc.open(str(ISO))
            try:
                rec = disc.get_record(iso_path='/VIDEOS/' + name.upper() + '.INT;1')
                size = rec.get_data_length()
                source = View(stream, rec.extent_location() * 2048, size)
                member = SimpleNamespace(offset=0, size=size)
            finally:
                disc.close()
        else:
            start, size = stock_file_extent(stream, 'VIDEOS.UMD')
            source = View(stream, start, size)
            member, = (e for e in read_catalog(source.read, size).entries
                       if e.name.rsplit('\\', 1)[-1].casefold() == name + '.int')
        pcm, meta = extract(source, member, 0)
    wav = prefix.with_suffix('.wav')
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 's16le', '-ar', str(meta['audio_rate']), '-ac', '1',
                    '-i', 'pipe:0', '-ar', '16000', str(wav)], input=pcm, check=True)
    prefix.with_suffix('.meta').write_text(json.dumps(meta), encoding='utf-8')
    with prefix.with_suffix('.log').open('wb') as log:
        subprocess.run([str(ROOT/'whisper/Release/whisper-cli.exe'), '-m', str(ROOT/'whisper/ggml-medium-q5_0.bin'),
                        '-l', 'en', '-t', '5', '-bs', '3', '-bo', '2', '-ml', '90', '-sow', '-ojf', '-osrt',
                        '-f', str(wav), '-of', str(prefix)], stdout=log, stderr=subprocess.STDOUT, check=True)
    segments = json.loads(prefix.with_suffix('.json').read_text(encoding='utf-8'))['transcription']
    lines = ['%d\t%d\t%s' % (s['offsets']['from'], s['offsets']['to'], s['text'].strip()) for s in segments]
    prefix.with_suffix('.ready').write_text('\n'.join(lines), encoding='utf-8')
    print(name, meta, len(lines), flush=True)


if __name__ == '__main__':
    failed = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {pool.submit(run, name): name for name in MOVIES}
        for future in concurrent.futures.as_completed(jobs):
            try:
                future.result()
            except Exception as error:
                failed.append(jobs[future])
                print(jobs[future], repr(error), flush=True)
    if failed:
        raise SystemExit('ASR incomplete: ' + ', '.join(failed))
