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

The program continuously generates random BIP39 mnemonic phrases (12, 15, 18, 21 or 24 words; 24 by default) in a configurable language. Each mnemonic is passed through `bip_utils.Bip39SeedGenerator` to derive a seed, which is then fed into `hdwallet` to derive keys.

Unlike a naive generator that hashes the seed's root key, this program derives addresses the way real BIP39 wallets do: from the standard derivation paths. For each mnemonic it derives, by default, the first receive address of account 0 on all three common path types, using **compressed** public keys (the only kind BIP39 wallets use):

| `paths` value | Path | Address type |
| --- | --- | --- |
| `44` | `m/44'/0'/0'/0/i` | legacy P2PKH, `1...` |
| `49` | `m/49'/0'/0'/0/i` | wrapped SegWit P2SH-P2WPKH, `3...` |
| `84` | `m/84'/0'/0'/0/i` | native SegWit P2WPKH, `bc1q...` |

`address_count` controls how many receive indexes (`i = 0, 1, …`) are checked on each path. These are the paths and address types that a mnemonic restored into Electrum, Ledger, Trezor, etc. would actually produce, so a hit corresponds to a real wallet.

By default (`unwrapped=0`) the full encoded address is used. With `unwrapped=1` the program skips the Base58Check/Bech32 wrapping step and works directly with the raw 20-byte **hash** (40 hex characters) each address encodes — the public key hash for `44'`/`84'`, the script hash for `49'`. Nothing is lost, and it saves an encoding step per generated key.

A pre-calculated offline database of funded Bitcoin addresses is included in this project. At startup only addresses of the types this program generates (`1...`, `3...` and native-SegWit `bc1q...`) are loaded; other types, such as Taproot `bc1p...`, are skipped. In unwrapped mode each loaded address is decoded back to its hash once, at load time. Only the last `substring` characters of each entry are kept in memory.

For each derived address, the last `substring` characters are compared against the in-memory set. On a hit, the value is wrapped back into a full address (if unwrapped) and checked for an exact match in the database files. Confirmed matches — mnemonic, derivation path, private key, public key and address — are written to `mnemonic.txt`.

Every generated mnemonic, together with all of its derived addresses, is appended to `addresses.txt` (see `max_size` to cap its size, or `nosave=1` to turn this off).

The program uses `multiprocessing.Process()` to run one worker per CPU core. All workers share a single `multiprocessing.Lock`, so writes to `addresses.txt` and `mnemonic.txt` from different processes never interleave.

# Database FAQ

Visit <a href="/database/">/database</a> for information about the offline address database.

# Updating The Database

```
python3 update_database.py
```

Finds the latest funded-address list on addresses.loyce.club (plain `.txt.gz` or `address<TAB>balance` `.tsv.gz`), downloads it, writes it to `database/<MM_DD_YYYY>/` split into files of at most 17.5 MB, and points the `DATABASE` line in `mnemonic-calculator.py` at the new folder. Only `1...`, `3...` and `bc1q...` addresses are kept, because the calculator ignores other types. Older database folders are left in place. Optional arguments: `url=<.txt.gz URL>`, `chunk_mb=<n>` (under 50) and `all=1` to keep every address type.

# Parameters

All parameters are passed as `key=value` pairs.

**help**: `python3 mnemonic-calculator.py help=1`  
Prints a short explanation of the parameters, then exits.

**time**: `python3 mnemonic-calculator.py time=1`  
Generates one mnemonic and its default addresses, prints how long it took, then exits. Used for speed testing.

**verifyaddress**: path to a file (no default)  
`python3 mnemonic-calculator.py verifyaddress=myaddresses.txt`  
Reads that file line by line and reports, for each address in it, whether it appears in the database, then exits. No mnemonics are generated and nothing is written to disk.

Every line is split on commas and whitespace, so a plain list of addresses works, as do the `addresses.txt` and `output.txt` files this program writes — mnemonic words and `N:` line numbers are simply skipped. Anything after a `#` is a comment. Legacy `1...`, wrapped SegWit `3...` and native SegWit `bc1q...` addresses are accepted (uppercase bech32 too), as are raw 40-character hash160s from `unwrapped=1` output, which are checked against all three addresses they can encode. Addresses that look like an address but fail to decode — a bad checksum, or an unsupported type such as Taproot `bc1p...` — are reported as skipped. Duplicates are checked once.

The database is streamed file by file instead of being loaded into memory, and the scan stops as soon as every address is accounted for, so this runs in constant memory on a database of any size. A full pass over the included 1.6 GB database takes about a minute.

