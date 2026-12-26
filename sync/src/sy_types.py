"""Shared names for the sync tool: labels, actions, outcomes, records and exit codes.

Every other module here imports from this one. Pure: nothing here reads or writes a file.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

import sy_located  # noqa: F401 - puts the shared libraries on sys.path
from lyricsmith_embed import (
    EmbedResult as EmbedResult,
    EmbedStop as EmbedStop,
)
from lyricsmith_stems import (
    DEMUCS_BAG as DEMUCS_BAG,
    DEMUCS_WEIGHTS as DEMUCS_WEIGHTS,
    DEMUXERS as DEMUXERS,
    MAX_TRACK_S as MAX_TRACK_S,
    MODEL_RATE as MODEL_RATE,
)

#: The header line that marks a .lrc as this tool's own. This tool only writes it and reads
#: it back only through album's `machine_label`, which compares it stripped at both ends.
MACHINE_BY_LINE: Final = "[by:machine timed]"
#: The tool's name as its [re:] line gives it.
TOOL_LABEL: Final = "lyricsmith sync"
#: The prefix of the temporary folder each track's child process works in.
TEMP_PREFIX: Final = ".lyricsmith-"
LRC_SUFFIX: Final = ".lrc"
#: What `sy_lrc.lrc_seen` says of a .lrc name that holds none.
NO_LRC: Final = "absent"
TXT_SUFFIX: Final = ".txt"
#: The wav2vec2 weights, under the name torchaudio's loader looks for in a model folder.
WAV2VEC2_FILE: Final = "wav2vec2_fairseq_base_ls960_asr_ls960.pth"
#: whisper-cli's bound in the child, a minute plus half the track's decoded length. It
#: ran a median 7.8 s a track on the test library, about 0.036 of the track's length,
#: model load included: half the length leaves over ten times that. The parent's bound
#: on the whole child adds the same on top of its own.
WHISPER_BASE_S: Final = 60.0
WHISPER_PER_SECOND: Final = 0.5
#: --extensions when none is given: comma-separated, as the option takes them.
DEFAULT_EXTENSIONS: Final = "mp3"

EXIT_OK, EXIT_FAILED, EXIT_SETUP = 0, 1, 2
#: A Ctrl-C while timing: the shell's code for a run stopped by SIGINT.
EXIT_INTERRUPTED: Final = 130


class SetupError(Exception):
    """A problem found before any track is touched; the run exits 2."""


class Action(enum.Enum):
    """What the plan does with one track; the dry run prints the value."""

    TIME = "time"
    RETIME = "re-time"
    #: Timed already, by anyone, with no word times: aligned again for those alone.
    FILL = "add word times"
    SKIP_TIMED = "skip: already timed"
    SKIP_NO_TEXT = "skip: no untimed text"
    SKIP_UNTIMED_LRC = "skip: untimed .lrc (fetch lyrics first)"
    SKIP_LINKED = "skip: linked"
    SKIP_BY_HAND = "skip: listed for timing by hand"
    SKIP_NOT_SUNG = "skip: listed as not sung"
    SKIP_NO_WORDS = "skip: listed as no word times"
    ERROR_TEXT = "ERROR text"
    ERROR_AUDIO = "ERROR audio"


class Outcome(enum.Enum):
    """How one track ended; its summary row prints the value."""

    TIMED = "timed"
    RETIMED = "re-timed"
    WORDS_ADDED = "word times added"
    #: Aligned for its words alone, and none were written; its .lrc is as it was.
    NO_WORDS = "no word times"
    SKIP_TIMED = Action.SKIP_TIMED.value
    SKIP_NO_TEXT = Action.SKIP_NO_TEXT.value
    SKIP_UNTIMED_LRC = Action.SKIP_UNTIMED_LRC.value
    SKIP_LINKED = Action.SKIP_LINKED.value
    SKIP_BY_HAND = Action.SKIP_BY_HAND.value
    SKIP_NOT_SUNG = Action.SKIP_NOT_SUNG.value
    SKIP_NO_WORDS = Action.SKIP_NO_WORDS.value
    SKIP_LONG_TRACK = "skip: track too long"
    #: The .lrc is not as planned, so it is left; the next run plans it afresh.
    SKIP_LRC_CHANGED = "skip: .lrc changed during the run"
    TOO_LONG = "skip: text longer than the track"
    LOW_CONFIDENCE = "low confidence: time by hand"
    #: whisper-cli heard the vocals, and too little of what it heard is the text.
    NOT_SUNG = "not sung: left untimed"
    ERROR_TEXT = Action.ERROR_TEXT.value
    ERROR_AUDIO = Action.ERROR_AUDIO.value
    ERROR_ALIGN = "ERROR align"
    ERROR_WRITE = "ERROR write"


#: Each planned action that times nothing, and the outcome it ends as.
UNTIMED_OUTCOMES: Final[Mapping[Action, Outcome]] = MappingProxyType(
    {
        Action.SKIP_TIMED: Outcome.SKIP_TIMED,
        Action.SKIP_NO_TEXT: Outcome.SKIP_NO_TEXT,
        Action.SKIP_UNTIMED_LRC: Outcome.SKIP_UNTIMED_LRC,
        Action.SKIP_LINKED: Outcome.SKIP_LINKED,
        Action.SKIP_BY_HAND: Outcome.SKIP_BY_HAND,
        Action.SKIP_NOT_SUNG: Outcome.SKIP_NOT_SUNG,
        Action.SKIP_NO_WORDS: Outcome.SKIP_NO_WORDS,
        Action.ERROR_TEXT: Outcome.ERROR_TEXT,
        Action.ERROR_AUDIO: Outcome.ERROR_AUDIO,
    }
)
#: The outcomes that wrote a .lrc.
WRITTEN: Final = frozenset({Outcome.TIMED, Outcome.RETIMED})
#: The outcomes that make the run exit 1. A low-confidence track and a text not sung
#: stay exit 0 on the CLI; the Dock manifest maps both to its ``look`` count and badge.
FAILED: Final = frozenset(
    {Outcome.ERROR_TEXT, Outcome.ERROR_AUDIO, Outcome.ERROR_ALIGN, Outcome.ERROR_WRITE}
)


@dataclass(frozen=True)
class TimedLrc:
    """A timed .lrc, as planned: each line's stamp, its fingerprint, and whose it is."""

    stamps_ms: tuple[int, ...]
    sha256: str
    #: Whether this tool timed it. The words follow the stamps of one it did not.
    ours: bool = True


