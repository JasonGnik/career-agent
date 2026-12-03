from pathlib import Path


def default_file(name):
    packaged = Path(__file__).with_name('defaults') / name
    if packaged.is_file():
        return packaged
    stem, suffix = name.rsplit('.', 1)
    return Path(__file__).resolve().parents[2] / f'{stem}.example.{suffix}'
