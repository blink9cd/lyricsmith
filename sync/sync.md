# sync.py

Times a track's untimed lyrics against its own audio, offline, into a labeled `.lrc`. Many
tracks end an album run with untimed lyrics only, because several providers give no timing.
This tool takes the words already in the track's `.txt`, separates the vocals with htdemucs,
checks that those words are sung there by transcribing the vocals with whisper.cpp, scores
them with torchaudio's English wav2vec2 model, and force-aligns the whole text in one pass,
so each line gets the start of its own first letter. A long instrumental break, found
from the vocal stem's level against the rest of the band, is closed to every letter and the
text aligned again. Every `.lrc` it writes opens with
two label lines naming the tool and both models, so a machine-timed file is never mistaken for
a hand-made or provider one, and `--overwrite` re-times only the files the tool wrote itself.

It works on English only: another language comes out low-confidence and gets no file.

**Why the words are checked first.** Forced alignment scores how well the given text fits
where it placed it, never whether that text is sung at all: over a loud mix it finds a
plausible path for any words, so another song's lyrics, as a provider serving each page
shifted by one track gives, were timed with confidence. So each track's vocal stem is
transcribed with whisper.cpp before anything is aligned. A text the check finds not sung
is `not sung: left untimed` and gets no file; a track with too few word pairs heard to judge
is timed as before, and listed `little heard` (*The sung check* below).

`--mode hear` runs that check alone, on texts that are already timed as well as on
untimed ones, and writes no `.lrc`: each verdict goes to a hearing log instead
(*Hearing without timing* below).

## Prerequisites

1. **The sync install**, into the interpreter that runs lyricsmith:
   `pip install -r requirements-sync.txt`, from this folder. It pins PyTorch, torchaudio,
   demucs and everything they pull in, each exactly. The stack is pinned there rather than
   among lyricsmith's dependencies, so installing the other tools never pulls PyTorch in.
2. **ffmpeg** on `PATH` (`brew install ffmpeg`), which decodes each track.
3. **The three models, once:** `python sync.py --mode fetch-models`.
4. **whisper.cpp's `whisper-cli`** on `PATH` (`brew install whisper.cpp`), found as the
   transcribe tool finds it and made absolute, and **the transcribe tool's turbo and VAD
   models**, fetched once with `lyricsmith transcribe --mode fetch-models`
   (`../transcribe/transcribe.md`) into that tool's model folder, the one this tool's own
   `sync` folder sits in. `--whisper-model-dir` reads them from elsewhere. A run reads
   the VAD model and one whisper model, the turbo unless `--whisper-model` names full
   large-v3, and checks just those against the transcribe tool's manifest, by size and
   digest, before any track is touched. Large-v3 is not in that default fetch: a hearing
   that names it and finds it absent fails its setup check naming
   `lyricsmith transcribe --mode fetch-models --model-dir <folder> --whisper-model
   ggml-large-v3.bin`. That check hashes the whisper model on every
   run, about 1.6 GB for the turbo and 3.1 GB for large-v3, which takes a few seconds.

`fetch-models` downloads into a `sync` folder inside lyricsmith's per-user model folder,
derived at run time:

| Platform | Model folder |
| --- | --- |
| macOS | `$HOME/Library/Application Support/lyricsmith/models/sync` |
| Windows | `%LOCALAPPDATA%\lyricsmith\models\sync` |
| Linux and the rest | `${XDG_DATA_HOME:-$HOME/.local/share}/lyricsmith/models/sync` |

`--model-dir` moves it, and `--help` prints the live value. The three files, the wav2vec2
weights from download.pytorch.org and htdemucs's bag file and weights from Hugging Face, are
pinned by name, size and SHA-256 in the manifest in `src/sy_models.py`, the one place those
values are written; read them there. The two Hugging Face addresses name one commit, never a
branch, so they cannot start serving other weights.

The download is the transcribe tool's: each file is streamed into a temporary partial beside
its target, hashed and size-bounded on the way in, and renamed into place only when its digest
matches; a file already present with the right digest is reported `present`. A run never
downloads: it checks every model's size and digest before touching a track, and a missing or
mismatched one is exit `2`, naming `--mode fetch-models`.

## Options

| Option | Modes | Default | Meaning |
| --- | --- | --- | --- |
| `--mode` | all | `run` | `run`, `hear` or `fetch-models` |
| `--path` | run, hear | required there | one track, or a folder walked recursively; made absolute against the working folder |
| `--extensions` | run, hear | `mp3` | comma-separated, matched case-insensitively; each must be one ffmpeg may open with an audio demuxer (below), so `lrc`, `txt` and any other name are refused |
| `--embed` | run | off | after timing, run `lyricsmith album --offline` on each album that gained or changed a `.lrc` |
| `--changed-list` | run | none | append each embedded track's path to this file, as `album --changed-list` writes it; needs `--embed` |
| `--overwrite` | run | off | re-time a track whose `.lrc` this tool wrote |
| `--word-times` | run | off | also write each timed track's word times, a start and an end for every word, to a `.ttml` beside its `.lrc`, and add one to each track timed before that has none, whoever timed it. *Word times* below |
| `--progress-lines` | run | off | also print `track <n> of <total>` to stdout, flushed at once, after each finished track's rows; for a program reading stdout through a pipe, such as the Dock app. *Output and progress* below |
| `--record` | run | off | also keep the run's own per-track record, `.lyricsmith/sync/<run id>/record.json` in the `--path` folder, and name it first on stdout as `record: <folder>/`; for the Dock app's pane. A dry run, and a run that found no track and no unreadable folder, keep none; a run whose tracks are all skipped keeps one. *The run's record* below |
| `--by-hand-list` | run, hear | none | a list file: each low-confidence or not-sung track, each flagged first line and each written track too little heard to check is added as its track ends, and a listed low-confidence or not-sung track is skipped, `--overwrite` or not; remove a track's row to time it again. A low-confidence row does not stop `--word-times` adding words to a track whose `.lrc` someone else has timed since. Under `--word-times`, a track that got no word times, and would get none next time, is added too; its row stops only adding them, never a timing. A hearing lists each text not sung. Made absolute against the working folder; *The by-hand list* below |
| `--heard-dir` | run, hear | none | a folder keeping what `whisper-cli` heard of each track found not sung, so a track with a record whose text has changed, or whose row was removed, is judged again without hearing it again, and album can replace the text. Needs `--by-hand-list`; made absolute against the working folder; a name holding anything but a folder is a setup error. *The transcript store* below |
| `--dry-run` | run, hear | off | print the setup check and each track's planned action; time or hear nothing |
| `--model-dir` | all | lyricsmith's model folder, then `sync` | where `fetch-models` writes and a run reads; made absolute against the working folder |
| `--whisper-model-dir` | run, hear | lyricsmith's model folder, the transcribe tool's | where a run reads the whisper models that hear each track's vocals; made absolute against the working folder |
| `--whisper-cli` | run, hear | found on `PATH` | the `whisper-cli` executable; made absolute against the working folder |
| `--hearing-log` | hear | required there | the folder each hearing's verdict is logged in, made absolute against the working folder; *Hearing without timing* below |
| `--kinds` | hear | `provider-timed` | comma-separated, the kinds of text heard: any of `provider-timed`, `machine-timed` and `untimed` |
| `--tracks-from` | hear | every track the walk finds | a list file, one absolute track path a line as album's changed list writes it, naming the only tracks under `--path` heard |
| `--whisper-model` | hear | `ggml-large-v3-turbo.bin` | the whisper model that hears: the turbo, or full large-v3, `ggml-large-v3.bin`, fetched only when named (*The second model*); any but the turbo takes neither `--heard-dir` nor `--by-hand-list` |

