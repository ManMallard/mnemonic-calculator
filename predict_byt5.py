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
from transformers import AutoTokenizer, T5ForConditionalGeneration


def main():
    p = argparse.ArgumentParser()
    p.add_argument('query', nargs='*', help='address, or "addr1, addr2, ..." as in output.txt')
    p.add_argument('--model', default='byt5-addr2mnemonic')
    p.add_argument('--file', help='read one query per line from this file instead')
    p.add_argument('--max_new_tokens', type=int, default=320)  # bytes; raise for CJK languages
    p.add_argument('--num_return', type=int, default=1, help='guesses per query (uses beam search)')
    args = p.parse_args()

    tok = AutoTokenizer.from_pretrained(args.model)
    model = T5ForConditionalGeneration.from_pretrained(args.model)
    model.eval()
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    model.to(device)

    if args.file:
        with open(args.file, encoding='utf-8') as f:
            queries = [ln.strip() for ln in f if ln.strip()]
    elif args.query:
        queries = [' '.join(args.query)]
    else:
        queries = [ln.strip() for ln in sys.stdin if ln.strip()]

    for q in queries:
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
