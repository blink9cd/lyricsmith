"""One track, timed or skipped: the child's reply turned into its outcome and its .lrc.

A track planned with a kept transcript (an earlier text of it was not sung, and it is
no longer listed as such with that same text) is judged here first, with no child:
still not sung, it ends so at once; otherwise the child is handed the transcript and
aligns without hearing it again.
"""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Final

import sy_located  # noqa: F401 - puts the other tools and libraries on sys.path
import at_engine
import sy_engine
import sy_lrc
from lyrics_album import deferred_interrupt
from lyrics_heard import (
    Heard,
    judge_words,
    little_heard,
    not_sung,
    shown_share,
    words_of_text,
)
from lyricsmith_word_times import digest, drop_noted, lrc_digest
from sy_held import LOST_MAX
from sy_lines import Span, Timing, first_line_stretched, low_confidence, measure
from sy_lrc import lrc_seen
from sy_request import STATUS_TOO_LONG, NotSung, Reply, Request
from sy_text import Tokens, tokenize
from sy_types import (
    LRC_SUFFIX,
    MAX_TRACK_S,
    TEMP_PREFIX,
    UNTIMED_OUTCOMES,
    Action,
    Label,
    Outcome,
    Planned,
    TimedLrc,
    TrackResult,
    Whisper,
)
from sy_word_file import NO_FIT, Alignment, filled, unfilled, with_words

#: The note beneath a not-sung row judged on its kept transcript, with no child run.
REJUDGED: Final = "judged against what was heard before"
#: Beneath a track whose .lrc is not as planned when it would be written.
LRC_CHANGED: Final = (
    "its .lrc was added, changed, or removed during the run: left as it is"
)
#: Why a track wanted for its words alone got none, by how its text was heard; the
#: result's own first detail line follows it.
_NO_WORDS_AFTER: Final[Mapping[Outcome, str]] = MappingProxyType(
    {Outcome.NOT_SUNG: "not sung, ", Outcome.TOO_LONG: "text longer than the track"}
)


def time_or_skip(
    planned: Planned,
    model_dir: Path,
    label: Label,
    run: at_engine.Runner,
    *,
    whisper: Whisper,
    word_times: bool = False,
    notes: list[str] | None = None,
    intended: list[str] | None = None,
) -> TrackResult:
    """*planned*'s outcome, its ``.ttml`` settled: a stale one removed, a new one written.

    A ``.ttml`` of this tool's whose ``.lrc`` was changed or removed by hand is removed
    first, whatever is planned and with or without *word_times*, which asks for one
    beside each ``.lrc`` written. A track wanted for its words alone whose text was not
    sung, or is longer than the track, keeps its ``.lrc`` and gets no words.

    Each removal, or its warning, is added to *notes* as it is made, and heads the
    result's detail: a caller that a Ctrl-C leaves with no result still has them. The
    fingerprint of a ``.lrc`` is added to *intended* just before it is written, so that
    caller can tell this run's file from another program's.
    """
    said = [] if notes is None else notes
    aim = [] if intended is None else intended
    if planned.names_track:
        with deferred_interrupt():
            _drop(planned.audio, said)
    result = _time(planned, model_dir, label, run, whisper, word_times, said, aim)
    if planned.timed is not None and result.outcome in _NO_WORDS_AFTER:
        why = f"{_NO_WORDS_AFTER[result.outcome]}{''.join(result.detail[:1])}"
        result = unfilled(planned.audio, planned.timed, why)
    return replace(result, detail=(*said, *result.detail))


def _drop(audio: Path, notes: list[str]) -> None:
    """Remove *audio*'s stale ``.ttml`` and note it once, the caller holding Ctrl-C."""
    notes.extend(line for line in drop_noted(audio) if line not in notes)


def _lrc_landed(audio: Path, sha256: str) -> bool:
    """True when *audio*'s .lrc is there though its write failed, as a folder sync can.

    *sha256* is the fingerprint of the text written.
    """
    try:
        return lrc_digest(audio.with_suffix(LRC_SUFFIX)) == sha256
    except OSError:
        return False


def _lrc_moved(planned: Planned) -> TrackResult | None:
    """How a timing ends when *planned*'s .lrc is not as the plan saw it; None when it is.

    A person or a provider wrote or removed it since, so it is theirs: nothing is
    written, and the next run plans it as it is then.
    """
    try:
        seen = lrc_seen(planned.audio)
    except OSError as error:
        name = planned.audio.with_suffix(LRC_SUFFIX).name
        detail = f"{name}: {error.strerror or error}"
        return TrackResult(planned.audio, Outcome.ERROR_TEXT, (detail,))
    if seen == planned.lrc_seen:
        return None
    return TrackResult(planned.audio, Outcome.SKIP_LRC_CHANGED, (LRC_CHANGED,))