The walk is the transcribe tool's: it skips every file and folder whose name starts with `.`,
does not follow a symlinked folder, and takes a `--path` naming one file as named. Each name
it finds is judged as that tool judges it, before any sidecar is read: a symlink the walk
found is `skip: linked`, whatever it points at, as the album tool skips a linked MP3, and
claims no `.lrc`; a FIFO, socket or device, or a name that cannot be read, is `ERROR audio`,
never opened, since ffmpeg would wait on a FIFO for its whole bound. A `--path` naming a link
is the operator's choice, so it is followed. Only a name that is a track decides whether
`--path` is a library for `--embed`, so a link or FIFO planted deep in one album leaves it one
album.

ffmpeg opens a track only with the audio demuxer its extension needs, by
`-format_whitelist`, whatever the track's bytes claim: probed freely, a file holding an
ffconcat or HLS playlist under a track's name would open the files that playlist names. The
extensions `--extensions` takes, and the demuxer each needs, are `DEMUXERS` in
`src/sy_types.py`:

| Extensions | ffmpeg demuxer |
| --- | --- |
| `aac` | `aac` |
| `aif`, `aifc`, `aiff` | `aiff` |
| `flac` | `flac` |
| `m4a`, `m4b` | `mov` |
| `mka` | `matroska` |
| `mp2`, `mp3` | `mp3` |
| `oga`, `ogg`, `opus` | `ogg` |
| `wav` | `wav` |
| `wma` | `asf` |
| `wv` | `wv` |

None of them reads another file: `concat`, `hls`, `image2` and every playlist demuxer stay
off the list, and a track whose bytes need one is `ERROR align`, as any track ffmpeg cannot
decode is, its detail carrying ffmpeg's `Format not on whitelist`.

## What happens to each track

**The plan, which reads no audio.** Each track found gets one action, which the dry run prints:

| The track holds | Action |
| --- | --- |
| a `.txt` and no timed `.lrc` | `time`; `ERROR text` when the `.lrc` name holds a link, which the write would replace |
| a `.lrc` carrying this tool's by-line, under `--overwrite` | `re-time`, the words taken from that `.lrc`; `skip: no untimed text` when they hold nothing to align |
| a `.lrc` carrying this tool's by-line and no current `.ttml`, under `--word-times` without `--overwrite` | `add word times`; `skip: already timed` when the `.ttml` there is not this tool's |
| a timed `.lrc` without that by-line and no current `.ttml`, under `--word-times`, with or without `--overwrite` | `add word times`; `skip: already timed` when the `.ttml` there is not this tool's, when the `.lrc` holds word times of its own (`its .lrc has word times already`), or when the `.lrc` is a link |
| any other timed `.lrc` | `skip: already timed` |
| an untimed `.lrc` | `skip: untimed .lrc (fetch lyrics first)` |
| no `.txt`, or one with nothing to align | `skip: no untimed text` |
| a sidecar that cannot be read | `ERROR text` |
| a symlink the walk found | `skip: linked` |
| a `low confidence` row in the `--by-hand-list`, and a plan to time or re-time it, or to add word times to one this tool timed | `skip: listed for timing by hand` |
| a `not sung` row in the `--by-hand-list`, and a plan to time or re-time it, or to add word times | `skip: listed as not sung`, unless its text has changed since its record in the `--heard-dir` was kept: then `time`, `re-time`, or `add word times`, judged first against that record, so the run may still find it not sung: `not sung: left untimed`, or, for a plan to add word times, `no word times: not sung, ...` (*The transcript store*) |
| a `no word times` row in the `--by-hand-list`, and a plan to add word times | `skip: listed as no word times` |
| no regular file: a FIFO, socket or device | `ERROR audio` |

A re-time takes its words from the `.lrc` because the album tool removes the `.txt` once a timed
`.lrc` is embedded. Sidecars are found by the album tool's own rules (`../album/album.md`, *How
a track's lyrics are found*): the same names, the lowercase suffixes, a link followed only when
it stays inside the track's folder, the same decode and the same lyrics cap. So the two tools
never disagree about what a track holds. A sidecar that is not UTF-8, is over the cap, or cannot
be opened is that track's `ERROR text`, naming the file. So is a timed `.lrc` whose lines pass
that cap once each, with its line break, is counted for every one of its stamps,
`<file> is too large: ...`. A chorus written once with several stamps is far under it. Each plan
is made from one look at the `.lrc`, and made again when the file changed under it; a `.lrc`
that is replaced each time it is read is that track's `ERROR text` too.

Two tracks can share one `.lrc`: `01 A.mp3` and `01 A.flac` under `--extensions mp3,flac`.
The first in sorted order keeps its plan, and each later one is `ERROR text` with
`another track already claims 01 A.lrc`. File names in one folder are compared case-folded,
because on a folder that ignores case `A.mp3` and `a.flac` share one too; on one that does
not, the pair costs a row, never a file. Folders are compared exactly, so two folders whose
names differ only by case never refuse each other's tracks. A folder the walk cannot read is
an `ERROR text` row naming that folder, `could not read the folder: <reason>`, never a
silent gap.

**Timing, one track at a time, each in a child process.** PyTorch's calls take no timeout, so
`src/sy_child.py` runs as its own process under the same interpreter, and the parent kills it
at its bounds, in time and in memory. One track at a time keeps the child's process tree,
`whisper-cli` included, to a measured 2.7 GiB on a 30-second track, 4.0 GiB on 5 minutes and
5.0 GiB on 15, and the child returns all of it when it exits. Its memory bound grows with the
track's length, held to three quarters of the machine's memory (*Fixed settings*), so only a
runaway reaches it; past it the whole tree is killed and the track is an error, `the child
passed its memory bound of <n> GiB`. On Windows the shared `bounded_run` library cannot yet
enforce a memory bound (as its platform table says), so there the child, its `ffmpeg` decode
and its `whisper-cli` are bounded in time only. The break check reads every stem htdemucs
separates, not only the vocals, but separation already computed them all, and it keeps each
only as a mono copy at 16 kHz: the stereo stems are freed before wav2vec2 loads, so the four copies held through scoring and
alignment take less memory than the one stereo vocal stem held there before. The parent
writes a request file (the track, its letters, each letter's line, the model folder,
`whisper-cli` and the whisper model folder); the child writes a reply file, which the parent
checks field by field before trusting it. In the child, which first makes every socket
connection, datagram send and name lookup in its own process fail:

1. **Decode** the track with ffmpeg to 44.1 kHz stereo, named as `file:` plus its absolute
   path with only ffmpeg's file protocol allowed, so no name is read as a network address
   or a pipe, opened only by the audio demuxers listed under *Options*, so no playlist in a
   track's bytes opens another file, and no more than the longest track's length decoded.
2. **Separate the vocals** with htdemucs, loaded from the model folder alone, in memory; no
   stem file is written. Every stem is reduced at once to mono at 16 kHz, as the model hears
   the vocals; the other stems are kept so, in memory too, for the break check.
3. **Hear** the vocals, before wav2vec2 loads: the mono vocal stem is written as a 16-bit
   WAV at 16 kHz in a private folder made inside the parent's work folder, and
   transcribed by `whisper-cli` exactly as the transcribe tool calls it
   (`at_engine.build_argv`), in English, with the Genius key withheld from its
   environment, within a minute plus half the track's length. The transcript is judged
   against the text (*The sung check*); a text not sung is replied as such, and nothing
   below runs. A `whisper-cli` that fails, times out or leaves no transcript fails the
   child, so its track is `ERROR align` with `whisper-cli`'s last error lines: a check
   that could not run is never a pass. `whisper-cli` runs as the child's own process, so a
   child the parent kills at its bound leaves it running, orphaned, until it finishes on
   its own: its input is the vocals of one track, at most an hour of them.
