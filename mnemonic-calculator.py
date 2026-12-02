# mnemonic phrase address creator
# made by manmallard
# https://github.com/manmallard/mnemonic-calculator

import os
import random
import re
import sys
import time
import binascii
import hashlib
import multiprocessing

import hdwallet
from hdwallet.libs.ripemd160 import ripemd160
from mnemonic import Mnemonic
from bip_utils import Bip39SeedGenerator

DATABASE = r'database/11_13_2022/'
SPLIT_INPUT_FILE = 'input.txt'  # split=1: numbered mnemonics
SPLIT_OUTPUT_FILE = 'output.txt'  # split=1: matching numbered addresses

SUPPORTED_LANGUAGES = [
    'chinese_simplified', 'chinese_traditional', 'czech', 'english',
    'french', 'italian', 'japanese', 'korean', 'portuguese', 'spanish',
]

# BIP39 word count -> entropy "strength" in bits. Mnemonic.generate() only
# accepts one of these five values; every other word count is invalid BIP39.
WORDCOUNT_TO_STRENGTH = {12: 128, 15: 160, 18: 192, 21: 224, 24: 256}

# Standard BIP derivation paths used by real-world wallets. Each entry is
# (path template, address type). The first receive address of account 0 is
# m/<purpose>'/0'/0'/0/0; address_count checks more indexes on each path.
DERIVATION_PATHS = {
    '44': ("m/44'/0'/0'/0/{}", 'p2pkh'),        # legacy, 1...
    '49': ("m/49'/0'/0'/0/{}", 'p2sh-p2wpkh'),  # wrapped SegWit, 3...
    '84': ("m/84'/0'/0'/0/{}", 'p2wpkh'),       # native SegWit, bc1q...
}

BASE58_ALPHABET = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
BASE58_INDEX = {char: i for i, char in enumerate(BASE58_ALPHABET)}

BECH32_CHARSET = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'
BECH32_INDEX = {char: i for i, char in enumerate(BECH32_CHARSET)}


def base58check_decode(address):
    """Decode a 25-byte Base58Check address into (version byte, hash160 hex).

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
    return payload[0], payload[1:].hex()


def base58check_to_hash160(address):
    """Unwrap a Base58Check P2PKH or P2SH address into its 20-byte hash (hex)."""
    decoded = base58check_decode(address)
    return decoded[1] if decoded else None


def hash160_to_base58check(hash160_hex, version=b'\x00'):
    """Wrap a hash160 (hex) into a Base58Check address (0x00 = 1..., 0x05 = 3...)."""
    payload = version + bytes.fromhex(hash160_hex)
    raw = payload + hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    num = int.from_bytes(raw, 'big')
    encoded = ''
    while num:
        num, rem = divmod(num, 58)
        encoded = BASE58_ALPHABET[rem] + encoded
    leading_zeros = len(raw) - len(raw.lstrip(b'\x00'))
    return '1' * leading_zeros + encoded


def _bech32_polymod(values):
    generator = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    chk = 1
    for value in values:
        top = chk >> 25
        chk = (chk & 0x1ffffff) << 5 ^ value
        for i in range(5):
            chk ^= generator[i] if ((top >> i) & 1) else 0
    return chk


def _bech32_hrp_expand(hrp):
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convertbits(data, frombits, tobits, pad):
    acc, bits, ret, maxv = 0, 0, [], (1 << tobits) - 1
    for value in data:
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append((acc >> bits) & maxv)
    if pad and bits:
        ret.append((acc << (tobits - bits)) & maxv)
    elif not pad and (bits >= frombits or ((acc << (tobits - bits)) & maxv)):
        return None
    return ret


def bech32_to_hash160(address, hrp='bc'):
    """Unwrap a native SegWit v0 P2WPKH address (bc1q..., 42 chars) into its hash160 hex.

    Returns None for anything else (P2WSH, Taproot, bad checksum).
    """
    address = address.lower()
    if not address.startswith(hrp + '1') or len(address) != 42:
        return None
    data = []
    for char in address[len(hrp) + 1:]:
        digit = BECH32_INDEX.get(char)
        if digit is None:
            return None
        data.append(digit)
    if _bech32_polymod(_bech32_hrp_expand(hrp) + data) != 1 or data[0] != 0:
        return None
    program = _convertbits(data[1:-6], 5, 8, False)
    if program is None or len(program) != 20:
        return None
    return bytes(program).hex()


def hash160_to_bech32(hash160_hex, hrp='bc'):
    """Wrap a hash160 (hex) into a native SegWit v0 P2WPKH address (bc1q...)."""
    data = [0] + _convertbits(bytes.fromhex(hash160_hex), 8, 5, True)
    polymod = _bech32_polymod(_bech32_hrp_expand(hrp) + data + [0] * 6) ^ 1
    checksum = [(polymod >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + '1' + ''.join(BECH32_CHARSET[d] for d in data + checksum)


def hash160(data):
    """RIPEMD160(SHA256(data)), using hdwallet's pure-Python RIPEMD160 (OpenSSL 3 may lack it)."""
    return ripemd160(hashlib.sha256(data).digest())


