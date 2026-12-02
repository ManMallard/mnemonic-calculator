# mnemonic phrase address creator
# made by manmallard
# https://github.com/manmallard/mnemonic-calculator

import os
import random
import sys
import time
import binascii
import hashlib
import multiprocessing

import hdwallet
from mnemonic import Mnemonic
from bip_utils import Bip39SeedGenerator

DATABASE = r'database/11_13_2022/'

SUPPORTED_LANGUAGES = [
    'chinese_simplified', 'chinese_traditional', 'czech', 'english',
    'french', 'italian', 'japanese', 'korean', 'portuguese', 'spanish',
]

# BIP39 word count -> entropy "strength" in bits. Mnemonic.generate() only
# accepts one of these five values; every other word count is invalid BIP39.
WORDCOUNT_TO_STRENGTH = {12: 128, 15: 160, 18: 192, 21: 224, 24: 256}

BASE58_ALPHABET = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
BASE58_INDEX = {char: i for i, char in enumerate(BASE58_ALPHABET)}


def base58check_to_hash160(address):
    """Unwrap a Base58Check P2PKH address into its 20-byte hash160 (hex).

    Returns None if the address is malformed or its checksum does not match.
    """
    num = 0
    for char in address:
        digit = BASE58_INDEX.get(char)
        if digit is None:
            return None
        num = num * 58 + digit
    try:
        raw = num.to_bytes(25, 'big')  # 1 version byte + 20 hash bytes + 4 checksum bytes
    except OverflowError:
        return None
    payload, checksum = raw[:21], raw[21:]
    if hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4] != checksum:
        return None
    return payload[1:].hex()


def hash160_to_base58check(hash160_hex, version=b'\x00'):
    """Wrap a hash160 (hex) back into a Base58Check P2PKH address."""
    payload = version + bytes.fromhex(hash160_hex)
    raw = payload + hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    num = int.from_bytes(raw, 'big')
    encoded = ''
    while num:
        num, rem = divmod(num, 58)
        encoded = BASE58_ALPHABET[rem] + encoded
    leading_zeros = len(raw) - len(raw.lstrip(b'\x00'))
    return '1' * leading_zeros + encoded


def generate_random_mnemonic(num_words=24, language='english'):
    """Generate a random mnemonic phrase with the requested word count/language."""
    if language == 'random':
        language = random.choice(SUPPORTED_LANGUAGES)
    if num_words not in WORDCOUNT_TO_STRENGTH:
        raise ValueError('wordcount must be one of %s' % sorted(WORDCOUNT_TO_STRENGTH))
    # The `mnemonic` package expects lowercase language names ('english').
    mnemo = Mnemonic(language)
    return mnemo.generate(WORDCOUNT_TO_STRENGTH[num_words])


def generate_primary_key_and_address(wordcount=24, coin='BTC', verbose=0, language='english', unwrapped=0):
    """Generate a mnemonic phrase plus its derived private key, public key and address.

    If unwrapped is 1, the returned address is the raw hash160 (hex) and the
    Base58Check wrapping step is skipped.
    """
    if coin != 'BTC':
        # Only BTC derivation is wired up; fail loudly instead of silently
        # ignoring the coin= argument and returning a BTC address.
        raise ValueError("only coin='BTC' is currently supported")

    mnemonic_phrase = generate_random_mnemonic(wordcount, language)
    seed_bytes = Bip39SeedGenerator(mnemonic_phrase).Generate()
    seed_hex = binascii.hexlify(seed_bytes).decode('utf-8')
    wallet = hdwallet.HDWallet(symbol='BTC').from_seed(seed=seed_hex)
    private_key = wallet.private_key()
    public_key = wallet.public_key()
    if unwrapped:
        address = wallet.hash()  # hash160 of the public key, no Base58Check
    else:
        address = wallet.p2pkh_address()
    return mnemonic_phrase, private_key, public_key, address


def timer():
    """Measure the time it takes to generate a primary key and address."""
    start = time.time()
    generate_primary_key_and_address()
    end = time.time()
    print("Time taken:", end - start)


