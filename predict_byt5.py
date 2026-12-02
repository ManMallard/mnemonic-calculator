"""Use a trained byt5-addr2mnemonic model: address(es) -> predicted mnemonic.

  # single address on the command line
  python3 predict_byt5.py --model byt5-addr2mnemonic "1BvBMSEY..."

  # the exact string a split=1 output.txt line holds (comma-separated addresses)
  python3 predict_byt5.py --model byt5-addr2mnemonic "1Addr..., 3Addr..., bc1q..."

  # many at once, one query per line of a file
  python3 predict_byt5.py --model byt5-addr2mnemonic --file queries.txt
"""
import argparse
import sys

import torch
from transformers import AutoTokenizer, ByT5Tokenizer, T5ForConditionalGeneration


def main():
    p = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description='Run a trained byt5-addr2mnemonic model: address(es) -> predicted mnemonic. '
                    'Feed the SAME address type(s) the model was trained on with --use.',
        epilog='examples:\n'
               '  python predict_byt5.py --model byt5-addr2mnemonic "bc1qexample..."\n'
               '  python predict_byt5.py --file queries.txt --num_return 5\n'
               '  type queries.txt | python predict_byt5.py        # stdin, one query per line\n',
    )
    p.add_argument('query', nargs='*',
                  help='one address, or "addr1, addr2, ..." exactly as an output.txt line reads. '
                       'Omit to read queries from --file or stdin')
    p.add_argument('--model', default='byt5-addr2mnemonic',
                  help='path to the trained model directory (train_byt5.py --out_dir)')
    p.add_argument('--file',
                  help='read one query per line from this file instead of the command line')
    p.add_argument('--max_new_tokens', type=int, default=320,
                  help='max output bytes (ByT5 = 1 token/byte); raise for multi-byte languages')
    p.add_argument('--num_return', type=int, default=1,
                  help='how many guesses to print per query (beam search when >1)')
    args = p.parse_args()

    # Load the fine-tuned model + its tokenizer, move to GPU if one is present.
    # ByT5 is byte-level (no vocab file), so some transformers versions choke
    # trying to build a "fast" tokenizer from the saved folder. Fall back to a
    # fresh ByT5 byte tokenizer, which is identical to the one used in training.
    try:
        tok = AutoTokenizer.from_pretrained(args.model, use_fast=False)
    except Exception as e:
        print(f'(loading tokenizer from {args.model} failed: {e}\n'
              f' -> using the default ByT5 byte tokenizer, which is identical)')
        tok = ByT5Tokenizer()
    model = T5ForConditionalGeneration.from_pretrained(args.model)
    model.eval()
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    model.to(device)

    def clean(line):
        """Strip a leading 'N: ' index if present, so output.txt / output_84.txt
        lines (e.g. '123: bc1q...') can be fed directly. The model was trained on
        the bare address(es), not the number."""
        line = line.strip()
        head, sep, rest = line.partition(':')
        if sep and head.strip().isdigit():
            return rest.strip()
        return line

    # Three input sources, in priority order: --file, then command-line args,
    # then stdin (so you can pipe a file in). All are "one query per line".
    if args.file:
        with open(args.file, encoding='utf-8') as f:
            queries = [clean(ln) for ln in f if ln.strip()]
    elif args.query:
        queries = [clean(' '.join(args.query))]
    else:
        queries = [clean(ln) for ln in sys.stdin if ln.strip()]

    for q in queries:
        # Greedy/beam decode the mnemonic for this address. do_sample=False keeps
        # it deterministic; num_beams>1 explores alternatives for --num_return.
        ids = tok(q, return_tensors='pt', truncation=True, max_length=256).input_ids.to(device)
        with torch.no_grad():
            out = model.generate(
                ids,
                max_new_tokens=args.max_new_tokens,
                num_beams=max(args.num_return, 1),
                num_return_sequences=args.num_return,
                do_sample=False,
            )
        guesses = tok.batch_decode(out, skip_special_tokens=True)
        print(f'INPUT : {q}')
        for i, g in enumerate(guesses, 1):
            tag = f'  GUESS {i}' if args.num_return > 1 else '  OUTPUT'
            print(f'{tag}: {g}')
        print()


if __name__ == '__main__':
    main()