def _time(
    planned: Planned,
    model_dir: Path,
    label: Label,
    run: at_engine.Runner,
    whisper: Whisper,
    word_times: bool,
    notes: list[str],
    intended: list[str],
) -> TrackResult:
    """*planned*'s outcome: its skip, or the child run and the .lrc it gives.

    A track whose tags claim more than `MAX_TRACK_S` seconds is skipped with no child.
    The child hears the vocals with *whisper* before it aligns any text, unless the
    plan carries a kept transcript: that is judged first, with no child. It is given the
    line starts of a .lrc someone else timed, which the words then follow.
    """
    skipped = UNTIMED_OUTCOMES.get(planned.action)
    if skipped is not None:
        return TrackResult(
            planned.audio, skipped, (planned.detail,) if planned.detail else ()
        )
    if planned.transcript is not None:
        heard = judge_words(words_of_text(planned.lines), planned.transcript)
        if not_sung(heard):
            result = _not_sung(planned, heard, planned.transcript)
            return replace(result, detail=(*result.detail, REJUDGED))
    seconds = sy_engine.track_seconds(planned.audio)
    if seconds is not None and seconds > MAX_TRACK_S:
        # The child would hold the whole decoded track in memory; none is started.
        detail = f"{seconds:.0f} s, over the {MAX_TRACK_S} s cap"
        return TrackResult(planned.audio, Outcome.SKIP_LONG_TRACK, (detail,))
    tokens = tokenize(planned.lines)
    timed = planned.timed
    with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as work:
        request = Request(
            planned.audio,
            tokens.ids,
            model_dir,
            tokens.line_of,
            whisper.cli,
            whisper.model_dir,
            planned.transcript,
            starts_ms=None if timed is None or timed.ours else timed.stamps_ms,
        )
        aligned = sy_engine.align(request, Path(work), run, seconds)
    reply = aligned.reply
    if reply is None:
        return TrackResult(planned.audio, Outcome.ERROR_ALIGN, aligned.detail)
    if isinstance(reply, NotSung):
        return _not_sung(planned, reply.heard, reply.transcript)
    little = reply.heard.pairs if little_heard(reply.heard) else None
    if reply.status == STATUS_TOO_LONG:
        return TrackResult(planned.audio, Outcome.TOO_LONG, little_heard=little)
    if timed is not None:
        return _filled(planned.audio, timed, planned.lines, reply, label)
    result = _written(
        planned,
        tokens,
        reply.spans,
        reply.frame_seconds,
        label,
        word_times,
        notes,
        intended,
    )
    return replace(result, little_heard=little)


def _not_sung(planned: Planned, heard: Heard, transcript: str | None) -> TrackResult:
    """A text whisper-cli did not hear sung: no .lrc, the share, what was heard."""
    shown = shown_share(heard)
    detail = (f"{shown} of the {heard.pairs} word pairs heard are the text's",)
    return TrackResult(
        planned.audio, Outcome.NOT_SUNG, detail, share=shown, transcript=transcript
    )


def _measured(
    lines: tuple[str, ...], tokens: Tokens, spans: tuple[Span, ...], seconds: float
) -> Timing:
    """`measure` of *spans* over *lines*, *seconds* a frame, blank lines counted apart."""
    blank = sum(1 for line in lines if not line)
    return measure(tokens.line_of, spans, len(lines), seconds, blank=blank)


def _filled(
    audio: Path,
    timed: TimedLrc,
    lines: tuple[str, ...],
    reply: Reply,
    label: Label,
) -> TrackResult:
    """The end of a track wanted for its words alone; its ``.lrc`` is not written.

    Words that follow line times someone else gave are held back when no path fitted
    them, which loses None, or when following them cost over `LOST_MAX`.
    """
    if not timed.ours and (reply.lost is None or reply.lost > LOST_MAX):
        return unfilled(audio, timed, NO_FIT)
    spans, seconds = reply.spans, reply.frame_seconds
    timing = _measured(lines, tokenize(lines), spans, seconds)
    aligned = Alignment(lines, spans, seconds, timing.confidence)
    return filled(audio, timed, aligned, timing.starts, label)


def _written(
    planned: Planned,
    tokens: Tokens,
    spans: tuple[Span, ...],
    frame_seconds: float,
    label: Label,
    word_times: bool,
    notes: list[str],
    intended: list[str],
) -> TrackResult:
    """The checks on a good reply, then the .lrc written when they pass, then its words.

    A .lrc that is not as planned is left as it is (`_lrc_moved`), looked at just before
    the write; the instant between the two is still open.
    The old words go before the new are written, so a stop between them leaves none, not
    stale ones. They go though the write fails, since its folder's sync can fail with the
    new .lrc in place, and with Ctrl-C held from the write until they are gone.
    """
    timing = _measured(planned.lines, tokens, spans, frame_seconds)
    if low_confidence(timing):
        shown = f"{timing.confidence:.2f}"
        detail = (f"median line confidence {shown}",)
        return TrackResult(
            planned.audio, Outcome.LOW_CONFIDENCE, detail, confidence=shown
        )
    text = sy_lrc.lrc_text(label, planned.lines, timing.starts)
    sha256 = digest(text.encode("utf-8"))
    outcome = Outcome.RETIMED if planned.action is Action.RETIME else Outcome.TIMED
    first = sy_lrc.stamp(timing.starts[0]) if first_line_stretched(timing) else None
    result = TrackResult(
        planned.audio, outcome, first_line=first, unaligned=timing.unaligned
    )
    try:
        with deferred_interrupt():
            moved = _lrc_moved(planned)
            if moved is not None:
                return moved
            intended.append(sha256)
            try:
                sy_lrc.write_lrc(planned.audio, text)
            finally:
                _drop(planned.audio, notes)
    except OSError as error:
        if not _lrc_landed(planned.audio, sha256):
            return TrackResult(planned.audio, Outcome.ERROR_WRITE, (str(error),))
        detail = (f"its .lrc is in place, though its write failed: {error}",)
        return replace(
            result, outcome=Outcome.ERROR_WRITE, detail=detail, lrc_landed=True
        )
    if not word_times:
        return result
    aligned = Alignment(planned.lines, spans, frame_seconds, timing.confidence)
    return with_words(result, aligned, label, sha256)
