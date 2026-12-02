# Download the latest list of funded Bitcoin addresses and install it as the
# database mnemonic-calculator.py reads.
#
# Usage: python3 update_database.py [url=<.txt.gz URL>] [chunk_mb=<n>] [all=1]
#
# The new database goes into database/<MM_DD_YYYY>/, split into files of at
# most chunk_mb MB (default 17.5, matching the existing files and under
# GitHub's 50 MB limit), and the DATABASE line in mnemonic-calculator.py is
# pointed at it. Older database folders are left in place.

import datetime
import gzip
import io
import os
import re
import shutil
import sys
import urllib.parse
import urllib.request

SITE = 'http://addresses.loyce.club/'
# Used only if the file can't be found from the site's index page.
FALLBACK_URL = SITE + 'blockchair_bitcoin_addresses_and_balance_LATEST.tsv.gz'
CALCULATOR = 'mnemonic-calculator.py'
DATABASE_ROOT = 'database'


def is_supported_address(address):
    """Same filter as mnemonic-calculator.py: 1..., 3... and 42-char bc1q..."""
    return address.startswith(('1', '3')) or (address.startswith('bc1q') and len(address) == 42)


def parse_args(argv):
    args = {'url': '', 'chunk_mb': 17.5, 'all': 0}
    for arg in argv:
        key, sep, value = arg.partition('=')
        if not sep or key not in args:
            print('Unknown argument: ' + arg)
            print('Usage: python3 update_database.py [url=<.txt.gz URL>] [chunk_mb=<n>] [all=1]')
            sys.exit(-1)
        if key == 'url':
            args[key] = value
        elif key == 'chunk_mb':
            args[key] = float(value)
            if not 0 < args[key] < 50:
                print('chunk_mb must be between 0 and 50')
                sys.exit(-1)
        else:
            args[key] = int(value)
    return args


def split_suffix(n):
    """0 -> 'aa', 1 -> 'ab', ... like the existing database_aa, database_ab files."""
    letters = 'abcdefghijklmnopqrstuvwxyz'
    suffix = ''
    width = 2
    while n >= 26 ** width:
        n -= 26 ** width
        width += 1
    for _ in range(width):
        suffix = letters[n % 26] + suffix
        n //= 26
    return suffix


def open_url(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'mnemonic-calculator'}))


def find_latest_url():
    """Pick the newest address list linked from the site's index page."""
    try:
        with open_url(SITE) as response:
            page = response.read().decode('utf-8', errors='replace')
    except Exception as error:
        print('Could not read ' + SITE + ' (' + str(error) + '); trying ' + FALLBACK_URL)
        return FALLBACK_URL
    links = re.findall(r'href="([^"]+\.gz)"', page, flags=re.IGNORECASE)
    links = [urllib.parse.urljoin(SITE, link) for link in links]
    # Prefer the bitcoin "LATEST" file, then any bitcoin address list.
    for test in (lambda l: 'latest' in l.lower() and 'bitcoin' in l.lower() and 'cash' not in l.lower(),
                 lambda l: 'bitcoin' in l.lower() and 'address' in l.lower() and 'cash' not in l.lower()):
        matches = [link for link in links if test(link)]
        if matches:
            return matches[0]
    print('No address list found on ' + SITE + '; trying ' + FALLBACK_URL)
    if links:
        print('Links on the page: ' + ', '.join(links))
    return FALLBACK_URL


def download_and_split(url, out_dir, chunk_bytes, keep_all):
    print('downloading ' + url)
    request = urllib.request.Request(url, headers={'User-Agent': 'mnemonic-calculator'})
    kept = skipped = 0
    chunk_index = 0
    chunk_size = 0
    out = None
    with urllib.request.urlopen(request) as response:
        lines = io.TextIOWrapper(gzip.GzipFile(fileobj=response), encoding='ascii', errors='replace')
        for line in lines:
            # Plain lists have one address per line; .tsv lists have
            # "address<TAB>balance" and a header line.
            address = line.split('\t', 1)[0].strip()
            if not address or address == 'address':
                continue
            if not keep_all and not is_supported_address(address):
                skipped += 1
                continue
            data = address + '\n'
            if out is None or chunk_size + len(data) > chunk_bytes:
                if out:
                    out.close()
                out = open(os.path.join(out_dir, 'database_' + split_suffix(chunk_index)), 'w', newline='\n')
                chunk_index += 1
                chunk_size = 0
            out.write(data)
            chunk_size += len(data)
            kept += 1
            if kept % 5_000_000 == 0:
                print('  {:,} addresses written...'.format(kept))
    if out:
        out.close()
    return kept, skipped, chunk_index


def point_calculator_at(folder):
    with open(CALCULATOR, encoding='utf-8') as file:
        source = file.read()
    new_source, count = re.subn(r"^DATABASE = r?'[^']*'", "DATABASE = r'" + folder + "'",
                                source, count=1, flags=re.MULTILINE)
    if count != 1:
        print('Could not find the DATABASE line in ' + CALCULATOR + '; set it to ' + folder + ' by hand.')
        return
    with open(CALCULATOR, 'w', encoding='utf-8', newline='') as file:
        file.write(new_source)
    print(CALCULATOR + ' now reads ' + folder)


def main():
    args = parse_args(sys.argv[1:])
    if not os.path.isfile(CALCULATOR):
        print('Run this from the mnemonic-calculator folder (' + CALCULATOR + ' not found).')
        sys.exit(-1)

    name = datetime.date.today().strftime('%m_%d_%Y')
    final_dir = os.path.join(DATABASE_ROOT, name)
    # Write into a temporary folder so a failed download never leaves a half database.
    temp_dir = final_dir + '_partial'
    shutil.rmtree(temp_dir, ignore_errors=True)
    os.makedirs(temp_dir)

    url = args['url'] or find_latest_url()
    try:
        kept, skipped, files = download_and_split(
            url, temp_dir, int(args['chunk_mb'] * 1_000_000), args['all'])
    except Exception as error:
        shutil.rmtree(temp_dir, ignore_errors=True)
        print('Download failed: ' + str(error))
        print('Nothing was changed.')
        sys.exit(-1)

    if kept == 0:
        shutil.rmtree(temp_dir, ignore_errors=True)
        print('The download contained no usable addresses. Nothing was changed.')
        sys.exit(-1)

    shutil.rmtree(final_dir, ignore_errors=True)
    os.rename(temp_dir, final_dir)
    print('DONE: {:,} addresses in {} files in {}'.format(kept, files, final_dir))
    if skipped:
        print('Skipped {:,} addresses of types this program does not generate (use all=1 to keep them).'
              .format(skipped))
    point_calculator_at(DATABASE_ROOT + '/' + name + '/')


if __name__ == '__main__':
    main()
