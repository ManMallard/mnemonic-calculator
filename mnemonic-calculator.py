# mnemonic phrase address creator
# made by manmallard
# https://github.com/manmallard/mnemonic-calculator

import os
import random
import sys
import time
import binascii
import multiprocessing

from mnemonic import Mnemonic
from bip_utils import Bip39SeedGenerator
from hdwallet import HDWallet
from hdwallet.cryptocurrencies import Bitcoin
from hdwallet.hds import BIP32HD
from hdwallet.seeds import BIP39Seed

DATABASE = r'database/11_13_2022/'

SUPPORTED_LANGUAGES = [
    'chinese_simplified', 'chinese_traditional', 'czech', 'english',
    'french', 'italian', 'japanese', 'korean', 'portuguese', 'spanish',
]

# BIP39 word count -> entropy "strength" in bits. Mnemonic.generate() only
# accepts one of these five values; every other word count is invalid BIP39.
WORDCOUNT_TO_STRENGTH = {12: 128, 15: 160, 18: 192, 21: 224, 24: 256}


def generate_random_mnemonic(num_words=24, language='english'):
    """Generate a random mnemonic phrase with the requested word count/language."""
    if language == 'random':
        language = random.choice(SUPPORTED_LANGUAGES)
    if num_words not in WORDCOUNT_TO_STRENGTH:
        raise ValueError('wordcount must be one of %s' % sorted(WORDCOUNT_TO_STRENGTH))
    # NOTE: the `mnemonic` package expects lowercase language names
    # ('english', not 'ENGLISH') - the old .upper() call raised
    # "Language not detected" on every single call.
    mnemo = Mnemonic(language)
    strength = WORDCOUNT_TO_STRENGTH[num_words]
    return mnemo.generate(strength)


def generate_primary_key_and_address(wordcount=24, coin='BTC', verbose=0, language='english'):
    """Generate a mnemonic phrase plus its derived private key, public key and address."""
    if coin != 'BTC':
        # Only BTC derivation is actually wired up below; fail loudly instead
        # of silently ignoring the coin= argument and returning a BTC address.
        raise ValueError("only coin='BTC' is currently supported")

    mnemonic_phrase = generate_random_mnemonic(wordcount, language)
    seed_bytes = Bip39SeedGenerator(mnemonic_phrase).Generate()
    seed_hex = binascii.hexlify(seed_bytes).decode('utf-8')

    wallet = HDWallet(
        cryptocurrency=Bitcoin,
        hd=BIP32HD,
        network=Bitcoin.NETWORKS.MAINNET,
        public_key_type='uncompressed',
    )
    wallet.from_seed(seed=BIP39Seed(seed_hex))

    private_key = wallet.private_key()
    public_key = wallet.public_key()
    address = wallet.address()

    return mnemonic_phrase, private_key, public_key, address


def timer():
    """Measure the time it takes to generate a primary key and address."""
    start = time.time()
    generate_primary_key_and_address()
    end = time.time()
    print("Time taken:", end - start)


def main(database, args, lock):
    """Main function for generating addresses."""
    while True:
        passphrase, private_key, public_key, address = generate_primary_key_and_address(
            args['wordcount'], args['coin'], args['verbose'], args['language']
        )

        if args['verbose']:
            print(address)

        if not args['nosave']:
            with lock:
                with open('addresses.txt', 'a') as file:
                    file.write(passphrase + ', ' + address + '\n')

            if args['max_size'] > 0 and os.path.getsize('addresses.txt') >= args['max_size']:
                break

        if address.startswith('1') and address[-args['substring']:] in database:
            print('Potential match:', address)
            for filename in os.listdir(DATABASE):
                with open(DATABASE + filename) as file:
                    if any(line.strip() == address for line in file):
                        print('Match!\n')
                        with lock:
                            with open('mnemonic.txt', 'a') as mnemonic_file:
                                mnemonic_file.write(
                                    'mnemonic phrase: ' + passphrase + '\n' +
                                    'private key: ' + str(private_key) + '\n' +
                                    'public key: ' + str(public_key) + '\n' +
                                    'address: ' + str(address) + '\n\n'
                                )
                        break