```
verifying 3 address(es) from myaddresses.txt against database/11_13_2022/...
1111111111111111111114oLvT2 - FOUND in database_aa
d74de95f65799793f16b91ed8a152110652d3ec0 - FOUND in database_bl (as 1LdRcdxfbSnmCYYNdeYpUnztiYzVfBEQeC)
bc1qc2whyls7mz7k9gy8dfx59urthsunz6l5t98zx5 - not in database
2 of 3 address(es) found
```

**verbose**: `0` or `1` (default `0`)  
When `1`, every derived Bitcoin address is printed to the terminal with its derivation path. May slow the program down. When `0`, runs silently.

**paths**: comma-separated list of `44`, `49`, `84` (default `44,49,84`)  
Which BIP derivation path types to derive and check: `44` → legacy `1...`, `49` → wrapped SegWit `3...`, `84` → native SegWit `bc1q...`. Each path listed is derived for every mnemonic, so fewer paths means proportionally faster generation.

**address_count**: integer (default `1`)  
How many receive addresses (indexes `0 … address_count-1`) to derive and check on each path. Higher values find more of a wallet's addresses but cost proportionally more time.

**unwrapped**: `0` or `1` (default `0`)  
When `0`, fully encoded addresses are used. When `1`, the raw 20-byte hash (40 hex characters) each address encodes is written to `addresses.txt` and compared against the database, skipping the Base58Check/Bech32 wrapping step.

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

**wordcount** values other than the five BIP39 lengths, an unknown `paths` entry, or `address_count` below 1 each print an error and exit.

**max_size**: size (default `0` = run forever)  
Stop once `addresses.txt` reaches this size. Accepts plain bytes or a `KB`/`MB`/`GB` suffix, e.g. `max_size=500MB`.

**nosave**: `0` or `1` (default `0`)  
When `1`, generated mnemonic/address pairs are **not** written to `addresses.txt`. Nothing is written to disk except `mnemonic.txt`, and only when a match is confirmed. `max_size` has no effect with `nosave=1`.

**split**: `0` or `1` (default `0`)  
When `1`, instead of `addresses.txt` the program writes two numbered files: `input.txt` with the mnemonics and `output.txt` with their addresses. Line `N` of `input.txt` matches line `N` of `output.txt`. If `input.txt` already exists, numbering continues from its last index. With `split=1`, `max_size` applies to `output.txt`. Cannot be combined with `nosave=1`.

**triedvalues**: accepted for backwards compatibility but unused.

Arguments must be in `key=value` form; anything else prints the help text and exits. Invalid values (for example `wordcount=13`, `coin=ETH` or `nosave=2`) print an error and exit.

Default run:
```
python3 mnemonic-calculator.py verbose=0 substring=8 paths=44,49,84 address_count=1 unwrapped=0 nosave=0 split=0 language=english wordcount=24 coin=BTC max_size=0
```

# Expected Output

Unless `nosave=1`, every generated mnemonic, followed by all of its derived addresses (default, `unwrapped=0`), is appended to `addresses.txt`:

```
word1 word2 ... word24, 1LegacyAddress..., 3WrappedSegWit..., bc1qnativesegwit...
```

With `unwrapped=1`, the raw hash each address encodes is written instead:

```
word1 word2 ... word24, d986ed01b7a22225a70edbf2ba7cfb63a15cb3aa, ...
```

With `split=1`, the same data is written to two numbered files instead:

`input.txt`
```
1: word1 word2 ... word24
2: word1 word2 ... word24
```

`output.txt`
```
1: 1LegacyAddress..., 3WrappedSegWit..., bc1qnativesegwit...
2: 1LegacyAddress..., 3WrappedSegWit..., bc1qnativesegwit...
```

If a funded address is confirmed, the following is appended to `mnemonic.txt` (the address is always written in its full encoded form):

```
mnemonic: word1 word2 ... word24
derivation path: m/44'/0'/0'/0/0
hex private key: <private key>
public key: <public key>
address: 1ExampleBitcoinAddress
```

# Machine-learning experiment (`train_byt5.py` / `predict_byt5.py`)

These scripts train a neural network (`google/byt5-small`, a byte-level T5) to
try to **predict a BIP39 mnemonic from its derived address**, using the
`input.txt` / `output.txt` pairs that `split=1` produces. `train_byt5.py`
fine-tunes the model; `predict_byt5.py` runs a trained model on new addresses.

> **This cannot work, by design, and the scripts are built to show you that
> honestly.** An address is `Bech32(RIPEMD160(SHA256(secp256k1(BIP32(PBKDF2(mnemonic))))))` —
> a chain of one-way functions where flipping one input bit changes about half
> the output bits. There is no gradient from address back to mnemonic for a
> model to learn, so accuracy on addresses it did not train on stays at chance
> (≈ 1 / 2048 per word). Recovering the mnemonic would mean inverting SHA-256
> and the elliptic-curve discrete log. The experiment is interesting to *run*
> and watch fail; it is not a key-recovery tool.

