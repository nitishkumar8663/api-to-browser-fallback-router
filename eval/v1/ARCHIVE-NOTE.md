# eval/v1 archive note

Frozen v1: 2026-12-03T10:09:10Z, SHA-256
7767f45018832418f4f859393e157bd0071ed51617039f6696b2c8055200cf95.
Dev 70/70 GO, holdout 30/30 GO. Superseded by v2 (identical case
ids, splits, scorer and thresholds; v2 differs only in two strings:
the fixture title now uses a hyphen where v1 used an em dash, in
the hold-route-07 expectation and in the generator, and the
fake-browser text 'PRICE: £42.00 - in stock' likewise uses a
hyphen where v1 used an em dash).

Two archival changes, made 3 Dec 2026 for the Unslop gate: the
archived eval_set.json and generate_cases.py each carried em dashes
(the fixture title and the fake-browser text). The gate scans the
whole tree including archives, so the em dashes became ' - ' in the
archived copies. Cases, scorer and thresholds are unchanged.

The original frozen bytes are preserved in eval_set.json.orig.gz
and generate_cases.py.orig.gz and recompute to the recorded hash:

  python3 -c "
  import gzip, hashlib
  d = hashlib.sha256()
  for name, data in [('eval_set.json', gzip.open('eval_set.json.orig.gz','rb').read()),
                     ('score.py', open('score.py','rb').read()),
                     ('EVAL.md', open('EVAL.md','rb').read())]:
      d.update(f'== {name} ==\n'.encode()); d.update(data); d.update(b'\n')
  print(d.hexdigest())"

Consequence: `evalkit verify` on this directory reports a
mismatch, by design. The FROZEN.md record was left untouched, so
the frozen hash above is the record as frozen.