def print_help():
    """Print help information."""
    print('''Plutus homepage: https://github.com/manmallard/mnemonic-calculator
mnemonic-calculator QA support: https://github.com/manmallard/mnemonic-calculator/issues

Speed test:
execute 'python3 mnemonic-calculator.py time=1', the output will be the time it takes to bruteforce a single address in seconds

Quick start: run command 'python3 mnemonic-calculator.py'

By default this program runs with parameters:
python3 mnemonic-calculator.py verbose=0 substring=8

verbose: must be 0 or 1. If 1, then every bitcoin address that gets bruteforced will be printed to the terminal. This has the potential to slow the program down. An input of 0 will not print anything to the terminal and the bruteforcing will work silently. By default verbose is 0.

substring: to make the program memory efficient, the entire bitcoin address is not loaded from the database. Only the last <substring> characters are loaded. This significantly reduces the amount of RAM required to run the program. if you still get memory errors then try making this number smaller, by default it is set to 8. This opens us up to getting false positives (empty addresses mistaken as funded) with a probability of 1/(16^<substring>), however it does NOT leave us vulnerable to false negatives (funded addresses being mistaken as empty) so this is an acceptable compromise.

cpu_count: number of cores to run concurrently. More cores = more resource usage but faster bruteforcing. Omit this parameter to run with the maximum number of cores

nosave: must be 0 or 1 (default 0). If 1, generated mnemonic/address pairs are NOT appended to addresses.txt at all - nothing is written to disk except mnemonic.txt, and only when a confirmed match against the database occurs. Use this to run without accumulating any output file.

language: language to pick words from, default is english. Pass "random" to choose a random language every time a passphrase is generated. Other options: "chinese_simplified", "spanish", "portuguese", "korean", "italian", "japanese", "french", "czech", "chinese_traditional"

wordcount: specify mnemonic word count, one of 12, 15, 18, 21, 24 (default 24)

coin: only "BTC" is currently supported ''')


if __name__ == '__main__':
    args = {
        'verbose': 0,
        'substring': 8,
        'cpu_count': multiprocessing.cpu_count(),
        'language': 'english',
        'wordcount': 24,
        'coin': 'BTC',
        'max_size': 0,  # 0 = run forever; otherwise max addresses.txt size in bytes
        'nosave': False,
    }

    for arg in sys.argv[1:]:
        if '=' not in arg:
            print('Invalid argument:', arg, '(expected key=value)')
            print_help()
            sys.exit(-1)
        command, _, value = arg.partition('=')

        if command == 'help':
            print_help()
        elif command == 'time':
            timer()
        elif command == 'cpu_count':
            cpu_count = int(value)
            if 0 < cpu_count <= multiprocessing.cpu_count():
                args['cpu_count'] = cpu_count
            else:
                print('Invalid input. cpu_count must be greater than 0 and less than or equal to', multiprocessing.cpu_count())
                sys.exit(-1)
        elif command == 'verbose':
            verbose = int(value)
            if verbose in [0, 1]:
                args['verbose'] = verbose
            else:
                print('Invalid input. verbose must be 0 (false) or 1 (true)')
                sys.exit(-1)
        elif command == 'nosave':
            nosave = int(value)
            if nosave in [0, 1]:
                args['nosave'] = bool(nosave)
            else:
                print('Invalid input. nosave must be 0 (false) or 1 (true)')
                sys.exit(-1)
        elif command == 'substring':
            substring = int(value)
            if 0 < substring < 27:
                args['substring'] = substring
            else:
                print('Invalid input. substring must be greater than 0 and less than 27')
                sys.exit(-1)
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
            args['coin'] = value.upper()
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

    print('reading database files...')
    database = set()
    for filename in os.listdir(DATABASE):
        with open(DATABASE + filename) as file:
            for address in file:
                address = address.strip()
                if address.startswith('1'):
                    database.add(address[-args['substring']:])
    print('DONE')

    print('database size: ' + str(len(database)))
    print('processes spawned: ' + str(args['cpu_count']))

    lock = multiprocessing.Lock()
    for cpu in range(args['cpu_count']):
        multiprocessing.Process(target=main, args=(database, args, lock)).start()