4. **Score** the vocals at 16 kHz with wav2vec2, in 20-second windows, and join the windows'
   letter scores. Each window also gives, for each of its model frames, the level (RMS) of
   the vocal stem and of each other stem.
5. **Align** the whole text in one CTC forced alignment, torchaudio's `forced_align`. The text
   becomes the model's letters: capitals and the apostrophe, an accented letter read as its
   base letter (`café` as `CAFE`), a typographic apostrophe read as the plain one, one word
   separator between each two words, every other character dropped.
6. **Close the breaks and align again.** CTC spreads lines across a long instrumental break,
   since nothing in the scores tells it a stretch holds no singing: on a reference track with
   a 48 s break, 6 to 9 lines landed more than 3 s off. So each model frame's vocal level is
   read against the rest of the band's, the other stems combined, in dB, and smoothed by a
   running median. A stretch at least as long as the shortest break, under the break
   threshold throughout, is a break once the break margin is trimmed from each edge. Only a
   stretch starting after the second line's start in the first alignment counts: a quiet
   stretch before it is the intro, which the first-line check covers. Every letter is then
   forbidden in each break, only the blank left, and the text aligned again over those
   scores; the reply carries the second alignment. When no break is found, no letter
   belongs to a line after the first, or the frames left outside the breaks could not hold
   the text, the first alignment stands, exactly as before. The four values, measured on
   the reference tracks and on held-out test tracks, are under *Fixed settings*.

The parent then takes each line's start from its own first letter. The separator between
two lines belongs to neither: CTC may place it anywhere in a pause, and counting it as the next
line's start would stamp a line after a pause where the pause began. A line with nothing to
align, such as a line of digits or a bracketed section header like `[Chorus]`, keeps its place
in the output and takes the next aligned line's stamp. One after the last sung line, such as
a closing `[Outro]`, is stamped where that line's last letter ends instead: given the sung
line's own start it would tie with it, and a player showing the later of two tied lines would
hide the sung one. The row counts such lines.

**Blank lines between verses are kept.** The `.lrc` holds every line of the text, each
stripped, in order: a blank line between two non-blank lines is written as an empty line,
each one of a run, and only the blank lines before the first and after the last line are
dropped. A blank line has no letter, so it takes the next line's stamp as a section header
does, written just before that line: the album tool reads tied stamps in file order, so a
player showing the later of two tied lines shows the sung one, and no sung line's stamp
moves. They are kept because the album tool embeds the untimed lyrics from the `.lrc`'s
lines, so a file without them would lose the breaks between verses. The row does not count
them as lines with nothing to align.

**The checks, in this order:**

- **The track is too long.** A track whose tags claim more than an hour, the longest track
  timed, is `skip: track too long`, with its length, before any child starts: the child
  holds the whole decoded track in memory. A track whose length cannot be read is decoded
  up to that hour; that includes one whose tag holds a compressed frame past `album`'s
  inflate cap (`album.md`, *What a write changes*), which is refused unread.
- **The text is not sung.** Enough of the vocals heard to judge, and too few of the word
  pairs heard are the text's: `not sung: left untimed`, and no file. The row names the
  share and the pairs heard, and the footer says what to check. A planned outcome, like
  low confidence: the run still exits `0`. A track too little heard to judge is timed as
  before, the confidence floor still applying, and its row says `only <n> word pairs
  heard, under 20: its text was not checked against the vocals`.
- **The text does not fit.** More letters than the audio has frames, which CTC cannot place:
  `skip: text longer than the track`, found before the alignment runs, and no file.
- **Low confidence.** The track's median line confidence below the floor:
  `low confidence: time by hand`, and no file. The row names the median, and the footer points
  to a tap-along LRC editor run locally.
- **The `.lrc` is not as planned.** Every track is planned before the first is timed, and a
  person or a provider may add, change, or remove a `.lrc` before its track's turn or while it
  is aligned. Just before the write, the name must hold what the plan saw there; otherwise it is
  left as it is, `skip: .lrc changed during the run`, and not listed. The next run plans it
  afresh. One that can no longer be read is `ERROR text`.
- **A stretched first line.** A first line has no gap before it, so it can stretch back over
  the intro. The track is written, and its row says `check the first line: <file> <stamp>`;
  the footer prints the fix.

**The write.** The `.lrc` goes beside the track, written with the album tool's atomic writer: a
hidden temporary file beside it, fsynced, then renamed over. The tool never touches the audio or
the `.txt`. A child that crashes, times out or leaves an unreadable reply leaves no `.lrc`: its
track is `ERROR align`, with the child's exit and the last lines of its error output, and the run
goes on. A write that fails is `ERROR write`, with the reason.

**`--embed`, once every track is done.** The album tool runs once on each album that gained or
changed a `.lrc`, and an album is the unit the sweep tool walks a library by. So when `--path` is
the library root the sweep walks, or one album, the album tool holds the lock the sweep would
take, and the two never write one MP3 at once. When any track found lies two or more folders
below `--path`, `--path` is a library: a written track is embedded through its `Artist/Album`
folder, the two folders under `--path` that hold it, so a multi-disc album's disc folders are
one run. A written track nearer `--path`, at the library root or in an artist folder, lies in no
album of the library: its line is `embed not done (in a library but not in an Artist/Album
folder)`, naming the track, with the album command for that track alone (`--track`, both paths
absolute, so it runs from any folder). A command for its whole folder would run the album tool
over every album below. Otherwise `--path` is one album and is embedded once, as a whole; a
`--path` naming one track embeds that track's folder. The album tool embeds into MP3, FLAC, M4A, OGG, and OPUS tracks only, so
a `.lrc` beside a track of another format stays a sidecar: no album run is made for it, by its
name or with `--embed`, and the footer's `stays a sidecar: <file>` line names it.

For each album, `album.py --album <folder> --mode run --offline` runs as a child process under
the same interpreter, its output on stderr so this tool's summary alone reaches stdout. The
album tool takes its own lock, backs up, embeds and checks as in any offline run. Asking no
provider, it applies its usual sidecar rules to every track in the folder, not only the ones
this tool timed: it may, for example, remove placeholder lyrics from another track, and its
`--mode undo` restores that. This tool never takes that lock: a folder another run holds is
refused by the album tool, and the line says `embed not done (album exit <code>)` with the
command to run.

The album tool saves MP3s in place and lets a save in hand finish before it stops on Ctrl-C, so
it is stopped the way the sweep tool stops it, never killed first. An album run past its
half-hour bound is sent Ctrl-C's own signal and given the sweep tool's grace to stop before it
is killed, and is `embed not done (timed out)`. A Ctrl-C during a run reaches the album tool
too and is given the same grace: that run is `embed not done (interrupted)`, and each album
after it `embed not done (not run: ...)`. A run that cannot start is `embed not done (did not
start)`, and one that would not stop even when killed says so.

**A Ctrl-C while tracks are being timed** reaches the child too, and stops the run there. The
tracks timed so far keep their `.lrc`; the track in hand gets none, its temporary folder
removed, unless the interrupt came after its new `.lrc` was in place, timed or re-timed: then
it is counted and named with the rest, though without its row and without its first-line check.
A `.lrc` another program wrote there meanwhile is not counted: it must hold what this run wrote.
A track that was getting its word times alone counts as `word times added` when its `.ttml` was
in place. A stale `.ttml` removed for the track in hand is still named, under a line that
starts `stopped at`. The summary goes on to an `interrupted:` line naming how many tracks were
left, then the footer with the album command for each album that gained a `.lrc`, as a run
without `--embed` prints it. `--embed` is not run, and the run exits `130`. A further Ctrl-C is
ignored while the run records its last track and prints its footer. A second run skips
the tracks already timed, so their album commands are printed only here.