def main(database, args, lock):
    """Worker loop: generate keys and check them against the database.

    lock is a single multiprocessing.Lock shared by every worker, so writes to
    addresses.txt and mnemonic.txt from different processes never interleave.
    """
    while True:
        passphrase, private_key, public_key, address = generate_primary_key_and_address(
            args['wordcount'], args['coin'], args['verbose'], args['language'], args['unwrapped'])

        if args['verbose']:
            print(address)

        if not args['nosave']:
            with lock:
                with open('addresses.txt', 'a') as file:
                    file.write(passphrase + ', ' + address + '\n')
                if args['max_size'] > 0 and os.path.getsize('addresses.txt') >= args['max_size']:
                    break

        if address[-args['substring']:] in database:
            print('Potential match:', address)
            # The database stores wrapped addresses, so wrap only for confirmation.
            full_address = hash160_to_base58check(address) if args['unwrapped'] else address
            for filename in os.listdir(DATABASE):
                with open(DATABASE + filename) as file:
                    if any(line.strip() == full_address for line in file):
                        print('Match!\n')
                        with lock:
                            with open('mnemonic.txt', 'a') as mnemonic_file:
                                mnemonic_file.write(
                                    'mnemonic: ' + passphrase + '\n' +
                                    'hex private key: ' + str(private_key) + '\n' +
                                    'public key: ' + str(public_key) + '\n' +
                                    'address: ' + full_address + '\n\n')
                        break


def print_help():
    """Print help information."""
    print('''mnemonic-calculator homepage: https://github.com/manmallard/mnemonic-calculator
mnemonic-calculator QA support: https://github.com/manmallard/mnemonic-calculator/issues

Speed test:
execute 'python3 mnemonic-calculator.py time=1', the output will be the time it takes to bruteforce a single address in seconds

Quick start: run command 'python3 mnemonic-calculator.py'

By default this program runs with parameters:
python3 mnemonic-calculator.py verbose=0 substring=8 unwrapped=0 nosave=0

verbose: must be 0 or 1. If 1, then every bitcoin address that gets bruteforced will be printed to the terminal. This has the potential to slow the program down. An input of 0 will not print anything to the terminal and the bruteforcing will work silently. By default verbose is 0.

substring: to make the program memory efficient, the entire bitcoin address is not loaded from the database. Only the last <substring> characters are loaded. This significantly reduces the amount of RAM required to run the program. if you still get memory errors then try making this number smaller, by default it is set to 8. This opens us up to getting false positives (empty addresses mistaken as funded) with a probability of roughly 1/(58^<substring>) for wrapped addresses or 1/(16^<substring>) for unwrapped hash160s, however it does NOT leave us vulnerable to false negatives (funded addresses being mistaken as empty) so this is an acceptable compromise. Range 1-40 when unwrapped=1, 1-26 when unwrapped=0.

cpu_count: number of cores to run concurrently. More cores = more resource usage but faster bruteforcing. Omit this parameter to run with the maximum number of cores

nosave: must be 0 or 1 (default 0). If 1, generated mnemonic/address pairs are NOT appended to addresses.txt - nothing is written to disk except mnemonic.txt, and only when a confirmed match occurs. max_size has no effect with nosave=1.

language: language to pick words from, default is english. Pass "random" to choose a random language every time a passphrase is generated. Other options: "chinese_simplified", "spanish", "portuguese", "korean", "italian", "japanese", "french", "czech", "chinese_traditional"

wordcount: mnemonic word count, one of 12, 15, 18, 21, 24 (default 24)

coin: only "BTC" is currently supported

max_size: stop once addresses.txt reaches this size. Plain bytes or a KB/MB/GB suffix, e.g. max_size=500MB. Default 0 = run forever.

unwrapped: must be 0 or 1, default 0. If 0, normal 1... addresses are written. If 1, the raw 20-byte hash160 (40 hex characters) is written to addresses.txt instead of the Base58Check P2PKH address, and the wrapping step is skipped.

triedvalues: accepted for backwards compatibility but unused''')


