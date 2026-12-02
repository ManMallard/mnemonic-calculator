"""Fine-tune google/byt5-small to map address(es) -> mnemonic,
using the numbered input.txt / output.txt written by mnemonic-calculator.py split=1.

Streams both files line by line, so they can be any size (hundreds of GB) -
nothing is loaded into RAM except the small held-out test set. Training
progress is recorded as a byte offset into each file, so --resume seeks
straight to where it left off instead of re-reading from the top.

  pip install "transformers>=4.40" datasets accelerate sentencepiece torch
  python3 train_byt5.py --input input.txt --output output.txt --max_steps 1000000
"""
import argparse
import importlib.util
import inspect
import json
import os

import numpy as np
import torch
from datasets import Dataset, IterableDataset
from transformers import (AutoTokenizer, DataCollatorForSeq2Seq,
                          Seq2SeqTrainer, Seq2SeqTrainingArguments,
                          T5ForConditionalGeneration, TrainerCallback)


def load_derive_addresses(calc_path):
    """Import derive_addresses() from mnemonic-calculator.py (hyphen in the name
    blocks a normal import). The module has a __main__ guard, so importing it
    does not start the brute-forcer."""
    spec = importlib.util.spec_from_file_location('mnemonic_calculator', calc_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.derive_addresses


def derived_set(derive_addresses, mnemonic, paths, address_count, unwrapped):
    """The set of address strings a mnemonic derives, or None if it is not valid BIP39."""
    try:
        entries = derive_addresses(mnemonic, paths=paths,
                                   address_count=address_count, unwrapped=unwrapped)
    except Exception:
        return None  # wrong checksum, off-wordlist words, etc.
    return {e['value'] for e in entries}


class StopWhenCorrect(TrainerCallback):
    """Stop training as soon as held-out predictions actually derive the target
    address at or above `target`. On a cryptographic mapping this never fires,
    which is the honest result; it exists so a real hit would halt the run."""
    def __init__(self, target):
        self.target = target

    def on_evaluate(self, args, state, control, metrics=None, **kwargs):
        # Only the held-out set counts. A hit on the train probe just means the
        # model memorized data it was trained on, which proves nothing.
        hit = metrics and metrics.get('eval_heldout_derive_match', 0.0) >= self.target
        if hit:
            print(f"\n*** heldout derive_match {metrics['eval_heldout_derive_match']:.4f} "
                  f">= {self.target}: a prediction reproduced an UNSEEN target address. Stopping. ***")
            control.should_training_stop = True
        return control


def parse(line):
    """Parse 'N: text' -> (int N, text). Returns (None, None) for a blank or
    corrupt line (e.g. a half-written line from an interrupted generator)."""
    idx, sep, text = line.partition(':')
    if not sep:
        return None, None
    try:
        return int(idx), text.strip()
    except ValueError:
        return None, None


def resolve_use(use, paths, address_count):
    """Turn --use (e.g. "84" or "1,3" or "44,84") into the column indices to keep
    from an output.txt line and the path labels they correspond to.

    An output.txt line lists addresses path-major: for each path in --paths, one
    per receive index. A path label (44/49/84) selects every index of that path;
    a position (1-based) selects that single column.
    """
    columns = [(pi, p) for p in paths for pi in range(address_count)]  # len == addresses per line
    cols, labels = [], []
    for tok_ in (t.strip() for t in use.split(',') if t.strip()):
        if tok_ in paths:                       # path label -> all its indexes
            picked = [i for i, (_, p) in enumerate(columns) if p == tok_]
            cols += picked
            labels.append(tok_)
        elif tok_.isdigit() and 1 <= int(tok_) <= len(columns):  # 1-based position
            i = int(tok_) - 1
            cols.append(i)
            labels.append(columns[i][1])
        else:
            raise SystemExit(f'--use: {tok_!r} is not a path in {paths} nor a position 1..{len(columns)}')
    # de-dup, keep original left-to-right order
    cols = sorted(dict.fromkeys(cols))
    labels = list(dict.fromkeys(labels))
    return cols, tuple(labels)


def select_columns(addr_line, cols):
    """Keep only the chosen comma-separated addresses from one output.txt line."""
    parts = [a.strip() for a in addr_line.split(',')]
    return ', '.join(parts[i] for i in cols if i < len(parts))


def read_pairs(fi, fo):
    """Yield (address_line, mnemonic, off_i, off_o) for each aligned pair.

    Uses readline() (not `for line in f`) so the byte offsets stay accurate -
    file iteration buffers ahead and breaks tell().

    Both files label every line with its index ("N: ..."). If they drift out of
    sync - e.g. the generator was interrupted mid-write and one file is missing
    a line - we realign by advancing whichever file is behind, skipping the
    orphaned line instead of crashing. Corrupt/half-written lines are skipped too.
    """
    li = fi.readline()
    lo = fo.readline()
    while li and lo:
        ni, mnemonic = parse(li)
        no, addresses = parse(lo)
        if ni is None:            # bad mnemonic line -> drop it
            li = fi.readline()
            continue
        if no is None:            # bad address line -> drop it
            lo = fo.readline()
            continue
        if ni == no:
            yield addresses, mnemonic, fi.tell(), fo.tell()
            li = fi.readline()
            lo = fo.readline()
        elif ni < no:             # input is behind: its output is missing, skip it
            _warn_realign(ni, no)
            li = fi.readline()
        else:                     # output is behind: its input is missing, skip it
            _warn_realign(ni, no)
            lo = fo.readline()


def _warn_realign(ni, no):
    """Warn on the first few realignments, then go quiet so a badly offset file
    doesn't flood the log."""
    _warn_realign.n = getattr(_warn_realign, 'n', 0) + 1
    if _warn_realign.n <= 20:
        print(f'WARN: data out of sync (input {ni} / output {no}); realigning '
              f'[{_warn_realign.n}]')
    elif _warn_realign.n == 21:
        print('WARN: further realignment messages suppressed.')


def write_offsets(path, off_i, off_o):
    """Atomically record the current byte offsets so a crash never leaves a half-written file."""
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump({'off_i': off_i, 'off_o': off_o}, f)
    os.replace(tmp, path)


def main():
    p = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,  # show defaults in --help
        description='Fine-tune byt5-small to predict a BIP39 mnemonic from its '
                    'derived address(es). Reads the numbered input.txt/output.txt '
                    'written by mnemonic-calculator.py split=1.',
        epilog='examples:\n'
               '  # quick sanity run on a GPU without bf16 (e.g. Quadro P6000)\n'
               '  python train_byt5.py --input input.txt --output output.txt \\\n'
               '      --calc mnemonic-calculator.py --use 84 --no-bf16 \\\n'
               '      --max_steps 2000 --eval_steps 500 --save_steps 500 --probe_n 32\n\n'
               '  # long run, resume after an interruption\n'
               '  python train_byt5.py --max_steps 1000000 --resume\n',
    )

    # --- Data files (produced by: mnemonic-calculator.py split=1) ---
    g = p.add_argument_group('data')
    g.add_argument('--input', default='input.txt',
                  help='numbered mnemonics file ("N: word1 ... word24"); the TARGET')
    g.add_argument('--output', default='output.txt',
                  help='numbered addresses file ("N: addr44, addr49, addr84"); the SOURCE')
    g.add_argument('--test_size', type=int, default=5000,
                  help='first N pairs are held out as the never-trained test set')

    # --- Model / optimisation ---
    g = p.add_argument_group('model & training')
    g.add_argument('--model', default='google/byt5-small',
                  help='HF model id to fine-tune (byte-level T5; no tokenizer vocab to clash)')
    g.add_argument('--out_dir', default='byt5-addr2mnemonic',
                  help='where the model, checkpoints and data_offset.json are written')
    g.add_argument('--max_steps', type=int, default=1_000_000,
                  help='total optimisation steps (a streamed dataset has no epochs)')
    g.add_argument('--batch', type=int, default=16,
                  help='per-device batch size; raise it if the GPU has spare memory')
    g.add_argument('--lr', type=float, default=3e-4, help='learning rate')
    g.add_argument('--eval_steps', type=int, default=20000,
                  help='run evaluation (incl. the derivation check) every N steps')
    g.add_argument('--save_steps', type=int, default=20000, help='save a checkpoint every N steps')
    # ByT5 is 1 token per UTF-8 byte (+EOS). Defaults fit paths=44,49,84,
    # address_count=1, 24 English words with margin. Raise for more addresses
    # per line or multi-byte (CJK) languages; the script checks the test set and
    # tells you the exact minimum if these are too small.
    g.add_argument('--src_len', type=int, default=256,
                  help='max input bytes (address side); raised need is reported at startup')
    g.add_argument('--tgt_len', type=int, default=320,
                  help='max target bytes (mnemonic side); also the generation length at eval')

    # --- Precision (GPU-dependent) ---
    g = p.add_argument_group('precision')
    # --bf16 needs Ampere (RTX 30xx / A100) or newer. --no-bf16 trains in fp32,
    # correct for Pascal (Quadro P6000, GTX 10xx) and CPU. Never fp16 with T5 -
    # it overflows and goes NaN. The script also auto-downgrades to fp32 if the
    # hardware can't do bf16, so this flag is mostly an explicit override.
    g.add_argument('--bf16', action=argparse.BooleanOptionalAction, default=True,
                  help='use bf16 (default); pass --no-bf16 for fp32 on Pascal GPUs / CPU')

    # --- Resume (streamed data: we track a byte offset, not a sample count) ---
    g = p.add_argument_group('resume')
    g.add_argument('--resume', action='store_true',
                  help='continue from out_dir: restore model/optimiser AND seek the '
                       'data files to the saved byte offset instead of re-reading')
    g.add_argument('--offset_every', type=int, default=2000,
                  help='persist the data byte offset every N pairs (atomic write)')

    # --- End-to-end verification: re-derive addresses from each predicted
    #     mnemonic and check they match. Must mirror how the data was generated. ---
    g = p.add_argument_group('verification')
    g.add_argument('--calc', default='mnemonic-calculator.py',
                  help='path to mnemonic-calculator.py; its derive_addresses() is imported')
    g.add_argument('--paths', default='44,49,84',
                  help='BIP purposes the data was generated with, in output.txt column order')
    g.add_argument('--use', default='44,49,84',
                  help='which address(es) feed the model: path labels (e.g. 84) or '
                       '1-based column positions (e.g. 3), comma-separated. --use 84 = bc1q only')
    g.add_argument('--address_count', type=int, default=1,
                  help='receive indexes per path in the data (matches the generator)')
    g.add_argument('--unwrapped', type=int, default=0,
                  help='0 = full addresses; 1 = raw hash160 hex (matches generator unwrapped=)')
    g.add_argument('--verify_n', type=int, default=256,
                  help='held-out predictions to derivation-check per eval (deriving is slow)')
    g.add_argument('--probe_n', type=int, default=128,
                  help='control set of TRAINING pairs checked alongside held-out; its '
                       'derive_match should rise as the model memorises, proving the check works')
    g.add_argument('--target_match', type=float, default=1e-9,
                  help='stop early once held-out derive_match reaches this (any real hit); '
                       'on a cryptographic mapping it never does')
    args = p.parse_args()
    paths = tuple(x.strip() for x in args.paths.split(',') if x.strip())
    derive_addresses = load_derive_addresses(args.calc)

    # Decide precision from the hardware instead of crashing:
    #  - no CUDA GPU            -> CPU, fp32
    #  - GPU without bf16 (e.g. Pascal: Quadro P6000, GTX 10xx) -> GPU, fp32
    #  - GPU with bf16 (Ampere+) -> GPU, bf16 if requested
    has_gpu = torch.cuda.is_available()
    bf16_ok = has_gpu and torch.cuda.is_bf16_supported()
    if has_gpu:
        print(f'GPU: {torch.cuda.get_device_name(0)}  bf16 supported: {bf16_ok}')
    else:
        print('No CUDA GPU detected -> training on CPU (slow).')
    if args.bf16 and not bf16_ok:
        where = 'this GPU' if has_gpu else 'CPU'
        print(f'WARNING: {where} does not support bf16; falling back to fp32. '
              f'(Do not use fp16 with T5 - it is unstable.)')
        args.bf16 = False
    use_cols, use_labels = resolve_use(args.use, paths, args.address_count)
    print(f'feeding the model columns {[c + 1 for c in use_cols]} '
          f'(paths {use_labels}) out of {len(paths) * args.address_count} per line')

    offset_path = os.path.join(args.out_dir, 'data_offset.json')
    os.makedirs(args.out_dir, exist_ok=True)

    tok = AutoTokenizer.from_pretrained(args.model)
    model = T5ForConditionalGeneration.from_pretrained(args.model)

    def encode(src, tgt):
        src = select_columns(src, use_cols)  # keep only the chosen address(es)
        enc = tok(src, max_length=args.src_len, truncation=True)
        enc['labels'] = tok(text_target=tgt, max_length=args.tgt_len,
                            truncation=True)['input_ids']
        return enc

    # --- Held-out test set: the first test_size pairs, never trained on. ---
    # Reading them also gives us the byte offset where training data begins.
    with open(args.input, encoding='utf-8') as fi, open(args.output, encoding='utf-8') as fo:
        test, train_start = [], (fi.tell(), fo.tell())
        for src, tgt, off_i, off_o in read_pairs(fi, fo):
            test.append((src, tgt))
            train_start = (off_i, off_o)
            if len(test) >= args.test_size:
                break
    longest_src = max(len(s.encode()) for s, _ in test) + 1
    longest_tgt = max(len(t.encode()) for _, t in test) + 1
    print(f'test pairs: {len(test)}  longest source: {longest_src} B  longest target: {longest_tgt} B')
    if longest_src > args.src_len or longest_tgt > args.tgt_len:
        raise SystemExit(f'Raise --src_len to >= {longest_src} and --tgt_len to >= {longest_tgt}')
    test_ds = Dataset.from_list([encode(s, t) for s, t in test])

    # --- Train probe: the first probe_n pairs that ARE trained on (right after
    #     the test set). Evaluated each time, as a control: if the pipeline is
    #     sound, its derive_match climbs as the model memorizes these. ---
    probe = []
    with open(args.input, encoding='utf-8') as fi, open(args.output, encoding='utf-8') as fo:
        fi.seek(train_start[0])
        fo.seek(train_start[1])
        for src, tgt, _, _ in read_pairs(fi, fo):
            probe.append((src, tgt))
            if len(probe) >= args.probe_n:
                break
    probe_ds = Dataset.from_list([encode(s, t) for s, t in probe])
    print(f'train probe pairs: {len(probe)}')

    # --- Where does the training stream start? ---
    if args.resume and os.path.exists(offset_path):
        with open(offset_path) as f:
            saved = json.load(f)
        start_i, start_o = saved['off_i'], saved['off_o']
        print(f'resuming: seeking input.txt to byte {start_i:,}, output.txt to byte {start_o:,}')
    else:
        start_i, start_o = train_start  # just past the test set

    # --- Training stream: open, seek to the resume point, read lazily, and
    #     persist the offset every offset_every pairs. ---
    def train_gen():
        fi = open(args.input, encoding='utf-8')
        fo = open(args.output, encoding='utf-8')
        fi.seek(start_i)
        fo.seek(start_o)
        try:
            n = 0
            for src, tgt, off_i, off_o in read_pairs(fi, fo):
                yield encode(src, tgt)
                n += 1
                if n % args.offset_every == 0:
                    write_offsets(offset_path, off_i, off_o)
        finally:
            fi.close()
            fo.close()

    train_ds = IterableDataset.from_generator(train_gen)

    def compute_metrics(eval_pred):
        preds, labels = eval_pred
        preds = np.where(preds != -100, preds, tok.pad_token_id)
        labels = np.where(labels != -100, labels, tok.pad_token_id)
        pred_txt = tok.batch_decode(preds, skip_special_tokens=True)
        gold_txt = tok.batch_decode(labels, skip_special_tokens=True)
        exact = np.mean([a.strip() == b.strip() for a, b in zip(pred_txt, gold_txt)])
        # Per-position word accuracy. Chance is ~1/2048 (~0.05%).
        word_hits, word_total = 0, 0
        for a, b in zip(pred_txt, gold_txt):
            aw, bw = a.split(), b.split()
            word_total += len(bw)
            word_hits += sum(x == y for x, y in zip(aw, bw))
        # The real test: does the predicted mnemonic derive the same address(es)
        # as the true mnemonic? This is what "got it right" actually means.
        checked = derive_hits = valid_bip39 = 0
        for pred, gold in zip(pred_txt[:args.verify_n], gold_txt[:args.verify_n]):
            # Derive only the path(s) actually fed to the model, so "match" means
            # the prediction reproduces exactly the address(es) given as input.
            target = derived_set(derive_addresses, gold.strip(), use_labels,
                                 args.address_count, args.unwrapped)
            if target is None:
                continue  # gold should always be valid; skip if decode hiccups
            checked += 1
            got = derived_set(derive_addresses, pred.strip(), use_labels,
                              args.address_count, args.unwrapped)
            if got is not None:
                valid_bip39 += 1
                if got == target:
                    derive_hits += 1
        return {
            'exact_match': exact,
            'word_acc': word_hits / max(word_total, 1),
            'derive_match': derive_hits / max(checked, 1),   # fraction that reproduce the address
            'valid_bip39': valid_bip39 / max(checked, 1),     # fraction that are even valid mnemonics
        }

    training_args = Seq2SeqTrainingArguments(
        output_dir=args.out_dir,
        max_steps=args.max_steps,          # required for a streamed dataset
        per_device_train_batch_size=args.batch,
        per_device_eval_batch_size=args.batch,
        learning_rate=args.lr,
        lr_scheduler_type='constant_with_warmup',
        warmup_steps=2000,
        eval_strategy='steps',
        eval_steps=args.eval_steps,
        save_strategy='steps',
        save_steps=args.save_steps,
        save_total_limit=3,
        logging_steps=200,
        predict_with_generate=True,
        generation_max_length=args.tgt_len,
        bf16=args.bf16,  # --no-bf16 for pre-Ampere GPUs / CPU; don't use fp16 with T5
        use_cpu=not has_gpu,  # auto: train on CPU when no CUDA GPU is present
        dataloader_num_workers=0,  # >0 would make each worker re-read the same file
        ignore_data_skip=True,     # our byte-offset seek handles the skip, not the Trainer
        report_to='none',
    )

    trainer_kwargs = dict(
        model=model,
        args=training_args,
        train_dataset=train_ds,
        # dict -> metrics are prefixed eval_heldout_* and eval_train_*
        eval_dataset={'heldout': test_ds, 'train': probe_ds},
        data_collator=DataCollatorForSeq2Seq(tok, model=model),
        compute_metrics=compute_metrics,
        callbacks=[StopWhenCorrect(args.target_match)],
    )
    # transformers renamed tokenizer= to processing_class= (removed in 5.x);
    # pass whichever this installed version accepts.
    if 'processing_class' in inspect.signature(Seq2SeqTrainer.__init__).parameters:
        trainer_kwargs['processing_class'] = tok
    else:
        trainer_kwargs['tokenizer'] = tok
    trainer = Seq2SeqTrainer(**trainer_kwargs)
    trainer.train(resume_from_checkpoint=True if args.resume else None)
    trainer.save_model(args.out_dir)
    tok.save_pretrained(args.out_dir)
    print(trainer.evaluate())


if __name__ == '__main__':
    main()