## The sung check

The text and the transcript are read as the alignment model's words, each line by
album's `lyrics_heard.line_words`: capitals and the apostrophe, accents folded, a bracketed
line such as `[Music]` giving none. A word pair is two consecutive words, nothing dropped;
the text's pairs run across its line ends, as its letters do. The verdict is the share of
the transcript's distinct pairs found among the text's. The rule and its cutoffs live
in album's `../album/src/lyrics_heard.py`, so album judges a text by the same ones; sync reads its
token ids back to words for it (`src/sy_heard.py`):

- fewer than 20 distinct pairs heard (`MIN_HEARD_PAIRS`): the check cannot judge, and the
  track is timed as before, with a `little heard` note;
- otherwise a share under 0.25 (`MIN_HEARD_SHARE`): `not sung`, and nothing is aligned;
- otherwise the track is aligned as before.

**The measurement.** On about 190 test-library tracks, each with its own text and with a
deliberately wrong one, the 16 kHz vocal stem transcribed by that same call: a wrong text
scored at most 0.16; a right one at least 0.34 (a song not in English) and 0.55 at the 5th
percentile. Under 20 distinct pairs heard, a wrong text could score 0.5 by chance; about 1
track in 11 fell under it. Two other measures were rejected: single words let a long wrong
text match common words (up to 0.68), and counting every pair heard rather than each
distinct one is inflated by whisper falling into a loop repeating one line.

**The cost.** `whisper-cli` took a median 7.8 s a track, about 0.036 of its length, against
separation's 59 s. Its bound in the child is a minute plus half the track's length, and the
parent's bound on the whole child gains the same.

## The by-hand list

A run over a whole library takes days, so it is run in legs, each resumed where the last
stopped: a timed track is skipped as already timed. A low-confidence track gets no `.lrc`,
so without a record of it each leg would time it again, at minutes a track, and its row
would exist only on standard output. `--by-hand-list <file>` keeps that record.

**What is written, and when.** As each track ends, before its row prints, a low-confidence or
not-sung track adds a row, and a written track adds one for a flagged first line and one when
too little was heard to check its text. Under `--word-times`, a track with a lasting reason for
no word times adds one too. The whole file is then replaced atomically with Ctrl-C held, so an
interrupted leg keeps every row it reached and a reader never sees a torn line. The file is
written as lyricsmith's state files are: `0o600`, any missing folder above it made `0o700`, and
confirmed by a read-back; a link, a FIFO or anything but a regular file under its name is
refused, never written through. Rows for tracks outside this run's `--path` are kept as they
are. A track written again replaces its earlier `first line` and `little heard` rows with its
new ones, or drops each that no longer holds, since it was about the old file. A low-confidence
or not-sung track replaces only its own earlier row of that reason: the old `.lrc`, if any, is
still in place. A track that wrote its `.lrc` also drops its earlier `not sung` and
`low confidence` rows, since the track is timed now, and a track given its words, left low
confidence, or with a text longer than the track drops its earlier `not sung` row, since its
text was heard sung. A failed write is said beneath the track's row,
`--by-hand-list: could not write <file>: <reason>`, and the run exits `1`; when a Ctrl-C kept
that row from printing, the footer says it, and the run exits `130`. When rows were added, the
footer ends with `listed for timing by hand: <n> row(s) added to <file>`, and `no word times`
rows, which ask nobody to time anything, are counted apart, as
`listed as having no word times: <n> row(s) added to <file>`. A dry run reads the file, so its
plan shows the skips, and never writes it.

**The format.** UTF-8, one row per line, each ended by a linefeed, three tab-separated
fields: the track's absolute path as the walk names it, the reason, and the detail.

| Reason | Detail | What it means |
| --- | --- | --- |
| `low confidence` | the median line confidence, as the row printed it (`0.08`), or `not measured` when the run had none to print | the track got no `.lrc`: time it by hand. The next run skips it. Once someone has timed its lines, the row does not stop `--word-times` adding its words |
| `first line` | the flagged first line's stamp (`[00:00.280]`) | the `.lrc` was written: check its first line by ear. Not a skip: the track is already timed |
| `not sung` | the share of the word pairs heard that are the text's, two decimals (`0.04`), or `not measured` | the track got no `.lrc`: its `.txt` may hold another song's lyrics. The next run skips it |
| `no word times` | why, as the row printed it (`median line confidence 0.20, under 0.30`) | `--word-times` wrote no `.ttml`, and would write none next time. The next run does not align the track again for its words alone; it stops no timing |
| `little heard` | the distinct word pairs heard (`12 pairs`) | the `.lrc` was written, but too few pairs were heard to check its text against the vocals. Information only, not a skip |

A path the format cannot hold, one holding a tab, linefeed, carriage return or NUL, one
that is not strict UTF-8, or one that is not absolute, is left out, and the track's row
says so (`--by-hand-list: left out, the path <why>`). Blank lines are skipped.

**The read.** The file is read whole at the start, before any track is touched, through
the same reader as the sweep's state files: never through a link, never from a FIFO or a
device, and never past 64 MiB. A missing file is an empty list. One that cannot be read,
or holds a line this tool does not write, is a setup error (exit `2`) naming the file and
the line. A track is matched by its path exactly as the walk names it, so a list kept for
one library root matches only runs whose `--path` names the tracks the same way.

**Timing a listed track again.** Remove its row, or, for a `not sung` row kept with
`--heard-dir`, change its text. `--overwrite` does not override the list. Do not edit
the file while a run is using it: the run rewrites it whole from what it read at the
start, so an edit made meanwhile is lost at the next row.

A `no word times` row goes by the track's path, not by its lyrics, so it stays when another
tool, such as album, changes the `.lrc` later. Remove the row by hand for the track to be tried
again. A `.lrc` that `sync` itself writes replaces or drops it.

## The transcript store

A track whose text is not sung was heard by `whisper-cli` for nothing, and hearing it again
costs a separation and a transcription. `--heard-dir <folder>` keeps what was heard, so
that a changed text is judged against it, and so that album can replace a wrong text
without transcribing the track again. Nothing is transcribed twice while its record is
kept: a track with a record is judged against it, listed or not.

**What it holds.** One file a track, named by the SHA-256 of the track's absolute path as
the walk names it, never resolved, holding JSON with the track's `path`, the `fingerprint`
of the text it was judged against (the SHA-256 of its words, read as the sung check reads
them, so a change of case, spacing or punctuation is no change) and the `transcript`. The
store is album's (`../album/src/lyrics_heard_store.py`). Each file is written `0o600`,
atomically, and confirmed by a read-back; a folder the store makes is `0o700`. A transcript
over 64 KB is never stored: the child sends none, the track is still `not sung` with its
row, and under `--heard-dir` the note `--heard-dir: what was heard is over 64 KB and was
not kept` is said beneath it, with no change to the exit code. A child that does send one
over 64 KB is refused as a malformed reply, and the track is an `ERROR align`. These files
are what a library's tracks sing: they are never committed and never sent anywhere.