def wrap_address(value, address_type):
    """Turn an unwrapped hash (hex) back into the address string the database stores."""
    if address_type == 'p2pkh':
        return hash160_to_base58check(value, b'\x00')
    if address_type == 'p2sh-p2wpkh':
        return hash160_to_base58check(value, b'\x05')
    return hash160_to_bech32(value)


def database_entry_to_hash(address):
    """Unwrap a database address of a type this program generates, or return None."""
    if address.startswith('1') or address.startswith('3'):
        decoded = base58check_decode(address)
        if decoded and decoded[0] in (0x00, 0x05):
            return decoded[1]
        return None
    if address.startswith('bc1q'):
        return bech32_to_hash160(address)
    return None


def is_supported_address(address):
    """True for the address types this program generates: 1..., 3... and 42-char bc1q..."""
    return address.startswith(('1', '3')) or (address.startswith('bc1q') and len(address) == 42)


def generate_random_mnemonic(num_words=24, language='english'):
    """Generate a random mnemonic phrase with the requested word count/language."""
    if language == 'random':
        language = random.choice(SUPPORTED_LANGUAGES)
    if num_words not in WORDCOUNT_TO_STRENGTH:
        raise ValueError('wordcount must be one of %s' % sorted(WORDCOUNT_TO_STRENGTH))
    # The `mnemonic` package expects lowercase language names ('english').
    mnemo = Mnemonic(language)
    return mnemo.generate(WORDCOUNT_TO_STRENGTH[num_words])


def derive_addresses(mnemonic_phrase, paths=('44', '49', '84'), address_count=1, unwrapped=0):
    """Derive addresses from a mnemonic the way real BIP39 wallets do.

    Returns a list of dicts, one per (path, index), with keys:
      path, address_type, private_key, public_key, value
    value is the address string, or with unwrapped=1 the 20-byte hash (hex)
    the address encodes: the public key hash for 44'/84', the script hash for 49'.
    Public keys are compressed, as in every BIP39 wallet.
    """
    seed_bytes = Bip39SeedGenerator(mnemonic_phrase).Generate()
    seed_hex = binascii.hexlify(seed_bytes).decode('utf-8')
    wallet = hdwallet.HDWallet(symbol='BTC').from_seed(seed=seed_hex)

    results = []
    for purpose in paths:
        template, address_type = DERIVATION_PATHS[purpose]
        for index in range(address_count):
            path = template.format(index)
            wallet.clean_derivation()
            wallet.from_path(path)
            if unwrapped:
                pubkey_hash = wallet.hash()
                if address_type == 'p2sh-p2wpkh':
                    value = hash160(bytes.fromhex('0014' + pubkey_hash)).hex()
                else:
                    value = pubkey_hash
            elif address_type == 'p2pkh':
                value = wallet.p2pkh_address()
            elif address_type == 'p2sh-p2wpkh':
                value = wallet.p2wpkh_in_p2sh_address()
            else:
                value = wallet.p2wpkh_address()
            results.append({
                'path': path,
                'address_type': address_type,
                'private_key': wallet.private_key(),
                'public_key': wallet.public_key(),
                'value': value,
            })
    return results


