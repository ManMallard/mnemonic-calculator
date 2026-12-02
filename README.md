# mnemonic-calculator

A Bitcoin wallet address generator that brute forces random wallet addresses based on the BIP39 Mnemonic wordset.

# Dependencies

<a href="https://www.python.org/downloads/">Python 3.9</a> or higher (tested on Python 3.13)

Python modules listed in <a href="/requirements.txt">requirements.txt</a>:
- `hdwallet` (pinned to `>=2.2.1,<3`) — HD wallet key and address derivation. The script uses the hdwallet 2.x API; hdwallet 3.x has a different API, and its `coincurve<21` dependency fails to build on Python 3.13+.
- `mnemonic` — BIP39 mnemonic phrase generation
- `bip_utils` — BIP39 seed generation

# Installation

```
git clone https://github.com/ManMallard/mnemonic-calculator.git mnemonicalc
```
```
cd mnemonicalc && pip install -r requirements.txt
```

# Quick Start

```
python3 mnemonic-calculator.py
```

# How It Works

The program continuously generates random BIP39 mnemonic phrases (12, 15, 18, 21 or 24 words; 24 by default) in a configurable language. Each mnemonic is passed through `bip_utils.Bip39SeedGenerator` to derive a seed, which is then fed into `hdwallet` to derive the wallet's key pair.

By default (`unwrapped=1`) the program skips the Base58Check wrapping step and works directly with the raw **hash160** of the public key (20 bytes, 40 hex characters). This is the value a P2PKH address encodes, so nothing is lost, and it saves an encoding step per generated key. With `unwrapped=0` the normal `1...` P2PKH address is used instead.

A pre-calculated offline database of funded Bitcoin addresses is included in this project. At startup the `1...` (P2PKH) addresses are loaded; in unwrapped mode each one is decoded back to its hash160 once, at load time, and addresses with an invalid checksum are skipped. Only the last `substring` characters of each entry are kept in memory.

For each generated key, the last `substring` characters are compared against the in-memory set. On a hit, the value is wrapped back into a full address (if unwrapped) and checked for an exact match in the database files. Confirmed matches — mnemonic, private key, public key and address — are written to `mnemonic.txt`.

Every generated mnemonic/address pair is appended to `addresses.txt` (see `max_size` to cap its size, or `nosave=1` to turn this off).

The program uses `multiprocessing.Process()` to run one worker per CPU core. All workers share a single `multiprocessing.Lock`, so writes to `addresses.txt` and `mnemonic.txt` from different processes never interleave.

# Database FAQ

Visit <a href="/database/">/database</a> for information about the offline address database.

# Parameters

All parameters are passed as `key=value` pairs.

**help**: `python3 mnemonic-calculator.py help=1`  
Prints a short explanation of the parameters, then exits.

**time**: `python3 mnemonic-calculator.py time=1`  
Generates a single address, prints how long it took, then exits. Used for speed testing.

**verbose**: `0` or `1` (default `0`)  
When `1`, every generated Bitcoin address is printed to the terminal. May slow the program down. When `0`, runs silently.

**unwrapped**: `0` or `1` (default `1`)  
When `1`, the raw hash160 (40 hex characters) is written to `addresses.txt` and compared against the database, skipping Base58Check encoding. When `0`, standard `1...` P2PKH addresses are used.

**substring**: integer, 1–40 when `unwrapped=1`, 1–26 when `unwrapped=0` (default `8`)  
Only the last `<substring>` characters of each database entry are kept in memory, reducing RAM usage. Smaller values use less memory but produce more false positives (each is re-checked against the full database files, so they cost time, not correctness). The false-negative rate is unaffected.

**cpu_count**: integer (default: all available cores)  
Number of parallel processes. More cores = faster generation but higher resource usage.

**wordcount**: `12`, `15`, `18`, `21` or `24` (default `24`)  
Number of words in each generated mnemonic. Other values are rejected because they are not valid BIP39 lengths.

**language**: string (default `english`)  
BIP39 wordlist language. Pass `random` to pick a random language for every mnemonic. Options: `english`, `spanish`, `french`, `italian`, `portuguese`, `czech`, `japanese`, `korean`, `chinese_simplified`, `chinese_traditional`.

**coin**: string (default `BTC`)  
Target coin symbol. Only `BTC` is supported; any other value is rejected.

**max_size**: size (default `0` = run forever)  
Stop once `addresses.txt` reaches this size. Accepts plain bytes or a `KB`/`MB`/`GB` suffix, e.g. `max_size=500MB`.

**nosave**: `0` or `1` (default `0`)  
When `1`, generated mnemonic/address pairs are **not** written to `addresses.txt`. Nothing is written to disk except `mnemonic.txt`, and only when a match is confirmed. `max_size` has no effect with `nosave=1`.

**triedvalues**: accepted for backwards compatibility but unused.

Arguments must be in `key=value` form; anything else prints the help text and exits. Invalid values (for example `wordcount=13`, `coin=ETH` or `nosave=2`) print an error and exit.

Default run:
```
python3 mnemonic-calculator.py verbose=0 substring=8 unwrapped=1 nosave=0 language=english wordcount=24 coin=BTC max_size=0
```

# Expected Output

Unless `nosave=1`, every generated mnemonic and its hash160 (default, `unwrapped=1`) is appended to `addresses.txt`:

```
word1 word2 word3 ... word24, 62e907b15cbf27d5425399ebf6f0fb50ebb88f18
```

With `unwrapped=0`, the standard address is written instead:

```
word1 word2 word3 ... word24, 1ExampleBitcoinAddress
```

If a funded address is confirmed, the following is appended to `mnemonic.txt` (the address is always written in its wrapped `1...` form):

```
mnemonic: word1 word2 ... word24
hex private key: <private key>
public key: <public key>
address: 1ExampleBitcoinAddress
```