**When it is written.** A track that ends `not sung` writes its record in the same Ctrl-C hold
as its `not sung` row, so the two are kept or lost together; that is why the option needs
`--by-hand-list`. A track timed, re-timed, given its words or left low confidence was heard
sung, and has its record removed in the same hold. A track whose text is longer than the track
keeps its record, so its next text is judged against it. A failed write or removal is said
beneath the track's row, `--heard-dir: could not keep what was heard in <folder>: <reason>` or
`--heard-dir: could not remove the record of <track>: <reason>`, and the run exits `1`. When
records were written, the footer ends with
`kept what was heard of <n> track(s) not sung in <folder>`.

**The rerun rule.** A track listed `not sung` is skipped when its record's fingerprint is its
current text's, or when it has no record (a list from before the option, or a run without it).
Any other track with a record that would be timed, its text changed or its row removed, is first
judged against the record's transcript in the parent, with no child: still not sung, the track
ends `not sung` again with the note `judged against what was heard before`, and its row and
record are written again. Otherwise it is timed, and the child is handed the transcript: it
still separates the vocals, to align against them, but does not run `whisper-cli`. A plan to add
word times is judged the same way, but a text still not sung ends it as
`no word times: not sung, ...`, since its `.lrc` is timed already: its record and its `not sung`
row stay as they were, and the list gains a `no word times` row, which later runs with the option
skip it by.

**Cleaning itself.** At the start of a run, never a dry run, each record whose track lies under
`--path` and is gone, or now holds a timed `.lrc` that releases it, is removed, and the run says
`--heard-dir: removed <n> record(s) of tracks gone or timed from <folder>`. A track still listed
`not sung` keeps its record while it is there, whatever its `.lrc` holds: the record is what
shows that its text changed, so a run stopped before the track's turn loses nothing. For any
other track, a `.lrc` this tool timed releases its record, since its text was heard sung to be
timed. A provider's timed `.lrc` releases it only once its words differ from the ones the record
was judged against, by the same fingerprint: a provider's text the hearing found not sung keeps
its record through any plain run until the text is fixed. A `not sung` record a hearing writes
under `--kinds machine-timed` is the exception that does not outlast its row: its track's `.lrc`
is one this tool timed, which releases it, so once the row is removed the next run's
start-of-run clean, hearing or plain, removes the record. The hearing log keeps that verdict.
Records of tracks outside `--path` are left alone, so a run over one folder never empties the
store of a library that is not there to look at. A record path holding a `..` part is never read
as under `--path`, since the store keeps a path as written and `..` could climb out of it, so no
sidecar outside `--path` is ever read for one. A file in the store that is not a record this
tool can read (its path holding a NUL byte among them) is reported,
`--heard-dir: <file>: transcript record ignored (<error>)`, and left as it is. A dry run reads
the store, so its plan shows which tracks would be timed, and never writes or removes anything.
Its plan shows `time` for a track whose record it would judge again, even one the run then finds
still not sung, since only the run judges.

**When it may go.** The store serves one whole-library run and the album
fix that follows it. Once that run is done and the fix has been applied, the folder may be
deleted. Each track listed `not sung` stays skipped by its row; once its row is removed,
a later run hears it again.

## Hearing without timing

`--mode hear` asks of each track's text only whether it is sung there. It separates the
vocals and transcribes them with `whisper-cli`, as a timing run does, judges the text by
the same rule (*The sung check*), and stops: nothing is aligned, and no `.lrc`, frame or
sidecar is written. It hears texts already timed too, which a timing run never checks,
so a provider's timed text that belongs to another song can be found. The setup check,
the walk and the reading and cleaning of `--heard-dir` are the timing run's; `--embed` and
`--overwrite` are refused, since a hearing writes no `.lrc`.

**What is heard.** A track's kind comes from its sidecars, read as album reads them: a
timed `.lrc` with no `[by:machine timed]` line is `provider-timed`, one with it
`machine-timed`, and a `.txt` or untimed `.lrc` `untimed`. `--kinds` names which are heard,
a provider's timed texts alone by default; another kind is `skip: kind not asked for`, its
kind beneath it. An unlabeled timed `.lrc` a person wrote is counted a provider's: the file
says nothing to tell them apart. A track with no sidecar text is `skip: no .lrc or .txt`:
any lyrics it has are in its frames, which this tool does not read. A text with no words
is `skip: no words to hear`. `--tracks-from` narrows the walk of `--path` to the tracks its
list names; a listed track the walk does not find is an `ERROR audio` row, never dropped.
A listed track is logged by its path as the list spells it, made lexically normal, not as
the walk of a `--path` holding `..` reaches it, so a reader keyed by the list finds it.
A listed track also matches below `--path` resolved, since `sweep` resolves `--library`
and its draw names each track that way: a `--path` reaching the library through a link
still finds them.
A list that cannot be read, is over 64 MiB or breaks its format is a setup error.

**The hearing log.** Every verdict, `heard: sung`, `heard: not sung` or `heard: little
heard`, is kept in the `--hearing-log` folder: one file a track and whisper model, holding
the track's path, the text's fingerprint and kind, the model, the word pairs heard and
their share, the verdict and the transcript. The log is album's
(`../album/src/lyrics_hearing_log.py`), written `0o600` and read back, as the transcript
store is, and its files are as private: never committed and never sent anywhere. A
transcript over 64 KB is logged as empty, its verdict kept, with the note `--hearing-log:
what was heard is over 64 KB and was not kept; its verdict was logged` beneath the row. A record that cannot be
written is said beneath the row and the run exits `1`. A file in the log this tool cannot
read is reported and its track heard again.

**Resume.** A track the log holds a hearing of, by this run's whisper model, for the
fingerprint of the text it holds now, is `skip: heard before`; a changed text, or another
model, is heard again. So a run stopped by Ctrl-C (exit `130`, every hearing so far kept)
is finished by running it again.

**A text not sung** is also kept as a timing run keeps one: under `--by-hand-list` its
`not sung` row is added, and under `--heard-dir` its record, in the same Ctrl-C hold as its
log record. A child that fails, times out or replies malformed is that track's `ERROR hear`
row: nothing is logged or listed for it, so the next run hears it again, and the run exits
`1`.

**The second model.** `--whisper-model ggml-large-v3.bin` hears with full large-v3, about
3.1 GB, pinned in the transcribe tool's manifest from the turbo's source but fetched only
when named: `lyricsmith transcribe --mode fetch-models --whisper-model ggml-large-v3.bin`.
Each model's hearings are logged apart, so the two can be compared on the same tracks. Its
`whisper-cli` bound takes its own factor, about twice the turbo's (*Fixed settings*). Such a
comparison hearing writes only the log: `--heard-dir` and `--by-hand-list` are refused with
it, as a setup error. The store keeps one transcript a track, so large-v3's would replace
the turbo's, and a later plain run would judge a fixed text against the large-v3 one; and
its `not sung` row would skip a timing on another model's verdict than the timing run's.

The footer counts each outcome, then says `logged <n> hearing(s) in <folder>`, and the by-hand
list's and the store's lines as a timing run does. `--dry-run` prints the setup check and
each track's planned action (`hear`, or the skip or error), and hears nothing.

## The label

```text
[re:lyricsmith sync 0.1.0; demucs 4.1.0 htdemucs; torchaudio 2.11.0 WAV2VEC2_ASR_BASE_960H]
[by:machine timed]
[00:00.421]And so my fellow Americans,
```

`[re:]` names the program and both models, `[by:]` the author, the common LRC convention.
Every version is read at run time: the tool's from `[project].version` in the project's
`pyproject.toml`, through the project's manifest reader (`unknown` when it cannot be read;
`../lyricsmith_project/lyricsmith_project.md`), and
demucs's and torchaudio's from their installed package metadata. A version's control,
direction and separator characters are spelled as escapes (`stdio_utf8.spell_unsafe`), as
the transcribe tool's label spells its values, so a line break in one cannot split the
header.