def generate_primary_key_and_address(wordcount=24, coin='BTC', language='english',
                                     paths=('44', '49', '84'), address_count=1, unwrapped=0):
    """Generate a random mnemonic and derive its addresses. Returns (mnemonic, entries)."""
    if coin != 'BTC':
        # Only BTC derivation is wired up; fail loudly instead of silently
        # ignoring the coin= argument and returning a BTC address.
        raise ValueError("only coin='BTC' is currently supported")
    mnemonic_phrase = generate_random_mnemonic(wordcount, language)
    return mnemonic_phrase, derive_addresses(mnemonic_phrase, paths, address_count, unwrapped)


def timer():
    """Measure the time it takes to generate one mnemonic and its default addresses."""
    start = time.time()
    generate_primary_key_and_address()
    end = time.time()
    print("Time taken:", end - start)


def confirm_match(address):
    """Return True if the full address appears as a line in the database files."""
    for filename in os.listdir(DATABASE):
        with open(DATABASE + filename) as file:
            if any(line.strip() == address for line in file):
                return True
    return False


def database_lookup_key(address):
    """Normalize an address for exact comparison against a database entry.

    Base58Check addresses are case sensitive, so they are compared as-is.
    Bech32 addresses are case insensitive, so they are compared lowercased.
    """
    return address.lower() if address[:3].lower() == 'bc1' else address


def verify_keys(token):
    """Return the database entries a token from a verifyaddress file could match.

    A full address matches itself. A raw 20-byte hash160 (40 hex characters,
    as written with unwrapped=1) matches all three addresses it can encode:
    1... (p2pkh), 3... (p2sh-p2wpkh) and bc1q... (p2wpkh).
    Returns None if the token is not a supported address or a hash160.
    """
    if len(token) == 40 and re.fullmatch(r'[0-9a-fA-F]{40}', token):
        hash160_hex = token.lower()
        return [database_lookup_key(wrap_address(hash160_hex, address_type))
                for address_type in ('p2pkh', 'p2sh-p2wpkh', 'p2wpkh')]
    # Bech32 is case insensitive, so an uppercase BC1Q... address is valid.
    candidate = database_lookup_key(token)
    if is_supported_address(candidate) and database_entry_to_hash(candidate) is not None:
        return [candidate]
    return None


def load_verify_targets(path):
    """Read the addresses to verify out of a file, line by line.

    Every line is split on commas and whitespace, so a plain list of addresses,
    an addresses.txt line ("word1 ... word24, 1Addr, 3Addr, bc1qAddr") and a
    numbered output.txt line ("7: 1Addr, 3Addr") all work. Anything after a '#'
    is treated as a comment. Tokens that are not addresses or hash160s - the
    mnemonic words and line numbers - are skipped, except ones that look like
    an address but fail to decode, which are reported as invalid.

    Returns (targets, lookup, invalid):
      targets - the addresses found, deduplicated, in file order
      lookup  - database entry -> list of targets it would confirm
      invalid - address-shaped tokens that are malformed or unsupported
    """
    targets, lookup, invalid, seen = [], {}, [], set()
    with open(path) as file:
        for line in file:
            for token in re.split(r'[,\s]+', line.split('#', 1)[0].strip()):
                if not token or token in seen:
                    continue
                keys = verify_keys(token)
                if keys is None:
                    # Flag only tokens meant to be addresses (bad checksum,
                    # Taproot, altcoin...); mnemonic words are just skipped.
                    if len(token) > 25 and (token[0] in '13' or token[:3].lower() == 'bc1'):
                        seen.add(token)
                        invalid.append(token)
                    continue
                seen.add(token)
                targets.append(token)
                for key in keys:
                    lookup.setdefault(key, []).append(token)
    return targets, lookup, invalid


