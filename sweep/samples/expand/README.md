# The expansion's matcher, by hand

A hand check of the line matcher `sweep --mode expand` runs (`../../sweep.md`, *The
expansion*), on an invented lyric and an invented transcript: no music, no hearing log,
no library. The lyric is `lyric.txt`, a verse and a chorus written once. The transcript,
`transcript.txt`, is what whisper might hear of it sung: the verse, the chorus with one
word misheard (`weeds` for `reeds`), a `la la la`, the chorus again, then `hush now`
looped four times.

Run it from the project's root folder (the one holding `sweep/`), with the interpreter
that holds the project's dependencies:

```bash
python -c 'import sys; sys.path.insert(0, "sweep"); import sweep, sweep_expand_text as e; t = open(sys.argv[1], encoding="utf-8").read().splitlines(); x = e.expand_text(t, open(sys.argv[2], encoding="utf-8").read()); print(f"copies: {x.copies}"); print("\n".join(x.lines))' sweep/samples/expand/lyric.txt sweep/samples/expand/transcript.txt
```

It prints:

```text
copies: 2
[Verse 1]
the lantern swings above the door
and every moth knows where it goes
hush now

[Chorus]
row the little boat to morning
past the reeds and the sleeping cranes
row the little boat to morning
past the reeds and the sleeping cranes
```

The lines after `copies: 2` are `expanded.txt`, byte for byte. The chorus's two lines were
heard twice, so each is copied once, after the chorus. The misheard `weeds` still
matches its line, at well over the `0.75` the expansion takes. `hush now` is two words,
under the four a line needs to be matched, so its loop copies nothing, and neither the
`[Chorus]` header nor `la la la` is touched. `tests/test_sweep_expand_text.py` runs the
matcher on these files and fails when its output stops being `expanded.txt`.
