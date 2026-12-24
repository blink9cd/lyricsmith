"""What dropping a folder on the Lyricsmith app queues, through the kit's real queue.

Each run enqueues only: no job is run. The library is a temporary folder, named as the
Settings window would name it, and so is the home, so no real music is read.
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

_DOCK_DIR = Path(__file__).resolve().parents[1]
if str(_DOCK_DIR) not in sys.path:
    sys.path.insert(0, str(_DOCK_DIR))

import dock  # noqa: E402 - sibling module puts dock_kit on sys.path
import dk_drain  # noqa: E402 - on sys.path once dock is imported
import dk_expand  # noqa: E402 - on sys.path once dock is imported
import dk_manifest  # noqa: E402 - on sys.path once dock is imported
import dk_settings_values  # noqa: E402 - on sys.path once dock is imported
import dk_spool  # noqa: E402 - on sys.path once dock is imported
import dock_kit  # noqa: E402 - on sys.path once dock is imported
import library_walk  # noqa: E402 - on sys.path once dock is imported


class DropTest(unittest.TestCase):
    """An album drop is one job; an artist or library drop is one job per album."""

    def setUp(self) -> None:
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home, self.library = base / "home", base / "Library"
        self.outside = base / "Downloads"
        self.state = dk_spool.state_dir("lyricsmith", self.home)
        dk_spool.make_private_dir(self.state)
        dk_settings_values.write_values(self.state, {"library_path": str(self.library)})

    def track(self, root: Path, *parts: str) -> Path:
        """Create an empty track at *parts* under *root*; the folder holding it."""
        path = root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        return path.parent

    def queued(self, *items: Path) -> list[Path]:
        """Drop *items* through the entry's own main; what is waiting afterward."""

        def kit_main(
            argv: list[str],
            *,
            manifest: Path,
            entry: Path,
            albums: dk_expand.AlbumFinder,
        ) -> int:
            real = dock_kit.real_seams()
            seams = dk_drain.Seams(
                run_item=real.run_item,
                notify=lambda _argv: 0,
                clock_ns=real.clock_ns,
                now_iso=real.now_iso,
            )
            return dock_kit.main(
                argv,
                manifest=manifest,
                entry=entry,
                home=self.home,
                seams=seams,
                albums=albums,
            )

        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            dock.main(
                ["--mode", "enqueue", "--items", *map(str, items)], kit_main=kit_main
            )
        return [job.item for job in dk_spool.pending(self.state) if job.item]

    def test_the_manifest_names_its_tracks_and_its_library(self) -> None:
        accepts = dk_manifest.load_manifest(dock.MANIFEST).accepts
        self.assertEqual(accepts.expand, "albums")
        self.assertEqual(accepts.album_extensions, accepts.extensions)
        self.assertEqual(accepts.library_setting, "library_path")

    def test_the_default_library_is_the_settings_hint(self) -> None:
        settings = dk_manifest.load_manifest(dock.MANIFEST).settings
        hints = {entry.key: entry.default_hint for entry in settings}
        self.assertEqual(hints["library_path"], library_walk.DEFAULT_LIBRARY)

    def test_an_album_is_one_job_wherever_it_is(self) -> None:
        for root in (self.library, self.outside):
            album = self.track(root, "Artist", "Double", "Disc 1", "1.mp3").parent
            self.track(root, "Artist", "Double", "Disc 2", "1.mp3")
            with self.subTest(root=root.name):
                self.assertEqual(self.queued(album)[-1:], [album])
        self.assertEqual(len(dk_spool.pending_names(self.state)), 2)

    def test_an_artist_is_one_job_per_album(self) -> None:
        one = self.track(self.library, "Artist", "One", "1.mp3")
        two = self.track(self.library, "Artist", "Two", "Side A", "1.mp3").parent
        self.track(self.library, "Artist", "stray.mp3")
        self.assertEqual(self.queued(one.parent), [one, two])

    def test_the_library_is_one_job_per_album(self) -> None:
        second = self.track(self.library, "B", "Two", "1.mp3")
        first = self.track(self.library, "A", "One", "1.mp3")
        self.assertEqual(self.queued(self.library), [first, second])

    def test_a_dropped_track_is_one_job_for_that_track(self) -> None:
        track = self.track(self.library, "Artist", "One", "1.mp3") / "1.mp3"
        self.assertEqual(self.queued(track), [track])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