def parse_flag(command, value):
    """Parse a 0/1 flag or exit with an error."""
    if value in ('0', '1'):
        return int(value)
    print('Invalid input.', command, 'must be 0 (false) or 1 (true)')
    sys.exit(-1)


if __name__ == '__main__':
    args = {
        'verbose': 0,
        'substring': 8,
        'cpu_count': multiprocessing.cpu_count(),
        'language': 'english',
        'wordcount': 24,
        'coin': 'BTC',
        'max_size': 0,  # 0 = run forever; otherwise max addresses.txt size in bytes
        'unwrapped': 0,  # 0 = write Base58Check address; 1 = write raw hash160 hex
        'nosave': 0,  # 1 = do not write addresses.txt at all
    }

    for arg in sys.argv[1:]:
        if '=' not in arg:
            print('Invalid argument:', arg, '(expected key=value)')
            print_help()
            sys.exit(-1)
        command, _, value = arg.partition('=')

        if command == 'help':
            print_help()
            sys.exit(0)
        elif command == 'time':
            timer()
            sys.exit(0)
        elif command == 'cpu_count':
            cpu_count = int(value)
            if 0 < cpu_count <= multiprocessing.cpu_count():
                args['cpu_count'] = cpu_count
            else:
                print('Invalid input. cpu_count must be greater than 0 and less than or equal to', multiprocessing.cpu_count())
                sys.exit(-1)
        elif command in ('verbose', 'unwrapped', 'nosave'):
            args[command] = parse_flag(command, value)
        elif command == 'substring':
            args['substring'] = int(value)
        elif command == 'triedvalues':
            pass  # kept for backwards compatibility; unused
        elif command == 'language':
            language = value.lower()
            if language == 'random' or language in SUPPORTED_LANGUAGES:
                args['language'] = language
            else:
                print('Invalid input. language must be one of:', ', '.join(SUPPORTED_LANGUAGES + ['random']))
                sys.exit(-1)
        elif command == 'wordcount':
            wordcount = int(value)
            if wordcount in WORDCOUNT_TO_STRENGTH:
                args['wordcount'] = wordcount
            else:
                print('Invalid input. wordcount must be one of:', sorted(WORDCOUNT_TO_STRENGTH))
                sys.exit(-1)
        elif command == 'coin':
            if value.upper() != 'BTC':
                print("Invalid input. Only coin='BTC' is currently supported")
                sys.exit(-1)
            args['coin'] = 'BTC'
        elif command == 'max_size':
            val = value.upper()
            if val.endswith('GB'):
                args['max_size'] = int(val[:-2]) * 1024 ** 3
            elif val.endswith('MB'):
                args['max_size'] = int(val[:-2]) * 1024 ** 2
            elif val.endswith('KB'):
                args['max_size'] = int(val[:-2]) * 1024
            else:
                args['max_size'] = int(val)
        else:
            print('Invalid input:', command)
            print_help()
            sys.exit(-1)

    # A hash160 is 40 hex characters; a P2PKH address is at most 34 (substring capped at 26).
    max_substring = 40 if args['unwrapped'] else 26
    if not 0 < args['substring'] <= max_substring:
        print('Invalid input. substring must be between 1 and', max_substring)
        sys.exit(-1)

    print('reading database files...')
    database = set()
    for filename in os.listdir(DATABASE):
        with open(DATABASE + filename) as file:
            for address in file:
                address = address.strip()
                if address.startswith('1'):
                    if args['unwrapped']:
                        # Unwrap once at load time so workers never have to wrap.
                        address = base58check_to_hash160(address)
                        if address is None:
                            continue
                    database.add(address[-args['substring']:])
    print('DONE')

    print('database size: ' + str(len(database)))
    print('processes spawned: ' + str(args['cpu_count']))

    lock = multiprocessing.Lock()
    for cpu in range(args['cpu_count']):
        multiprocessing.Process(target=main, args=(database, args, lock)).start()
