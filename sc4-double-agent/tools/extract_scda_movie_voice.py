import argparse
import struct
import subprocess
from array import array
from pathlib import Path

from build_scda_full_text_iso import stock_file_extent
from build_scda_playtest_iso import View
from repack_scda_off_lins import read_catalog


STEPS = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50,
    55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279,
    307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282,
    1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871,
    5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818,
    18500, 20350, 22385, 24623, 27086, 29794, 32767,
)
STEP_CHANGE = (-1, -1, -1, -1, 2, 4, 6, 8)


def decode_voice(data, channels=2):
    # Ubisoft IMA v5 begins with 10 stereo PCM samples. The following bytes
    # hold the left channel in the high nibble and the right in the low nibble.
    if len(data) < 28 + channels * 20 or data[0] != 5 or struct.unpack_from('<H', data, 14)[0] != 10:
        raise ValueError('Expected Ubisoft IMA v5 with ten introductory samples')
    if channels == 1:
        sample, index = struct.unpack_from('<hB', data, 16)
        if index > 88:
            raise ValueError('Invalid mono IMA step index')
        mono = array('h', struct.unpack_from('<10h', data, 28))
        for packed in memoryview(data)[48:]:
            for code in (packed >> 4, packed & 15):
                magnitude = code & 7
                change = STEPS[index] * (2 * magnitude + 1) >> 3
                sample = max(-32768, min(32767, sample + (-change if code & 8 else change)))
                index = max(0, min(88, index + STEP_CHANGE[magnitude]))
                mono.append(sample)
        return mono.tobytes()
    histories = [struct.unpack_from('<h', data, pos)[0] for pos in (16, 20)]
    indices = [data[pos] for pos in (18, 22)]
    if max(indices) > 88:
        raise ValueError('Invalid IMA step index')
    mono = array('h', ((l + r) // 2 for l, r in struct.iter_unpack('<2h', data[28:68])))
    for packed in memoryview(data)[68:]:
        for ch, code in enumerate((packed >> 4, packed & 15)):
            magnitude = code & 7
            change = STEPS[indices[ch]] * (2 * magnitude + 1) >> 3
            sample = histories[ch] + (-change if code & 8 else change)
            histories[ch] = max(-32768, min(32767, sample))
            indices[ch] = max(0, min(88, indices[ch] + STEP_CHANGE[magnitude]))
        mono.append((histories[0] + histories[1]) // 2)
    return mono.tobytes()


def extract(source, member, audio_track):
    def read(offset, length):
        if not 0 <= offset <= offset + length <= member.size:
            raise ValueError('Requested data exceeds the selected .int')
        return source.read(member.offset + offset, length)

    _, fps, chunk_frames, count, layers, flags, video_size, aux, audio_size, extra = struct.unpack(
        '<If8I', read(0, 40))
    if (not 1 <= count <= 10000 or not 1 <= chunk_frames <= 30 or not 0 <= audio_track < layers <= 8 or
            (aux, extra, flags) != (0, 0, 0x10001) or audio_size != 20 + (count + 1) * 4):
        raise ValueError('Unexpected .int layout')
    chunks = struct.unpack(f'<{count + 1}I', read(40, 4 * (count + 1)))
    at = 40 + 4 * (count + 1)
    video = read(at, video_size)
    w, h, _, _, frames, video_end = struct.unpack_from('<6I', video, 100)
    if not (0 < frames <= count * chunk_frames and video_size == 132 + frames * 4):
        raise ValueError('Invalid video frame count or table')
    frames_table = struct.unpack_from(f'<{frames}I', video, 132) + (video_end,)
    at += video_size
    tracks = []
    for _ in range(layers):
        header = read(at, audio_size)
        encoding, depth, channels, rate = struct.unpack_from('<4I', header, 4)
        if (encoding, depth) != (2, 16) or (channels, rate) not in ((2, 32000), (1, 24000), (2, 48000)):
            raise ValueError('Unexpected movie IMA audio format')
        if len(tracks) == audio_track:
            selected_format = (channels, rate)
        tracks.append(struct.unpack_from(f'<{count + 1}I', header, 20))
        at += audio_size
    start = (at + 63) & ~63
    if (start + chunks[-1] != member.size or
            any(tbl[0] or any(a > b for a, b in zip(tbl, tbl[1:])) for tbl in (chunks, frames_table, *tracks))):
        raise ValueError('Movie tables have invalid spans')
    encoded = bytearray()
    for i in range(count):
        video_len = frames_table[min(frames, (i + 1) * chunk_frames)] - frames_table[min(frames, i * chunk_frames)]
        audio_lengths = [layer[i + 1] - layer[i] for layer in tracks]
        if not 0 <= chunks[i + 1] - chunks[i] - video_len - sum(audio_lengths) < 64:
            raise ValueError(f'Movie chunk boundary mismatch at chunk {i}')
        encoded.extend(read(start + chunks[i] + video_len + sum(audio_lengths[:audio_track]),
                            audio_lengths[audio_track]))
    channels, rate = selected_format
    pcm = decode_voice(encoded, channels)
    return pcm, dict(width=w * 16, height=h * 16, frames=frames, fps=fps, audio_track=audio_track,
                     audio_rate=rate, audio_samples=len(pcm) // 2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('iso', type=Path)
    parser.add_argument('movie')
    parser.add_argument('wav', type=Path)
    parser.add_argument('--track', default=0, type=int)
    parser.add_argument('--ffmpeg', default='ffmpeg')
    args = parser.parse_args()
    if args.wav.exists():
        raise ValueError('Use a new WAV output path')
    with args.iso.open('rb') as stream:
        offset, size = stock_file_extent(stream, 'VIDEOS.UMD')
        source = View(stream, offset, size)
        catalog = read_catalog(source.read, size)
        member, = (entry for entry in catalog.entries if entry.name.rsplit('\\', 1)[-1].casefold() == args.movie.casefold())
        audio, report = extract(source, member, args.track)
    subprocess.run([args.ffmpeg, '-hide_banner', '-loglevel', 'error', '-n', '-f', 's16le',
                    '-ar', str(report['audio_rate']), '-ac', '1', '-i', 'pipe:0', '-ar', '16000', str(args.wav)],
                   input=audio, check=True)
    print(report)


if __name__ == '__main__':
    main()