@dataclass(frozen=True)
class Planned:
    """One track's planned action, the lines it would time, and why it is refused."""

    audio: Path
    action: Action
    lines: tuple[str, ...] = ()
    detail: str = ""
    #: What whisper-cli heard of the track when its earlier text was found not sung,
    #: kept so a changed text is judged against it rather than heard again.
    transcript: str | None = None
    #: The .lrc whose words alone are wanted, for `Action.FILL`; else None.
    timed: TimedLrc | None = None
    #: Whether the row names one track with its own .lrc, so the .ttml beside it is
    #: judged: not a folder, a link, no regular file, or a second claimant of a .lrc.
    names_track: bool = True
    #: What the plan was made from at the .lrc's name, as `sy_lrc.lrc_seen` says it: a
    #: write goes ahead only while the same is there.
    lrc_seen: str = NO_LRC


@dataclass(frozen=True)
class TrackResult:
    """How one track ended, with what its row says beneath it."""

    audio: Path
    outcome: Outcome
    detail: tuple[str, ...] = ()
    #: The first line's stamp, when that line is stretched and should be checked by ear.
    first_line: str | None = None
    #: How many non-blank lines had nothing to align and took a neighboring line's stamp.
    unaligned: int = 0
    #: A low-confidence track's median line confidence, as its row prints it.
    confidence: str | None = None
    #: A text not sung: the share of what was heard that is the text's, as printed.
    share: str | None = None
    #: The distinct word pairs whisper-cli heard, when too few to judge the text.
    little_heard: int | None = None
    #: A text not sung: what whisper-cli heard, which --heard-dir keeps.
    transcript: str | None = None
    #: Why word times were asked for and none written, when the next run would end so
    #: too: --by-hand-list keeps it.
    no_words: str | None = None
    #: Whether the track's .lrc was written though its outcome is a failure.
    lrc_landed: bool = False


def wrote_lrc(result: TrackResult) -> bool:
    """True when *result*'s track gained or changed its .lrc."""
    return result.outcome in WRITTEN or result.lrc_landed


@dataclass(frozen=True)
class Whisper:
    """What the child hears a track's vocals with: whisper-cli, and its models' folder."""

    cli: Path
    model_dir: Path


@dataclass(frozen=True)
class Options:
    """The parsed command line."""

    mode: str
    path: Path | None
    extensions: frozenset[str]
    embed: bool
    overwrite: bool
    dry_run: bool
    model_dir: Path
    #: The folder holding the transcribe tool's whisper models, absolute.
    whisper_model_dir: Path
    #: The --by-hand-list file, absolute; None when the option is not given.
    by_hand_list: Path | None = None
    #: The --heard-dir folder, absolute; None when the option is not given.
    heard_dir: Path | None = None
    #: The whisper model a hearing hears with, its file name; None for the default.
    whisper_model: str | None = None
    #: Whether a run prints `track <n> of <total>` after each finished track's rows.
    progress_lines: bool = False
    #: Whether a run keeps its own per-track record (`sy_record`), as the Dock asks.
    record: bool = False
    #: Whether a run writes each timed track's word times as a .ttml too.
    word_times: bool = False
    #: The --changed-list file, absolute; None when the option is not given.
    changed_list: Path | None = None
    #: Optional whisper-cli executable path overriding PATH lookup.
    whisper_cli: Path | None = None


@dataclass(frozen=True)
class Label:
    """The versions the [re:] line names, read at run time."""

    tool: str
    demucs: str
    torchaudio: str
