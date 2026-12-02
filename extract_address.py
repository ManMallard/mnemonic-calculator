"""Reduce a split=1 output.txt (several addresses per line) to one address per
line, keeping the "N: ..." numbering so it still lines up with input.txt.

Each output.txt line looks like:
    123: 1Legacy..., 3Wrapped..., bc1qNative...
in --paths order (default 44,49,84). This writes a new file with only the
chosen path, e.g. for --which 84:
    123: bc1qNative...

  python3 extract_address.py --in output.txt --out output_84.txt --which 84

Then train on the smaller file:
  python3 train_byt5.py --input input.txt --output output_84.txt --paths 84 --use 84 ...

Streams line by line, so the input can be any size.
"""
import argparse


def resolve(which, paths, address_count):
    """Map --which (a path label like 84, or a 1-based position) to the column
    index in each line. Returns (index, path_label)."""
    columns = [p for p in paths for _ in range(address_count)]  # path-major order
    which = which.strip()
    if which in paths:
        return columns.index(which), which          # first index of that path
    if which.isdigit() and 1 <= int(which) <= len(columns):
        i = int(which) - 1
        return i, columns[i]
    raise SystemExit(f'--which: {which!r} is not a path in {paths} nor a position 1..{len(columns)}')


def main():
    p = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description='Keep one address per line from a multi-address output.txt, '
                    'preserving the "N: " index so it stays aligned with input.txt.')
    p.add_argument('--in', dest='inp', default='output.txt', help='source output.txt')
    p.add_argument('--out', default='output_84.txt', help='destination file to write')
    p.add_argument('--which', default='84',
                  help='which address to keep: path label (44/49/84) or 1-based position')
    p.add_argument('--paths', default='44,49,84',
                  help='paths the data was generated with, in column order')
    p.add_argument('--address_count', type=int, default=1,
                  help='receive indexes per path in the data (matches the generator)')
    args = p.parse_args()

    paths = tuple(x.strip() for x in args.paths.split(',') if x.strip())
    col, label = resolve(args.which, paths, args.address_count)
    print(f'keeping column {col + 1} (path {label}) of {len(paths) * args.address_count}')

    kept = skipped = 0
    with open(args.inp, encoding='utf-8') as fin, open(args.out, 'w', encoding='utf-8') as fout:
        for line in fin:
            idx, sep, rest = line.partition(':')
            if not sep:
                skipped += 1
                continue
            parts = [a.strip() for a in rest.split(',')]
            if col >= len(parts):
                skipped += 1  # line doesn't have that many addresses
                continue
            fout.write(f'{idx.strip()}: {parts[col]}\n')
            kept += 1

    print(f'wrote {kept} lines to {args.out}' + (f'  ({skipped} skipped)' if skipped else ''))


if __name__ == '__main__':
    main()