A file is this tool's by its `[by:machine timed]` line, never by its `[re:]` line: one of the
header lines, before the first timed line, must be exactly that once surrounding whitespace is
stripped, the comparison the album tool makes. Any edit to that line makes the file a person's:
the album tool serves it as an ordinary sidecar, and `--overwrite` never touches it.

## Word times

`--word-times` writes `<track>.ttml` beside each `.lrc` it writes: the same lines, with a start
and an end for every word, for a player that reads word timing. The `.lrc` is byte for byte
what a run without the option writes. Blank lines and section headers are left out.

**How good they are.** Over 20 songs with hand-made word times, half the word starts were within
about 0.05 s and 92% within 0.3 s; 4% were more than a second off. A track this tool times whose
median line confidence is under 0.30 gets its `.lrc` and no `.ttml`, twice the bar its lines
pass, since a wrong word is easier to see than a wrong line.

**The file.** Its second line is a comment naming this tool, the SHA-256 of the `.lrc` it was
made from, and the SHA-256 of the rest of the file. It is TTML in the form Apple Music serves:
one `p` a line and one `span` a word, clock times throughout. A word with no letters to align,
such as `1999`, is shown with the word before it. A file over 1 MiB is not written, since
Navidrome ignores one.

**Tracks this tool timed before.** With the option, one that has no current `.ttml` is separated
and aligned again, and only the `.ttml` is written: `word times added`. The new line starts must
each be within 0.1 s of the `.lrc`'s stamps; otherwise the two files would disagree, so the
track is `no word times` and its row says to use `--overwrite`. So is a track under the 0.30
bar, one whose text the vocals do not sing or is longer than the track, and one whose file would
be over 1 MiB. Each is listed in the `--by-hand-list`, when there is one, so it is not aligned
again for nothing. A `.lrc` changed or removed during the run is said and not listed, since its
new text was never tried; one that can no longer be read is `ERROR text`. No album is embedded
for it, since no `.lrc` changed. A stopped run resumes where it left off.

**Tracks someone else timed.** With the option, with or without `--overwrite`, a track whose
`.lrc` a provider or a person timed gets its `.ttml` too, and its `.lrc` is never changed. The
text is checked as sung and aligned as above, then aligned once more to follow the `.lrc`'s line
times, so a highlight cannot stick on one line while the singing goes on (`src/sy_held.py`):

- A `.lrc`'s stamps lead the voice by a constant. The median of that lead is added to each.
- A line's first letter must fall within 1.0 s of its known start, and its other letters
  between 1.0 s before that start and 1.0 s after the next later stamp. An empty stamped line
  or a section header counts as one.
- No line is carried across a silence of 3 s or more in the separated vocals that begins after
  its first letter's window, so more than 1.0 s after its start. One that begins sooner does not
  stop it.

A `.lrc` for another edit, or another song, forces letters onto singing that does not sound like
them. So a track is held back when following its line times costs more than 0.03 of clarity, or
when no alignment fits them: `no word times: its line times do not fit the singing`. The clarity
lost is summed over the lines the free alignment starts more than 1.0 s from their known time,
the lead taken out: each one's mean letter score in the free alignment less its score in the
second. That sum is divided by the number of lines, then by the free alignment's median line
score. The 0.30 confidence bar and the 0.1 s agreement do not apply.

A track is held back with the same words, unaligned, when its line times say too little to
follow: every line on one stamp, say, or the whole text on one line of a long track. Each letter
could then sit almost anywhere, and trying every place would take longer than the track is
allowed (*Fixed settings*, the place bound).

| Tested on 20 public songs and 5 more | Result |
| --- | --- |
| Good line times | 0 of 50 held back |
| Line times that put over 5 points more of the words a second off | 207 of 213 held back |
| Another song's lyrics and times, 40 pairs | 16 fit nowhere, 24 over the bar |

The bar was chosen on these songs. Set on half of them and tried on the rest, 200 times over, it
held back 8.2% of the good cases and let 1.8% of the harmful ones through. With line times early
and uneven, as a provider's are, 1.9 to 2.3% of the words were more than a second off, against
4.0% when this tool times the lines alone; the median stays near 0.05 s.

**Known limits.** A `.lrc` with a few lines 3 s wrong can pass, and those lines' words follow it.
So can one that only drifts near its end.

A held-back track is listed in the `--by-hand-list`, when there is one, as are a text not sung,
one longer than the track, and a file over 1 MiB. With no list it is tried again on each run.
The Dock app's **Word times** button runs all of this on one album, whoever timed it, with no
list (`../dock/dock.md`). A press stops after two hours, about 65 tracks; those done are kept,
and the next press goes on.

**Whose file it is.** Only a `.ttml` whose first two lines and second SHA-256 are exactly this
tool's is ever replaced or removed. One edited by hand, exported from an editor, or reached
through a link is a person's, and is left alone; the track's `.lrc` is still timed.

**When the `.lrc` changes.** A `.ttml` of this tool's that no longer matches its `.lrc` would
show old words, so every lyricsmith tool that writes, renames, restores or removes a `.lrc`
removes it, and says so. When it cannot, it warns instead, with the reason:
`could not remove the stale <name>`, or, for a `.lrc` it cannot read,
`could not check whether <name> is stale`. A run of this tool also removes one whose `.lrc` was
changed by hand, with or without the option, even one it can no longer read as text; a dry run
only says what a run would do. There is no backup: album's `--mode undo` restores the `.lrc`
alone, and the next `--word-times` run makes the `.ttml` again. A `.lrc` changed by another
program keeps its old `.ttml` until a lyricsmith tool next runs on the track.

## Beside the album tool

The album tool knows this file by the same `[by:machine timed]` line, as the source
`machine timed`. It still asks its timed providers: a provider's synced answer replaces the
machine-timed `.lrc`, written with no label, and the run's backup holds the old bytes; an untimed
answer never replaces it. `--offline`, which `--embed` runs, embeds it at once.

