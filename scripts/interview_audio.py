"""Render private reply lines with eSpeak NG and transcribe locally with faster-whisper."""
import argparse
from pathlib import Path
import re
import subprocess

from faster_whisper import WhisperModel

VOICES = [('en-us', 150), ('en-gb+f3', 165), ('en-us+m3', 180)]


def spoken(text):
    def phone(match):
        return ' '.join(re.findall(r'\d', match[0]))

    text = re.sub(r'\b\d{3}[ .-]?\d{3}[ .-]?\d{4}\b', phone, text)
    text = re.sub(r'([\w.+-]+)@([\w.-]+\w)', lambda m: m[0].replace('@', ' at ').replace('.', ' dot '), text)
    return re.sub(r'\$?(\d+)[kK]\b', r'\1 thousand dollars', text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--model', default='small.en')
    args = parser.parse_args()
    paths = sorted((args.source / 'transcripts').glob('*.txt'))
    if not paths or args.output.resolve().is_relative_to(args.source.resolve()):
        parser.error('Supply transcripts/*.txt and a separate output directory')
    out = args.output / 'transcripts'
    out.mkdir(parents=True, exist_ok=False)
    model = WhisperModel(args.model, device='cpu', compute_type='float32', cpu_threads=4, local_files_only=True)
    for index, path in enumerate(paths):
        voice, speed = VOICES[index % len(VOICES)]
        replies = []
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            audio = args.output / f'{path.stem}-{len(replies)}.wav'
            subprocess.run(['espeak-ng', '-v', voice, '-s', str(speed), '-w', audio, '--stdin'],
                           input=spoken(line), text=True, check=True, timeout=30)
            segments, _ = model.transcribe(str(audio), language='en', beam_size=1, temperature=0)
            transcript = ''.join(segment.text for segment in segments).strip()
            replies.append(transcript or '[inaudible]')
        (out / path.name).write_text('\n'.join(replies) + '\n')
        print(index + 1, voice, speed, len(replies), flush=True)


if __name__ == '__main__':
    main()
