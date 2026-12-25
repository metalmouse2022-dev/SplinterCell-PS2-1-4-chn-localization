"""Read the original North American PS2 disc and its IMG directories."""
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT.parent / 'sc2-pandora-tomorrow' / 'tools'))
from sc2_disc import CHDMAN, Disc, catalog, sha, unpack

CHD = ROOT / '1147918579.chd'
BOOT = b'BOOT2 = cdrom0:\\SLUS_206.52;1\r\nVER = 1.02\r\nVMODE = NTSC\r\n'
SIZE = 2835382272


@contextmanager
def stock_disc():
    with CHD.open('rb') as stream:
        header = stream.read(124)
    if header[84:104].hex() != 'eb05a99ccba4765b3f551c72e90d04f6682292c0':
        raise ValueError('Unexpected source CHD')
    work = ROOT / 'work'
    work.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=work, suffix='.bin', delete=False) as tmp:
        scratch = Path(tmp.name)
    try:
        disc = Disc(CHD, CHDMAN, scratch)
        boot = disc.files['SYSTEM.CNF']
        if disc.iso_size != SIZE or disc.read(boot.offset, boot.size) != BOOT:
            raise ValueError('Unexpected disc version or length')
        yield disc
    finally:
        scratch.unlink(missing_ok=True)