def verify_address_file(path):
    """Check every address in a file against the database, line by line.

    The database is streamed once rather than loaded into memory, so this works
    on the full address list regardless of its size. Prints one line per
    address and a summary. Returns the number of addresses found.
    """
    if not os.path.isfile(path):
        print('Invalid input. verifyaddress file not found:', path)
        sys.exit(-1)

    targets, lookup, invalid = load_verify_targets(path)
    for token in invalid:
        print('skipping unsupported or malformed address:', token)
    if not targets:
        print('No addresses to verify in', path)
        return 0

    print('verifying ' + str(len(targets)) + ' address(es) from ' + path +
          ' against ' + DATABASE + '...')
    found = {}
    for filename in sorted(os.listdir(DATABASE)):
        with open(DATABASE + filename) as file:
            for line in file:
                entry = line.strip()
                if not entry:
                    continue
                for token in lookup.get(database_lookup_key(entry), ()):
                    found.setdefault(token, (entry, filename))
        if len(found) == len(targets):
            break  # every address accounted for, no need to read the rest

    for token in targets:
        if token in found:
            entry, filename = found[token]
            extra = ' (as ' + entry + ')' if entry != token else ''
            print(token, '- FOUND in', filename + extra)
        else:
            print(token, '- not in database')
    print(str(len(found)) + ' of ' + str(len(targets)) + ' address(es) found')
    return len(found)


def main(database, args, lock, counter):
    """Worker loop: generate keys and check them against the database.

    lock is a single multiprocessing.Lock shared by every worker, so writes to
    addresses.txt, input.txt, output.txt and mnemonic.txt from different
    processes never interleave. counter is a shared multiprocessing.Value
    holding the last index written to input.txt/output.txt (split=1).
    """
    while True:
        passphrase, entries = generate_primary_key_and_address(
            args['wordcount'], args['coin'], args['language'],
            args['paths'], args['address_count'], args['unwrapped'])

        if args['verbose']:
            for entry in entries:
                print(entry['path'], entry['value'])

        if not args['nosave']:
            values = ', '.join(e['value'] for e in entries)
            with lock:
                if args['split']:
                    # Same index on both lines, so line N of input.txt matches
                    # line N of output.txt.
                    counter.value += 1
                    index = str(counter.value)
                    with open(SPLIT_INPUT_FILE, 'a') as file:
                        file.write(index + ': ' + passphrase + '\n')
                    with open(SPLIT_OUTPUT_FILE, 'a') as file:
                        file.write(index + ': ' + values + '\n')
                    size_file = SPLIT_OUTPUT_FILE
                else:
                    with open('addresses.txt', 'a') as file:
                        file.write(passphrase + ', ' + values + '\n')
                    size_file = 'addresses.txt'
                reached_max_size = (args['max_size'] > 0 and
                                    os.path.getsize(size_file) >= args['max_size'])

        for entry in entries:
            if entry['value'][-args['substring']:] not in database:
                continue
            # The database stores wrapped addresses, so wrap only for confirmation.
            full_address = (wrap_address(entry['value'], entry['address_type'])
                            if args['unwrapped'] else entry['value'])
            matched = confirm_match(full_address)
            # One print call per line, so output from parallel workers doesn't interleave.
            print('Potential match:', entry['path'], entry['value'],
                  '- Match!\n' if matched else '- no match')
            if matched:
                with lock:
                    with open('mnemonic.txt', 'a') as mnemonic_file:
                        mnemonic_file.write(
                            'mnemonic: ' + passphrase + '\n' +
                            'derivation path: ' + entry['path'] + '\n' +
                            'hex private key: ' + str(entry['private_key']) + '\n' +
                            'public key: ' + str(entry['public_key']) + '\n' +
                            'address: ' + full_address + '\n\n')

        # Checked last so the final mnemonic is still matched before stopping.
        if not args['nosave'] and reached_max_size:
            break