A labeled `.lrc` whose lines match the embedded synced lyrics, only the times different, replaces
them. So a stamp corrected by hand reaches the tags: edit the stamp in the `.lrc`, keep the
`[by:machine timed]` line, and run `lyricsmith album --offline --album <the album folder>`: in
a library, the library's `Artist/Album` folder, and for a track in no album folder, the
track's folder with `--track <the track>` added, so the album tool runs on that track alone. A
second run of this tool does not embed it, since `--embed` covers only the tracks a run
writes. The album run backs up the old frames as any run does, so the album tool's `--mode
undo` puts the earlier timing back. An `--overwrite` re-time reaches the tags the same way.

Undo puts the frames back, but the `.lrc` keeps the new times, and the next run embeds them
again. To revert, also restore the `.lrc` from the album tool's backup, or delete it so the
frames serve. To change the words, remove the `[by:machine timed]` line, which makes the file a
person's: a labeled `.lrc` whose words differ from the synced frames' gives way to them, and the
album tool rewrites it from the frames.

The match is on words alone, whoever wrote the frames. A track holding synced frames another
tool wrote, beside a `.txt` with the same words, is timed from that `.txt` like any other, and
the embed then replaces those frames with this tool's times. The album tool's `--mode undo`
recovers them.

## Fixed settings

Each is a named constant beside the code that uses it, with its reason:

| Setting | Value | Why |
| --- | --- | --- |
| Language | English | The model is English; another language comes out low-confidence and gets no file |
| Device | CPU | Timing ran under a minute a track on the reference tracks, with no GPU path |
| Window | 20 s | wav2vec2's attention memory grows with the square of its input; a whole song in one pass does not fit in 16 GB |
| Confidence floor | 0.15, the track's median line confidence | Tracks that aligned well scored medians of 0.27 to 0.68; one whose vocals the model could not follow scored 0.08 |
| First-line flag | the first line's span over 2 times the track's median line span | Flagged the one bad first line on the reference tracks and one more, and no others |
| Longest track | an hour, `MAX_TRACK_S` | The decoded track is held in memory, about 353 KB a second as 32-bit stereo at 44.1 kHz, 1.2 GiB for an hour; separating grows the child's tree by a measured 1.7 MiB a second, which the child memory bound below covers |
| Per-track bound | 60 s plus twice the track's length, then the `whisper-cli` bound on top, the length counted up to the longest track's, and the longest track's when it cannot be read | Timing ran at about 0.2 times the track's length; loading both models takes most of a minute; a tag's length is a claim a crafted header can inflate |
| `whisper-cli` bound | 60 s plus half the track's decoded length with the turbo, or all of it with large-v3: `WHISPER_BASE_S` and the model's own factor in `WHISPER_PER_SECOND_BY_MODEL` | The turbo ran a median 7.8 s a track, about 0.036 of its length, model load included; on five test-library tracks at low load large-v3 took about 0.068 s a second of audio against the turbo's about 0.040 (paired ratios 1.3 to 2.5, median about 1.7), so its 1.0 keeps about the turbo's headroom |
| Child memory bound | 5 GiB plus 4 MiB a second of the track, plus 3 GiB with large-v3, the length counted as the per-track bound counts it, and never more than three quarters of the machine's physical memory: `CHILD_MEMORY_BASE`, `CHILD_MEMORY_PER_SECOND`, `WHISPER_MODEL_EXTRA`, `CAP_FRACTION` | The child's tree, `whisper-cli` included, peaked at 2.7 GiB on a 30 s synthetic track, 4.0 GiB on 300 s and 5.0 GiB on 900 s with the turbo; the share a second is over twice the 1.7 MiB a second measured past 300 s; large-v3 needs 2.1 GiB more than the turbo. The formula is measured to 900 s only, and at an hour it reaches 19 GiB; the hold to the machine's memory keeps the bound one the machine can honor, rather than one that fires only after heavy swapping |
| `ffmpeg` decode memory bound | 1 GiB, `DECODE_MEMORY_LIMIT` | The decode of a 300 s MP3 peaked at 4 MiB, 25 MiB under guard malloc; the samples it writes are the child's memory, not ffmpeg's |
| `whisper-cli` memory bound | 8 GiB, the transcribe tool's `WHISPER_MEMORY_LIMIT` | The turbo peaked at 1.8 GiB, 3.5 GiB under guard malloc; large-v3 at 3.9 GiB, 5.6 GiB under guard malloc |
| Hearing bound | 60 s plus the track's length, then the `whisper-cli` bound on top, `SEPARATE_PER_SECOND` | A hearing loads no wav2vec2 and aligns nothing; separation ran a median 59 s a track, about 0.27 of its length. Derived from those figures, not measured on its own |
| Sung share | 0.25, `MIN_HEARD_SHARE` | Wrong texts scored at most 0.16 on about 190 test-library tracks, right ones at least 0.34 |
| Fewest pairs judged | 20 distinct word pairs heard, `MIN_HEARD_PAIRS` | Under 20, a wrong text could score 0.5 by chance; about 1 track in 11 fell under it |
| Hearing language | English, the transcribe tool's fixed call otherwise | The alignment model's one language; a song in another still scored 0.34 against its own text |
| Album run bound | 30 minutes a folder, under `--embed` | One offline album run backs up, embeds and checks in minutes at most |
| Break threshold | -12 dB, the vocal stem's level against the rest of the band's, `BREAK_RATIO_DB` | With the three values below, the lines more than 3 s off on the reference track with a 48 s break fell from between 6 and 9, across five seeds, to 3, and the other reference tracks were unchanged. Of 60 held-out test-library tracks, 9 improved and 5 got worse; the rest were unchanged, and each worse one already held a line 20 s or more off. -10 dB gave the same reference figures; at -15 dB and lower they stayed the built tool's |
| Shortest break | 12 s, `BREAK_MIN_S` | Measured with the threshold above; settings that scored better on the reference tracks (-10 to -12 dB at 8 s) pushed one of them under the confidence floor or made more held-out tracks worse |
| Break margin | 1.5 s trimmed from each edge of a break, `BREAK_MARGIN_S` | The margin the break figures above were measured with |
| Ratio smoothing | a running median over 1 s, `RATIO_SMOOTH_S` | The smoothing the break figures above were measured with |
| Separation shift seed | 0 | demucs shifts the mix by a random offset before separating, drawn from Python's module random generator; unseeded, the same track's stamps moved between runs. The seed fixes the draw, so a run repeats byte for byte. The draw itself moves a track's timing: on one test track, the lines more than 3 s off ranged from 6 to 9 across five seeds. 0 is a fixed choice, set before any seed was measured, not a tuned one |
| Line time slack | 1.0 s, `START_SLACK_S` | How far a letter may be from its line's known time, for a `.lrc` someone else timed (*Word times*); the bar below was measured with it |
| Silence a line stops at | 3.0 s under -50 dB in the separated vocals, beginning after its first letter's window, `SILENCE_MIN_S` and `SILENCE_DB` | The silence the bar below was measured with |
| Clarity bar | 0.03, `LOST_MAX` | No good set of line times cost over it, and 207 of 213 harmful ones did; 0.02 and 0.04 gave much the same |
| Place bound | 50 million, one for each model frame each letter's line time allows, `MAX_PLACES` | The 25 songs the bar was measured on needed 1.05 million at most. This many took 12 to 17 s and 100 MiB, on a track under 3 minutes and on an hour's |

None is an option: a new value needs a new measurement on the same reference tracks.

## Output and progress

A run prints one row per track to stdout as each finishes: the outcome, padded to a fixed
column, then the track's path relative to the `--path` folder (or a named file's own folder),
written with `/` on every host. A row's detail lines are indented beneath it. The run ends with a footer: one count line naming
each outcome seen, then, without `--embed`, the album command for each album that gained a
`.lrc` (the folders `--embed` would run it on) and, as `embed it:`, the one-track command for
each written track in no album, then, as `stays a sidecar:`, each written `.lrc` beside a track
that is no MP3, then the first-line fix when a line was flagged, the note on timing by hand
when a track was low-confidence, the note on checking the lyrics when a text was not sung,
and, under `--by-hand-list`, each line naming the list when
rows were added to it, then, under `--heard-dir`, the line naming the store when records
were kept in it:

```text
timed                                 jfk.wav
timed 1
embed them: lyricsmith album --offline --album <folder>
```

With `--embed`, each album's line is `embedded: <folder>`, or `embed not done (...)` with the
command to run, and no `embed them:` line is printed.

With `--progress-lines`, each finished track's rows are followed by `track <n> of <total>`,
the words album's option of the same name prints, so the Dock app reads both with one rule
and draws its bar. There is no line before the first track, none for the track a Ctrl-C
stopped, and none in a dry run; every line is flushed at once, since a pipe would otherwise
hold it until the run ends. Without the option stdout is exactly as shown above.

With `--record`, a run that found any track first prints the line naming its record (*The
run's record* below), `record: .lyricsmith/sync/<run id>/`, before the first row.
Without it a run prints no such line and writes no record. The option is read only in run
mode and ignored in the others, as `--progress-lines` is.

### The run's record

A run given `--record` that found any track, skipped ones and an unreadable folder counted,
never a dry run, keeps its own per-track record, for the Dock app's pane, which runs sync with
the option:
`<folder>/.lyricsmith/sync/<run id>/record.json`, where `<folder>` is the `--path` folder
(or a named file's own folder) and the run id is album's own form, the start time in UTC,
`-2` and on when taken. It lives in album's `.lyricsmith` folder but under `sync/`, a name
no album run id matches, so album's undo never takes it for an album run and prune leaves
it. Album's accept knows the folder, and removes it with the rest of the album's
`.lyricsmith`, so an accepted album keeps no sync record either; a `sync` that is a link, a
junction, or no folder refuses the album as an unknown entry. `src/sy_record.py` writes it:

```json
{"schema": 1, "tracks": [
 {"path": "01 Song.mp3", "outcome": "timed", "reason": []},
 {"path": "02 Song.mp3", "outcome": "ERROR text", "reason": [{"line": "02 Song.lrc is a link: never replaced"}]},
 {"path": "03 Song.mp3", "outcome": null, "reason": null}
]}
```

One entry per planned track, in the order the rows print, its `path` as its row names it.
`outcome` is the row's outcome and `reason` holds one `{"line": ...}` per line printed under
the row, empty for none; both are `null` until the track is reached, so a stopped run's record
shows which tracks it never began; a track whose `.lrc` was already written when a Ctrl-C
stopped the run, or its `.ttml` when its words alone were wanted, reads as the footer counts
it. The whole record is written before the first track, then `record:` is printed, and it is
written again after each track ends, each time to a temporary file then replaced in one step,
so a reader never sees half of it. A record never stops the timing: a `.lyricsmith` or `sync`
folder that is a link, or one that cannot be made, prints `record: not kept: <why>` and the run
times without one, and a rewrite that fails prints `record: stopped: <why>` once and writes no
more.

Each command printed names the tools the way this one was run, as `README.md` describes:
run through the dispatcher, the album tool as `lyricsmith album` and this tool, in the setup
check's model fetch line, as `lyricsmith sync`; run alone, each by its entry file's name,
`album.py` and `sync.py`. The examples here show the dispatcher's form.

`--dry-run` prints `setup: ok`, or `setup: <problem>` for each problem, the whisper ones
among them, then each track's planned action, a refusal's reason indented beneath it. It
times nothing and runs no child. A dry run with a setup problem exits `2`; one with an `ERROR
text` or `ERROR audio` row exits `1`. `fetch-models` prints one row per model: `present`,
`downloaded`, or `failed` with its reason indented below.

Setup errors go to stderr, prefixed with the program's name. Every printed line that quotes a
path has its control and direction characters spelled as escapes by the shared
`stdio_utf8.spell_unsafe`, the rule every lyricsmith tool follows, so a hostile file name
can neither steer the terminal nor print as another name.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | every track timed, re-timed, skipped, left low-confidence for timing by hand, left untimed as not sung, or left with no word times; under `hear`, every track heard or skipped and its hearing logged; under `fetch-models`, every model present or downloaded |
| `1` | a track's text, alignment or write failed, a `--by-hand-list` row could not be written, a `--heard-dir` record could not be written or removed, a found name was no regular file, a folder could not be read, an `--embed` album run failed, was refused or did not finish, a written track could not be embedded, or `--changed-list` could not be merged or written; under `hear`, an `ERROR hear` row or a hearing that could not be logged; under `fetch-models`, any model failed |
| `2` | a setup problem found before any track is touched: a missing sync install (naming `pip install -r` and `requirements-sync.txt`), no ffmpeg, a missing or mismatched model (naming `--mode fetch-models`), no `whisper-cli` on `PATH`, a missing or mismatched whisper model (naming `lyricsmith transcribe --mode fetch-models`), a `--path` that does not exist, a missing `--path`, an unusable `--extensions`, `lrc`, `txt` and any extension with no listed demuxer included, a `--by-hand-list` that cannot be read or breaks its format (naming the file and the line), `--by-hand-list` or `--heard-dir` given with `--mode fetch-models`, `--word-times` given with it, `--heard-dir` without `--by-hand-list`, `--changed-list` given without `--embed`, with `--mode fetch-models` or `--mode hear`, or naming an unreadable file, or a `--heard-dir` naming something that is not a folder, or a folder that cannot be listed; under `hear`, a missing `--hearing-log` or one naming something that is not a folder, a `--kinds` naming no known kind, a `--tracks-from` that cannot be read or breaks its format, and `--embed`, `--overwrite`, `--word-times` or `--changed-list` given, or `--heard-dir` or `--by-hand-list` given with a `--whisper-model` other than the turbo; any of `--hearing-log`, `--kinds`, `--tracks-from` and `--whisper-model` given outside `hear` |
| `130` | Ctrl-C while timing: the tracks timed so far keep their `.lrc`, the footer names the album command for each, and `--embed` is not run; while hearing, every hearing so far is kept in the log |

A shared library or a sibling tool's module that cannot be located, or that a same-named
module would shadow, also exits `2`, before anything runs: see *Exit codes* in
`../README.md`.

A low-confidence track is a planned outcome, not a failure, and so is a text not sung. One
track's failure is that track's row and never stops the run.

## Tests

`test_sync.py` runs every suite under `tests/` and holds a floor per file, so a suite emptied by
accident fails loudly. Every case derives from the album tool's isolated base class, which
points `HOME` and the XDG folders into a temporary folder and fails any socket use; the
aggregator fails the run when a case does not. `tests/sy_cases.py` holds the shared helpers: a
fake child runner that writes the reply the child would, and a builder of a good reply for a
given text.

The unit suites need no PyTorch: the child module's PyTorch functions are left out of their
coverage, each marked, and `tests/test_sy_live.py` runs them. The sung check's run,
`src/sy_whisper.py`, is tested with a stand-in `whisper-cli` that reads the WAV it is given
and writes a transcript. The black-box suite runs `main()`
with every outside call faked through the `Seams` record in `src/sy_modes.py`: the child runner,
the album runner, the module lookup, the ffmpeg lookup and the package versions. `--embed` is
also tested against a real child process: a stand-in `album.py` that logs its arguments and
exits as told.

`tests/test_sy_live.py` is the live smoke test across the process boundary: the real child and
models time whisper.cpp's bundled `jfk.wav`, public domain and never committed, from its known
text, and each line's start must fall within a second of its pinned value. The clip's 18
distinct word pairs are under the sung check's floor, so the run also lists it as `little
heard`; and the check's verdict on its vocal stem, read in the test's own process through the
real `whisper-cli`, must hear the clip's own text whole and an invented one under the cutoff.
It skips unless the interpreter running it has the sync install, ffmpeg is on `PATH`, the
models are fetched, sync's and the transcribe tool's, and `jfk.wav` sits beside
`whisper-cli`. The parent runs under the same socket tripwire, so a pass
also proves the run made no network call. `samples/README.md` documents the same run by hand.

`tests/test_sy_hear_live.py` hears one short provider-timed track of a test library
through the real child with `--mode hear`. It finds the track at run time, never naming
one: the first MP3, in sorted order, beside a provider's timed `.lrc` and at most four
minutes long. The track and its `.lrc` are copied into the test's temporary folder and
heard there, so the library is only read. The test checks that the log's record agrees
with the sung check's rule, that the `.lrc` and the folder are left as they were, and
that a second run skips the track as heard. The library is the folder
`LYRICSMITH_TEST_LIBRARY` names; the test skips without one, when the live timing suite
would, or when that library holds no such track.