See **[RUNBOOK.md](/RUNBOOK.md)** for full end-to-end setup, including the
Windows + NVIDIA notes (Python version, CUDA PyTorch install order, Pascal GPUs
and `--no-bf16`).

## Dependencies

On top of this project's `requirements.txt`:
```
pip install "transformers>=4.40" datasets accelerate sentencepiece torch
```
A CUDA GPU is strongly recommended; the script falls back to CPU (slowly) and
auto-selects fp32 when the GPU has no bf16 (e.g. Pascal cards like the P6000).

## Workflow

1. Generate paired data: `python3 mnemonic-calculator.py split=1`
2. Train: `python3 train_byt5.py --input input.txt --output output.txt --calc mnemonic-calculator.py`
3. Predict: `python3 predict_byt5.py --model byt5-addr2mnemonic "bc1q..."`

Full flag reference for either script: `python3 train_byt5.py --help` /
`python3 predict_byt5.py --help`.

## `train_byt5.py` — key parameters

| Flag | Default | Meaning |
| --- | --- | --- |
| `--input` / `--output` | `input.txt` / `output.txt` | the `split=1` pair files (mnemonics / addresses) |
| `--calc` | `mnemonic-calculator.py` | path to this script; its `derive_addresses()` powers the verification |
| `--use` | `44,49,84` | which address(es) feed the model: path labels (`84`) or 1-based positions (`3`). `--use 84` = `bc1q…` only |
| `--paths` | `44,49,84` | the purposes the data was generated with, in column order |
| `--address_count` / `--unwrapped` | `1` / `0` | must match the generator settings used for the data |
| `--max_steps` | `1000000` | total steps (streamed data has no epochs) |
| `--batch` | `16` | per-device batch size |
| `--bf16` / `--no-bf16` | on | precision; use `--no-bf16` (fp32) on Pascal GPUs and CPU, never fp16 |
| `--resume` | off | continue from `out_dir`, seeking to the saved byte offset (no re-read) |
| `--test_size` | `5000` | first N pairs held out, never trained on |
| `--probe_n` | `128` | control set of *training* pairs checked each eval (see below) |
| `--verify_n` | `256` | held-out predictions derivation-checked per eval |
| `--out_dir` | `byt5-addr2mnemonic` | model, checkpoints and `data_offset.json` land here |

The data files are **streamed** line by line, so they can be arbitrarily large
(hundreds of GB). Progress is saved as a byte offset in `out_dir/data_offset.json`,
so `--resume` seeks straight back to where it stopped.

## Reading the evaluation output

Every `--eval_steps` the trainer prints metrics for two sets — `eval_heldout_*`
(unseen addresses) and `eval_train_*` (the `--probe_n` pairs it *is* training on):

| Metric | Meaning |
| --- | --- |
| `derive_match` | fraction of predictions that actually **re-derive the target address** (the real score) |
| `valid_bip39` | fraction that are even valid BIP39 mnemonics (right words + checksum) |
| `word_acc` | per-word-position accuracy (chance ≈ 0.0005) |
| `exact_match` | fraction where the whole phrase matches character-for-character |

What you are looking for:
- `eval_train_derive_match` **lifts off zero** as the model memorises the probe
  pairs → the pipeline and the derivation check work.
- `eval_heldout_derive_match` **stays at zero** → the model cannot recover
  mnemonics for unseen addresses. That gap is the expected, correct result.
- If `eval_train_derive_match` *also* stays at zero, suspect a misconfigured
  check (wrong `--paths` / `--use` / `--address_count`), not a hard task.

Training stops early only if `eval_heldout_derive_match` reaches `--target_match`
(any real hit); on a cryptographic mapping it never does, so runs go to
`--max_steps`.

## `predict_byt5.py` — key parameters

| Flag | Default | Meaning |
| --- | --- | --- |
| `query` (positional) | — | one address, or `"addr1, addr2, ..."` as an `output.txt` line reads |
| `--model` | `byt5-addr2mnemonic` | the trained model directory |
| `--file` | — | read one query per line from this file (also accepts stdin) |
| `--num_return` | `1` | guesses per query (beam search when > 1) |
| `--max_new_tokens` | `320` | max output bytes; raise for multi-byte languages |

Query with the **same address type you trained on**: if you trained with
`--use 84`, give it `bc1q…` addresses. To check a guess, run its mnemonic back
through `mnemonic-calculator.py` and confirm it derives the same address.
