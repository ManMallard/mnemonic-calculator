# byt5 address → mnemonic: setup & run (Windows + Quadro P6000)

A record of the exact steps that work on this machine. Run everything in a
**normal (non-admin) PowerShell**, from `K:\mnemonicalc`.

Layout assumed:
```
K:\mnemonicalc\
    train_byt5.py
    predict_byt5.py
    mnemonic-calculator\
        mnemonic-calculator.py
        input.txt       (mnemonics, "N: word1 ... word24")
        output.txt      (addresses, "N: addr44, addr49, addr84")
```

## Environment facts that matter here
- **Use Python 3.11** (`py -3.11`). Not 3.14 — PyTorch has no CUDA wheels for it,
  so 3.14 only ever gets a CPU torch.
- **The P6000 is a Pascal card: no real bf16.** Train in **fp32** (`--no-bf16`).
  Newer torch may report "bf16 supported: True" but it's emulated and slow — ignore it.
- **No venv on `K:`.** `K:` is a NAS share (`\\192.168.1.74\media`); venv creation
  fails there with Access Denied. Install into the global 3.11, or a venv on `C:`.
- **Install order is critical** (see step 2): install the CUDA torch LAST, or
  `accelerate`/`transformers` will drag in a CPU torch and overwrite it.

## 1. Python packages (one time)
Install everything EXCEPT the final CUDA torch first:
```powershell
py -3.11 -m pip install "transformers>=4.40" datasets accelerate sentencepiece mnemonic bip_utils "hdwallet>=2.2.1,<3"
```
Now install the CUDA torch LAST so nothing overwrites it:
```powershell
py -3.11 -m pip install --force-reinstall torch --index-url https://download.pytorch.org/whl/cu124
```
Verify the GPU is visible — you want `True` and a CUDA version:
```powershell
py -3.11 -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.version.cuda)"
```
If it says `False None`, torch can't see the card. Re-run the CUDA install line
(try `cu126` or `cu128` in the URL if `cu124` has no matching wheel), and make
sure you're checking with `py -3.11`, not `python`.

> If you ever reinstall transformers/accelerate later, reinstall the CUDA torch
> again afterward (the install-order rule).

## 2. Generate training data
From inside the repo folder, run the generator with `split=1`. Let it build up
pairs, then stop with Ctrl-C.
```powershell
cd K:\mnemonicalc\mnemonic-calculator
py -3.11 mnemonic-calculator.py split=1 paths=44,49,84 address_count=1 wordcount=24
cd K:\mnemonicalc
```
Each `output.txt` line holds three addresses in path order: `addr44, addr49, addr84`.

## 3. Train (sanity run first)
A short run to confirm the whole pipeline works before committing to a big one:
```powershell
py -3.11 train_byt5.py `
  --input .\mnemonic-calculator\input.txt `
  --output .\mnemonic-calculator\output.txt `
  --calc .\mnemonic-calculator\mnemonic-calculator.py `
  --max_steps 2000 --batch 8 --eval_steps 500 --save_steps 500 `
  --probe_n 32 --use 84 --no-bf16
```
Key flags:
- `--use 84` — feed the model only the `bc1q…` (native SegWit) address. Use
  `44` / `49` / `84`, or positions `1` / `2` / `3`, comma-separated for several.
- `--calc …` — path to `mnemonic-calculator.py`; the trainer imports its
  `derive_addresses()` for the verification step. Required because it's in a subfolder.
- `--no-bf16` — fp32 on the P6000.
- `--out_dir C:\mnemonic-out` — (optional) save the model locally instead of to
  the NAS; faster checkpoint writes.
- `--resume` — continue an interrupted run; it seeks to the saved byte offset
  in `data_offset.json`, no re-reading from the top.

First startup line should read: `GPU: Quadro P6000  bf16 supported: True/False`.
If it says "No CUDA GPU detected", you're on the wrong interpreter or CPU torch.

## 4. What to look for in the output
At each eval (500/1000/1500/2000) you get metrics for two sets, `eval_train_*`
(32 pairs it IS trained on) and `eval_heldout_*` (5000 it never sees):

| metric | meaning | expectation |
| --- | --- | --- |
| `derive_match` | predictions that actually re-derive the target address | **the headline** |
| `valid_bip39` | predictions that are valid BIP39 at all | rises (learns format) |
| `word_acc` | per-word-position accuracy | chance ≈ 0.0005 |
| `exact_match` | whole string identical | — |

**The result you're reading for:**
- `eval_train_derive_match` lifts **off zero** → pipeline + derivation check work.
- `eval_heldout_derive_match` stays **at zero** → the model cannot recover
  mnemonics for unseen addresses. This is the expected, correct outcome.

Failure mode to catch: if `eval_train_derive_match` ALSO stays 0 the whole run,
suspect the check itself (wrong `--paths`/`--use`, encoding) rather than "the
task is just hard." The train probe exists so a flat held-out zero is trustworthy.

## 5. Use a trained model
The model is saved in `--out_dir` (default `byt5-addr2mnemonic\`). Query it with
the SAME address type you trained on (`--use 84` → give it a `bc1q…` address):
```powershell
py -3.11 predict_byt5.py --model byt5-addr2mnemonic "bc1qexampleaddress..."
```
Options: `--file queries.txt` (one per line), `--num_return 5` (several guesses
per address via beam search). To confirm a guess, feed the predicted mnemonic
back through `mnemonic-calculator.py` and check it derives the same address.

## Why held-out accuracy stays at zero
address = Bech32( RIPEMD160( SHA256( secp256k1( BIP32( PBKDF2(mnemonic) )))))

Every stage is one-way and avalanches (one input bit flips ~half the output
bits), so the training pairs carry no gradient signal from address back to
mnemonic. More data or a bigger model doesn't change this; recovering the
mnemonic from the address would mean inverting SHA-256 / the EC discrete log.
The model learns to emit well-formed BIP39 phrases (`valid_bip39` climbs) that
are the wrong ones (`derive_match` = 0). That gap is the honest finding.