def print_help():
    """Print help information."""
    print('''mnemonic-calculator homepage: https://github.com/manmallard/mnemonic-calculator
mnemonic-calculator QA support: https://github.com/manmallard/mnemonic-calculator/issues

Speed test:
execute 'python3 mnemonic-calculator.py time=1', the output will be the time it takes to bruteforce a single address in seconds

Verify addresses from a file:
execute 'python3 mnemonic-calculator.py verifyaddress=myaddresses.txt' to read that file line by line and report, for each address in it, whether it appears in the database. Every line is split on commas and whitespace, so a plain list of addresses works, as do addresses.txt and output.txt produced by this program; mnemonic words and line numbers are ignored and anything after a '#' is a comment. 1..., 3... and bc1q... addresses are accepted, as are raw 40-character hash160s (unwrapped=1 output), which are checked against all three addresses they can encode. The database is streamed instead of loaded into memory, so this works on a database of any size. The program exits when it is done.

Quick start: run command 'python3 mnemonic-calculator.py'

By default this program runs with parameters:
python3 mnemonic-calculator.py verbose=0 substring=8 paths=44,49,84 address_count=1 unwrapped=0 nosave=0 split=0

verbose: must be 0 or 1. If 1, then every bitcoin address that gets bruteforced will be printed with its derivation path to the terminal. This has the potential to slow the program down. An input of 0 will not print anything to the terminal and the bruteforcing will work silently. By default verbose is 0.

substring: to make the program memory efficient, the entire bitcoin address is not loaded from the database. Only the last <substring> characters are loaded. This significantly reduces the amount of RAM required to run the program. if you still get memory errors then try making this number smaller, by default it is set to 8. This opens us up to getting false positives (empty addresses mistaken as funded) with a probability of roughly 1/(58^<substring>) for wrapped addresses or 1/(16^<substring>) for unwrapped hash160s, however it does NOT leave us vulnerable to false negatives (funded addresses being mistaken as empty) so this is an acceptable compromise. Range 1-40 when unwrapped=1, 1-26 when unwrapped=0.

cpu_count: number of cores to run concurrently. More cores = more resource usage but faster bruteforcing. Omit this parameter to run with the maximum number of cores

nosave: must be 0 or 1 (default 0). If 1, generated mnemonic/address pairs are NOT appended to addresses.txt - nothing is written to disk except mnemonic.txt, and only when a confirmed match occurs. max_size has no effect with nosave=1.

language: language to pick words from, default is english. Pass "random" to choose a random language every time a passphrase is generated. Other options: "chinese_simplified", "spanish", "portuguese", "korean", "italian", "japanese", "french", "czech", "chinese_traditional"

wordcount: mnemonic word count, one of 12, 15, 18, 21, 24 (default 24)

coin: only "BTC" is currently supported

max_size: stop once addresses.txt reaches this size. Plain bytes or a KB/MB/GB suffix, e.g. max_size=500MB. Default 0 = run forever.

paths: comma-separated BIP purposes to derive, default 44,49,84. 44 = m/44'/0'/0'/0/i (legacy 1...), 49 = m/49'/0'/0'/0/i (wrapped SegWit 3...), 84 = m/84'/0'/0'/0/i (native SegWit bc1q...). These are the paths real BIP39 wallets use.

address_count: number of receive addresses (i = 0 .. address_count-1) to check on each path, default 1. Higher values find more of a wallet's addresses but cost proportionally more time.

unwrapped: must be 0 or 1, default 0. If 0, normal addresses are written. If 1, the raw 20-byte hash (40 hex characters) each address encodes is written to addresses.txt instead, and the Base58Check/Bech32 wrapping step is skipped.

split: must be 0 or 1, default 0. If 1, instead of addresses.txt the program writes two numbered files: input.txt ("N: word1 word2 ...") and output.txt ("N: address1, address2, ..."). Line N of input.txt matches line N of output.txt. If input.txt already exists, numbering continues from its last index. With split=1, max_size applies to output.txt.

triedvalues: accepted for backwards compatibility but unused''')


