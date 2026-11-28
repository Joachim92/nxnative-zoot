"""NUP script --work-dir / WORK_DIR: the build folder is the folder given, as it is, and the IPA (or Mac app) defaults to the folder holding it; without it the
build folder is <title ID>_build in the NUP folder and the IPA is in the NUP folder. The provisional profile goes in <build folder>/profile (copied once from the
default place when --work-dir is new). The run stops at the prerequisite check; no game files, keys or Xcode needed."""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "dm/games"))
import game

spec = importlib.util.spec_from_file_location(
    "build_ipa_from_nup", REPO / "scripts/build_ipa_from_nup.py"
)
if spec is None or spec.loader is None:
    raise ImportError("scripts/build_ipa_from_nup.py")
nsp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nsp)

TID = game.all_games()[
    0
].title_id  # exercise paths with an available registered profile


def profile_ipa():
    profile = game.by_title(TID)
    assert profile, "no profile for the test game"
    return profile.get("ipa")


class Stop(Exception):
    pass


class WorkDir(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name).resolve()
        self.nsps = self.tmp / "nsps"
        self.nsps.mkdir()
        self.nup = self.nsps / "game.nup"

    def plan(self, *opts, setting=""):
        """What main decides before unpacking: DM_ROOT (the build folder) for a Mac build."""
        fam = {"base": self.nup, "updates": [], "dlc": [], "nup": mock.Mock()}
        args = nsp.parse_args([str(self.nsps), "--platform", "mac", *opts])
        said, seen = [], {}

        def stop(env, *a):
            seen.update(env)
            raise Stop()

        with (
            mock.patch.object(nsp, "apple_silicon", return_value=True),
            mock.patch.object(nsp, "find_repo", return_value=REPO),
            mock.patch.object(nsp, "nup_file", return_value=self.nup),
            mock.patch.object(nsp, "scan_nup", return_value=(TID, fam)),
            mock.patch.object(nsp, "nsp_versions", return_value={"v0": fam["base"]}),
            mock.patch.object(nsp, "WORK_DIR", setting),
            mock.patch.object(nsp, "check_prereqs", side_effect=stop),
            mock.patch.object(nsp, "say", side_effect=said.append),
        ):
            with self.assertRaises(Stop):
                nsp.main(args)
        return Path(seen["DM_ROOT"])

    def test_default(self):
        self.assertEqual(self.plan(), self.nsps / f"{TID:016X}_build")

    def test_setting_does_the_same(self):
        out = self.tmp / "elsewhere"
        self.assertEqual(self.plan(setting=str(out)), out)

    def test_profile_folder(self):
        args = lambda *o: nsp.parse_args([str(self.nsps), *o])
        default = self.nsps / f"{TID:016X}_build" / "profile"
        with (
            mock.patch.object(nsp, "WORK_DIR", ""),
            mock.patch.object(nsp, "PROFILE_OUT", ""),
            mock.patch.object(nsp, "say"),
        ):
            self.assertEqual(nsp.profile_folder(args(), self.nsps, TID), default)
            work = self.tmp / "w"
            self.assertEqual(
                nsp.profile_folder(args("--work-dir", str(work)), self.nsps, TID),
                work / "profile",
            )
            self.assertFalse(work.exists())  # no profile to migrate: nothing is made
            elsewhere = self.tmp / "p"
            self.assertEqual(
                nsp.profile_folder(
                    args("--work-dir", str(work), "--profile-out", str(elsewhere)),
                    self.nsps,
                    TID,
                ),
                elsewhere,
            )
            # the setting does the same as the option
            with mock.patch.object(nsp, "WORK_DIR", str(work)):
                self.assertEqual(
                    nsp.profile_folder(args(), self.nsps, TID), work / "profile"
                )

    def test_the_builds_own_profile_is_not_taken_as_registered(self):
        # a provisional or derived profile in the folder this script writes them to, reached through DM_GAMES_DIR (the bring-up recipe the script prints; DM_GAMES_FIRST as a
        # derived build sets it): main took it for a registered one, and derived it onto itself (Chained Echoes)
        own, ipa = self.nsps / f"{TID:016X}_build" / "profile", profile_ipa()
        (own / f"{TID:016X}").mkdir(parents=True)
        mine = game.by_title(TID)
        assert mine, "no profile for the test game"
        text = (mine.dir / "game.tsv").read_text(encoding="utf-8")
        (own / f"{TID:016X}" / "game.tsv").write_text(
            text.replace(f"ipa\t{ipa}\n", "ipa\tOwnCopy.ipa\n"), encoding="utf-8"
        )
        with (
            mock.patch.dict(
                os.environ, {"DM_GAMES_DIR": str(own), "DM_GAMES_FIRST": "1"}
            ),
            mock.patch.object(nsp, "PROFILE_OUT", ""),
        ):
            found = game.by_title(TID)
            assert found
            self.assertEqual(
                found.get("ipa"), "OwnCopy.ipa"
            )  # what the lookup finds without the rule
            self.assertIn(
                own,
                nsp.own_profile_folders(
                    nsp.parse_args([str(self.nsps)]), self.nsps, TID
                ),
            )
            self.assertIn(
                own,
                nsp.own_profile_folders(
                    nsp.parse_args([str(self.nsps), "--work-dir", str(self.tmp / "w")]),
                    self.nsps,
                    TID,
                ),
            )  # a profile from before --work-dir too
            self.assertEqual(
                self.plan(), self.nsps / f"{TID:016X}_build"
            )  # dm/games' profile, not the own copy

    def test_profile_migrates_once_and_keeps_the_original(self):
        old = self.nsps / f"{TID:016X}_build" / "profile" / f"{TID:016X}"
        old.mkdir(parents=True)
        (old / "game.tsv").write_text("old")
        work = self.tmp / "w"
        with (
            mock.patch.object(nsp, "WORK_DIR", ""),
            mock.patch.object(nsp, "PROFILE_OUT", ""),
            mock.patch.object(nsp, "say"),
        ):
            got = nsp.profile_folder(
                nsp.parse_args([str(self.nsps), "--work-dir", str(work)]),
                self.nsps,
                TID,
            )
            self.assertEqual(got, work / "profile")
            self.assertEqual((got / f"{TID:016X}" / "game.tsv").read_text(), "old")
            self.assertEqual(
                (old / "game.tsv").read_text(), "old"
            )  # the original stays
            (got / f"{TID:016X}" / "game.tsv").write_text("edited")
            (old / "game.tsv").write_text("newer old")
            nsp.profile_folder(
                nsp.parse_args([str(self.nsps), "--work-dir", str(work)]),
                self.nsps,
                TID,
            )
            self.assertEqual(
                (got / f"{TID:016X}" / "game.tsv").read_text(), "edited"
            )  # a profile there is not overwritten
            other = self.tmp / "x"
            (other / "profile").mkdir(parents=True)
            nsp.profile_folder(
                nsp.parse_args([str(self.nsps), "--work-dir", str(other)]),
                self.nsps,
                TID,
            )
            self.assertEqual(
                list((other / "profile").iterdir()), []
            )  # a folder that already has a profile is left alone


if __name__ == "__main__":
    unittest.main()
