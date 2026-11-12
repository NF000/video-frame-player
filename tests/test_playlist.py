"""播放列表：自然排序、递归扫描容错与列表状态机的回归测试。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from player.engine import SUPPORTED_SUFFIXES
from player.playlist import (
    Playlist, PlaylistError, natural_key, scan_folder,
)


class NaturalKeyTests(unittest.TestCase):
    def test_ep2_before_ep10(self) -> None:
        self.assertLess(
            natural_key(Path("ep2.mp4")),
            natural_key(Path("ep10.mp4")),
        )

    def test_case_insensitive(self) -> None:
        self.assertEqual(
            natural_key(Path("EP2.MP4")),
            natural_key(Path("ep2.mp4")),
        )

    def test_multi_digit_numbers(self) -> None:
        names = ["ep1.mp4", "ep2.mp4", "ep10.mp4", "ep20.mp4"]
        ordered = sorted((Path(n) for n in names), key=natural_key)
        self.assertEqual([p.name for p in ordered], names)

    def test_directory_groups_do_not_interleave(self) -> None:
        root = Path("root")
        keys = [
            natural_key(Path("root/season1/ep1.mp4"), root),
            natural_key(Path("root/season1/ep2.mp4"), root),
            natural_key(Path("root/season1/ep10.mp4"), root),
            natural_key(Path("root/season2/ep1.mp4"), root),
        ]
        self.assertEqual(keys, sorted(keys))

    def test_without_root_only_filename_matters(self) -> None:
        self.assertEqual(
            natural_key(Path("a/season1/ep2.mp4")),
            natural_key(Path("b/season2/ep2.mp4")),
        )


class ScanFolderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._touch(self.root / "ep2.mp4")
        self._touch(self.root / "ep10.mkv")
        self._touch(self.root / "notes.txt")
        self._touch(self.root / "season1" / "ep1.avi")
        self._touch(self.root / "season1" / "ep3.mp4")
        self._touch(self.root / "season2" / "ep1.mp4")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @staticmethod
    def _touch(path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")

    def test_recursive_scan_finds_all_videos_in_path_order(self) -> None:
        items = scan_folder(self.root)
        self.assertEqual(
            [p.relative_to(self.root).as_posix() for p in items],
            [
                "ep2.mp4", "ep10.mkv",
                "season1/ep1.avi", "season1/ep3.mp4",
                "season2/ep1.mp4",
            ],
        )

    def test_non_recursive_only_current_level(self) -> None:
        items = scan_folder(self.root, recursive=False)
        self.assertEqual([p.name for p in items], ["ep2.mp4", "ep10.mkv"])

    def test_non_video_suffixes_are_ignored(self) -> None:
        items = scan_folder(self.root)
        self.assertFalse(any(p.suffix == ".txt" for p in items))

    def test_custom_suffix_set(self) -> None:
        items = scan_folder(self.root, suffixes=frozenset({".txt"}))
        self.assertEqual([p.name for p in items], ["notes.txt"])

    def test_hidden_and_cache_dirs_are_skipped(self) -> None:
        self._touch(self.root / ".hidden" / "secret.mp4")
        self._touch(self.root / "node_modules" / "pkg.mp4")
        self._touch(self.root / "__pycache__" / "cached.mp4")
        items = scan_folder(self.root)
        self.assertFalse(any(".hidden" in p.parts for p in items))
        self.assertFalse(any("node_modules" in p.parts for p in items))
        self.assertFalse(any("__pycache__" in p.parts for p in items))

    def test_uppercase_suffix_is_accepted(self) -> None:
        self._touch(self.root / "ZZZ.MP4")
        names = [p.name for p in scan_folder(self.root, recursive=False)]
        self.assertIn("ZZZ.MP4", names)

    def test_missing_folder_raises_playlist_error(self) -> None:
        with self.assertRaises(PlaylistError):
            scan_folder(self.root / "does-not-exist")

    def test_unreadable_root_raises_playlist_error(self) -> None:
        with patch("player.playlist.os.scandir", side_effect=OSError("denied")):
            with self.assertRaises(PlaylistError):
                scan_folder(self.root)

    def test_walk_error_is_collected_not_fatal(self) -> None:
        errors: list[str] = []

        def fake_walk(_root, onerror=None, followlinks=False):
            if onerror is not None:
                onerror(OSError("one bad branch"))
            yield str(self.root), [], ["ep2.mp4"]

        with patch("player.playlist.os.walk", side_effect=fake_walk):
            items = scan_folder(self.root, errors=errors)
        self.assertEqual([p.name for p in items], ["ep2.mp4"])
        self.assertEqual(len(errors), 1)

    def test_default_suffixes_match_engine_whitelist(self) -> None:
        self.assertTrue(SUPPORTED_SUFFIXES.issubset({".mp4", ".mkv", ".avi"}))


class PlaylistStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.items = [Path("root/a.mp4"), Path("root/b.mp4"), Path("root/c.mp4")]
        self.playlist = Playlist()
        self.playlist.load(self.items, start=1, root="root")

    def test_load_sets_index_and_root(self) -> None:
        self.assertEqual(self.playlist.size, 3)
        self.assertEqual(self.playlist.index, 1)
        self.assertEqual(self.playlist.current(), self.items[1])

    def test_out_of_range_start_falls_back_to_zero(self) -> None:
        playlist = Playlist()
        playlist.load(self.items, start=99)
        self.assertEqual(playlist.index, 0)

    def test_empty_list_has_negative_index(self) -> None:
        playlist = Playlist()
        playlist.load([])
        self.assertEqual(playlist.index, -1)
        self.assertTrue(playlist.is_empty())
        self.assertIsNone(playlist.current())

    def test_next_and_previous_respect_bounds(self) -> None:
        self.assertEqual(self.playlist.next(), self.items[2])
        self.assertIsNone(self.playlist.next())
        self.assertEqual(self.playlist.index, 2)
        self.assertEqual(self.playlist.previous(), self.items[1])
        self.assertEqual(self.playlist.previous(), self.items[0])
        self.assertIsNone(self.playlist.previous())
        self.assertEqual(self.playlist.index, 0)

    def test_set_index_out_of_range_does_not_change_state(self) -> None:
        self.assertIsNone(self.playlist.set_index(-1))
        self.assertIsNone(self.playlist.set_index(50))
        self.assertEqual(self.playlist.index, 1)

    def test_has_next_and_previous(self) -> None:
        self.assertTrue(self.playlist.has_next())
        self.assertTrue(self.playlist.has_previous())
        self.playlist.set_index(0)
        self.assertFalse(self.playlist.has_previous())
        self.playlist.set_index(2)
        self.assertFalse(self.playlist.has_next())

    def test_rel_name_shows_hierarchy(self) -> None:
        playlist = Playlist()
        playlist.load([Path("root/season1/ep2.mp4")], root="root")
        self.assertEqual(
            playlist.rel_name(Path("root/season1/ep2.mp4")),
            "season1/ep2.mp4",
        )

    def test_rel_name_falls_back_to_filename(self) -> None:
        playlist = Playlist()
        playlist.load([Path("root/season1/ep2.mp4")], root="root")
        self.assertEqual(playlist.rel_name(Path("elsewhere/x.mp4")), "x.mp4")

    def test_items_returns_a_copy(self) -> None:
        copy = self.playlist.items
        copy.clear()
        self.assertEqual(self.playlist.size, 3)

    def test_clear_resets_everything(self) -> None:
        self.playlist.clear()
        self.assertTrue(self.playlist.is_empty())
        self.assertIsNone(self.playlist.root)
        self.assertEqual(self.playlist.index, -1)


if __name__ == "__main__":
    unittest.main()