def last_split_index():
    """Return the last index in input.txt, so a new split=1 run continues the numbering."""
    if not os.path.exists(SPLIT_INPUT_FILE):
        return 0
    last = 0
    with open(SPLIT_INPUT_FILE) as file:
        for line in file:
            head, sep, _ = line.partition(':')
            if sep and head.strip().isdigit():
                last = int(head)
    return last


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
        'split': 0,  # 1 = write numbered input.txt/output.txt instead of addresses.txt
        'paths': ('44', '49', '84'),  # BIP purposes to derive
        'address_count': 1,  # receive addresses checked per path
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
        elif command == 'verifyaddress':
            if not value:
                print('Invalid input. verifyaddress must be a file path, e.g. verifyaddress=myaddresses.txt')
                sys.exit(-1)
            verify_address_file(value)
            sys.exit(0)
        elif command == 'cpu_count':
            cpu_count = int(value)
            if 0 < cpu_count <= multiprocessing.cpu_count():
                args['cpu_count'] = cpu_count
            else:
                print('Invalid input. cpu_count must be greater than 0 and less than or equal to', multiprocessing.cpu_count())
                sys.exit(-1)
        elif command in ('verbose', 'unwrapped', 'nosave', 'split'):
            args[command] = parse_flag(command, value)
        elif command == 'substring':
            args['substring'] = int(value)
        elif command == 'paths':
            paths = tuple(p.strip().rstrip("'") for p in value.split(',') if p.strip())
            if paths and all(p in DERIVATION_PATHS for p in paths):
                args['paths'] = tuple(dict.fromkeys(paths))
            else:
                print('Invalid input. paths must be a comma-separated list of:', ', '.join(DERIVATION_PATHS))
                sys.exit(-1)
        elif command == 'address_count':
            address_count = int(value)
            if address_count > 0:
                args['address_count'] = address_count
            else:
                print('Invalid input. address_count must be greater than 0')
                sys.exit(-1)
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

    # A hash160 is 40 hex characters; base58 addresses are at most 34 (substring capped at 26).
    max_substring = 40 if args['unwrapped'] else 26
    if not 0 < args['substring'] <= max_substring:
        print('Invalid input. substring must be between 1 and', max_substring)
        sys.exit(-1)

    if args['split'] and args['nosave']:
        print('Invalid input. split=1 and nosave=1 cannot be used together')
        sys.exit(-1)

    print('reading database files...')
    database = set()
    for filename in os.listdir(DATABASE):
        with open(DATABASE + filename) as file:
            for address in file:
                address = address.strip()
                if not is_supported_address(address):
                    continue
                if args['unwrapped']:
                    # Unwrap once at load time so workers never have to wrap.
                    address = database_entry_to_hash(address)
                    if address is None:
                        continue
                database.add(address[-args['substring']:])
    print('DONE')

    print('database size: ' + str(len(database)))
    print('processes spawned: ' + str(args['cpu_count']))

    lock = multiprocessing.Lock()
    counter = multiprocessing.Value('Q', last_split_index() if args['split'] else 0, lock=False)
    if args['split']:
        print('writing ' + SPLIT_INPUT_FILE + ' and ' + SPLIT_OUTPUT_FILE +
              ', starting at index ' + str(counter.value + 1))
    for cpu in range(args['cpu_count']):
        multiprocessing.Process(target=main, args=(database, args, lock, counter)).start()
