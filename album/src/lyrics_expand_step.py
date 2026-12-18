"""An expansion's per-track step: the staged, re-timed text written over the machine-timed one.

`expand_step`, bound to its `ExpandPlan`, is the `lyrics_run.TrackStep` ``--mode
expand`` passes to `lyrics_run.run_album`, so an expansion shares a run's lock, backup
barrier, error boundary, per-track record, changed list and undo, as a paste does
(`lyrics_paste_step`). The mode judged the staged ``.lrc`` before the run
(`lyrics_expand.judge_staged`); the step reads the track's text again under the lock,
and a track no longer one the staged text only adds copies to is its error
(`lyrics_fix_text.TextChangedError`), nothing changed. Otherwise the staged lyrics are
written through the run's own write (`lyrics_write_answer.write_answer`), afresh, so
the old frames give way: the timed frame and the untimed frame both hold the expanded
text (for expanded tracks alone), and the ``.lrc`` is the staged file's
bytes, its machine label kept (`lyrics_expand.write_staged`). The outcome records the
source machine timed and no provider asked. Never a removal.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from lyrics_expand import (
    StagedLrc,
    judge_staged,
    machine_timed_text,
    write_staged,
)
from lyrics_fix_text import TextChangedError
from lyrics_held import read_held
from lyrics_model import FetchResult, Source
from lyrics_records import ErrorStage, ManifestTrack, TrackBefore, TrackOutcome
from lyrics_run import track_query
from lyrics_write_answer import write_answer

if TYPE_CHECKING:
    from lyrics_outcomes import TrackState
    from lyrics_run import TrackContext


@dataclass(frozen=True)
class ExpandPlan:
    """What the expansion settled before its run: the staged file it judged."""

    staged: StagedLrc


def expand_step(
    plan: ExpandPlan,
    ctx: TrackContext,
    track: ManifestTrack,
    before: TrackBefore,
    state: TrackState,
) -> TrackOutcome:
    """Write the staged text to one backed-up track, its guard read again first.

    Bound to *plan* (`functools.partial`), it is a `lyrics_run.TrackStep`.
    """
    path, stages, lang = ctx.album / track.path, ctx.stages, ctx.options.lang
    tags = stages.read_tags(path)
    state.query = query = track_query(tags, path)
    state.stage = ErrorStage.SIDECAR
    state.held_kind = read_held(stages, ctx.album, path, tags.frames, lang)
    taken = judge_staged(machine_timed_text(ctx.album, path), plan.staged)
    if isinstance(taken, str):
        raise TextChangedError(taken)
    state.result = FetchResult(taken, Source.MACHINE_TIMED, query, ())
    writer = partial(write_staged, plan.staged.data)
    staged_ctx = dataclasses.replace(
        ctx, stages=dataclasses.replace(stages, write_sidecar=writer)
    )
    return write_answer(
        staged_ctx, path, before, tags, taken, state, afresh=True, sidecar=True
    )
