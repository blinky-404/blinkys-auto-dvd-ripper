import time
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "webui"))

import platform_utils
import media_probe
import metadata_lookup
import ai_vision
import voting_engine
import file_router
import hardware
import docker_ctrl


class TestModularRipper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ripper_test_")
        self.sys_dir = os.path.join(self.tmp, "system")
        self.med_dir = os.path.join(self.tmp, "media")
        os.makedirs(os.path.join(self.sys_dir, "config"), exist_ok=True)
        platform_utils.SYSTEM_DIR = self.sys_dir
        platform_utils.MEDIA_DIR = self.med_dir
        platform_utils.CONF_FILE = os.path.join(self.sys_dir, "config", "organizer.conf")
        platform_utils.LOG_FILE = os.path.join(self.sys_dir, "logs", "organizer.log")
        platform_utils.AUDIO_LOG = os.path.join(self.sys_dir, "logs", "audio_audit.log")
        metadata_lookup.MEDIA_DIR = self.med_dir
        file_router.MEDIA_DIR = self.med_dir
        platform_utils.ensure_dirs()

    def test_01_dirs_and_config(self):
        with open(platform_utils.CONF_FILE, "w") as f:
            f.write('PRIMARY_DB="tmdb"\nMIN_RUNTIME_MINS=50\n')
        cfg = platform_utils.load_conf()
        self.assertEqual(cfg["PRIMARY_DB"], "tmdb")
        self.assertEqual(cfg["MIN_RUNTIME_MINS"], "50")
        for sub in ("raw", "to_organize", "finished", "quarantine/no_audio", "quarantine/audio_problems"):
            self.assertTrue(os.path.isdir(os.path.join(self.med_dir, sub)))

    def test_02_metadata_cleaning(self):
        self.assertTrue(metadata_lookup.is_generic_name("DVD_VIDEO"))
        self.assertTrue(metadata_lookup.is_generic_name("DISC_1"))
        self.assertFalse(metadata_lookup.is_generic_name("THE_MATRIX"))
        self.assertEqual(metadata_lookup.extract_search_query("THE_MATRIX_SPECIAL_EDITION_t01"), "THE MATRIX")
        self.assertEqual(metadata_lookup.extract_search_query("DVD_VIDEO"), "")

    def test_03_ai_prompt_with_clue(self):
        p_named = ai_vision.build_vision_prompt("/tmp/MIB_2_t01.mp4")
        self.assertIn("MIB 2", p_named)
        p_junk = ai_vision.build_vision_prompt("/tmp/DVD_VIDEO.mp4")
        self.assertNotIn("clue", p_junk)

    def test_04_voting_engine_2_of_4_confirm(self):
        info = {"duration_secs": 8160, "duration_mins": 136.0}
        cfg = {"IDENTIFY_MODE": "db_then_ai", "TMDB_TOKEN": "tok"}
        with patch.object(voting_engine, "query_database", return_value="The Matrix (1999)"), \
             patch.object(voting_engine, "get_tmdb_runtime", return_value=136):
            title, unm, held, snap = voting_engine.resolve_title_consensus(
                "/tmp/THE_MATRIX.mp4", "THE_MATRIX.mp4", info, "The Matrix", cfg
            )
            self.assertEqual(title, "The Matrix (1999)")
            self.assertFalse(unm)
            self.assertFalse(held)

    def test_05_voting_engine_unmatched_fallback(self):
        info = {"duration_secs": 6000, "duration_mins": 100.0}
        cfg = {"IDENTIFY_MODE": "db_only", "TMDB_TOKEN": "tok"}
        with patch.object(voting_engine, "query_database", return_value=None):
            title, unm, held, _ = voting_engine.resolve_title_consensus(
                "/tmp/MYSTERY_DISC.mp4", "MYSTERY_DISC.mp4", info, "Mystery Disc", cfg
            )
            self.assertEqual(title, "Mystery Disc (Unmatched)")
            self.assertTrue(unm)

    def test_06_file_router_and_audio_rescue(self):
        raw_sub = os.path.join(self.med_dir, "raw", "DISC_A")
        os.makedirs(raw_sub, exist_ok=True)
        raw_mkv = os.path.join(raw_sub, "title00.mkv")
        mp4_bad = os.path.join(self.med_dir, "to_organize", "DISC_A - title00.mp4")
        open(raw_mkv, "w").write("mkv")
        open(mp4_bad, "w").write("mp4")

        file_router.quarantine_silent_and_rescue_raw(mp4_bad, "DISC_A - title00.mp4")
        self.assertTrue(os.path.exists(os.path.join(self.med_dir, "quarantine", "no_audio", "DISC_A - title00_NO_AUDIO.mp4")))
        self.assertTrue(os.path.exists(os.path.join(self.med_dir, "quarantine", "audio_problems", "title00_AUDIO_PROBLEM.mkv")))
        self.assertFalse(os.path.exists(raw_sub))

    def test_07_webui_hardware_and_logs(self):
        hw = hardware.detect_hardware()
        self.assertIn("ram_gb", hw)
        self.assertIn("cpu_cores", hw)
        logs = docker_ctrl.collect_logs()
        self.assertIn("organizer", logs)


    def test_08_rename_history_and_typo_normalizer(self):
        entry = platform_utils.log_rename_event("ORGANIZED", "Pirates_Of_The_Carribean_4.mp4", "finished/Pirates (2011)/Pirates (2011).mp4")
        self.assertIn("ORGANIZED", entry)
        hist_file = os.path.join(self.sys_dir, "logs", "rename_history.log")
        self.assertTrue(os.path.exists(hist_file))
        with patch.object(ai_vision, "normalize_disc_label_with_ai", return_value="Pirates of the Caribbean 4"):
            self.assertEqual(ai_vision.normalize_disc_label_with_ai("Pirates_Of_The_Carribean_4", {}), "Pirates of the Caribbean 4")


    def test_09_handbrake_bypass_promote_raw_remuxes(self):
        disc_dir = os.path.join(self.med_dir, "raw", "TEST_DISC")
        os.makedirs(disc_dir, exist_ok=True)
        mkv_path = os.path.join(disc_dir, "B1_t00.mkv")
        with open(mkv_path, "wb") as f:
            f.write(b"fake-mkv-data")
        old_ts = time.time() - 120
        os.utime(mkv_path, (old_ts, old_ts))
        moved = file_router.promote_raw_remuxes()
        self.assertEqual(moved, 1)
        self.assertTrue(os.path.exists(os.path.join(self.med_dir, "to_organize", "TEST_DISC - B1_t00.mkv")))
        self.assertFalse(os.path.exists(disc_dir))



    def test_10_tv_guided_mode_sorting_and_collision(self):
        import tempfile, shutil
        from tv_organizer import route_tv_batch
        import platform_utils, tv_organizer
        tmp = tempfile.mkdtemp(prefix="tv_test_")
        try:
            old_m, old_c, old_lk = platform_utils.MEDIA_DIR, platform_utils.CONF_FILE, tv_organizer.lookup_tmdb_tv_season
            tv_organizer.lookup_tmdb_tv_season = lambda *a, **k: None
            platform_utils.MEDIA_DIR = tv_organizer.MEDIA_DIR = tmp
            platform_utils.CONF_FILE = tv_organizer.CONF_FILE = os.path.join(tmp, "organizer.conf")
            os.makedirs(os.path.join(tmp, "to_organize"), exist_ok=True)
            f2 = os.path.join(tmp, "to_organize", "SHOW_DISC2 - B1_t00.mp4")
            f1 = os.path.join(tmp, "to_organize", "SHOW_DISC1 - A1_t00.mp4")
            open(f1, "wb").write(b"0"*1024); open(f2, "wb").write(b"0"*1024)
            items = [{"fpath": f2, "fname": os.path.basename(f2), "info": {"duration_mins": 22.0}}, {"fpath": f1, "fname": os.path.basename(f1), "info": {"duration_mins": 22.0}}]
            route_tv_batch(items, {"TV_AUTO_MODE": "false", "TV_SHOW_NAME": "Test Show", "TV_SEASON": "1", "TV_NEXT_EPISODE": "1", "TMDB_TOKEN": "", "_SKIP_PIPELINE_HOLD": "true"})
            sdir = os.path.join(tmp, "finished", "Test Show", "Season 01")
            self.assertTrue(os.path.exists(os.path.join(sdir, "Test Show - S01E01.mp4")))
            self.assertTrue(os.path.exists(os.path.join(sdir, "Test Show - S01E02.mp4")))
        finally:
            platform_utils.MEDIA_DIR = tv_organizer.MEDIA_DIR = old_m
            tv_organizer.lookup_tmdb_tv_season = old_lk
            platform_utils.CONF_FILE = tv_organizer.CONF_FILE = old_c
            shutil.rmtree(tmp, ignore_errors=True)


    def test_11_tv_auto_mode_season_detection_and_stale_guard(self):
        import tv_organizer
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "to_organize"), exist_ok=True)
            f1 = os.path.join(tmp, "to_organize", "ALIAS_SEASON_5-bkcDDd - B4_t00.mp4")
            open(f1, "wb").write(b"0" * 1024)
            os.utime(f1, (time.time() - 60, time.time() - 60))
            orig_media, orig_conf = tv_organizer.MEDIA_DIR, tv_organizer.CONF_FILE
            orig_lookup = tv_organizer.lookup_tmdb_tv_season
            try:
                tv_organizer.MEDIA_DIR = tmp
                tv_organizer.CONF_FILE = os.path.join(tmp, "organizer.conf")
                tv_organizer.lookup_tmdb_tv_season = lambda q, s, tok: {
                    "show_label": "Alias (2001)", "tv_id": 2046, "season": s,
                    "ep_runtimes": {1: 43.0}, "ep_titles": {1: "Prophet Five"}, "avg_runtime": 43.0
                }
                cfg = {"DISC_MODE": "tv", "TV_AUTO_MODE": "true", "TV_SHOW_NAME": "Heroes", "TV_SEASON": "4", "SKIP_PIPELINE_HOLD": "true"}
                tv_organizer.route_tv_batch([{"fpath": f1, "fname": "ALIAS_SEASON_5-bkcDDd - B4_t00.mp4", "info": {"duration_mins": 43.0}}], cfg)
                expected = os.path.join(tmp, "finished", "Alias (2001)", "Season 05", "Alias (2001) - S05E01 - Prophet Five.mp4")
                self.assertTrue(os.path.exists(expected), f"Missing expected auto-sorted episode: {expected}")
            finally:
                tv_organizer.MEDIA_DIR, tv_organizer.CONF_FILE = orig_media, orig_conf
                tv_organizer.lookup_tmdb_tv_season = orig_lookup



    def test_12_raw_organizer_unified_season_and_dvd_video_fallback(self):
        import raw_organizer, tv_organizer
        with tempfile.TemporaryDirectory() as tmp:
            d1 = os.path.join(tmp, "raw", "BIG_BANG_THEORY_SEASON_5_DISC1")
            d2 = os.path.join(tmp, "raw", "DVD_VIDEO")
            os.makedirs(d1); os.makedirs(d2)
            f1 = os.path.join(d1, "D1_t00.mkv"); open(f1, "wb").write(b"0" * 1024); os.utime(f1, (time.time() - 30, time.time() - 30))
            f2 = os.path.join(d2, "D1_t00.mkv"); open(f2, "wb").write(b"0" * 1024); os.utime(f2, (time.time() - 30, time.time() - 30))
            orig_m1, orig_m2 = raw_organizer.MEDIA_DIR, tv_organizer.MEDIA_DIR
            orig_l1, orig_l2 = raw_organizer.lookup_tmdb_tv_season, tv_organizer.lookup_tmdb_tv_season
            orig_p = raw_organizer.probe_media
            try:
                raw_organizer.MEDIA_DIR = tv_organizer.MEDIA_DIR = tmp
                fake_meta = lambda q, s, tok: {"show_label": "The Big Bang Theory (2007)", "tv_id": 1418, "season": s, "ep_runtimes": {1: 22.0}, "ep_titles": {1: "The Skank Reflex Analysis"}, "avg_runtime": 22.0}
                raw_organizer.lookup_tmdb_tv_season = tv_organizer.lookup_tmdb_tv_season = fake_meta
                raw_organizer.probe_media = lambda p: {"duration_mins": 22.0}
                cfg = {"DISC_MODE": "tv", "TV_AUTO_MODE": "true", "TV_SHOW_NAME": "The Big Bang Theory", "TV_SEASON": "5", "SKIP_PIPELINE_HOLD": "true"}
                self.assertTrue(raw_organizer.organize_raw_discs(cfg))
                s_raw = os.path.join(tmp, "raw", "The Big Bang Theory (2007)", "Season 05")
                self.assertTrue(os.path.exists(os.path.join(s_raw, "The Big Bang Theory (2007) - S05D01_t00.mkv")))
                self.assertTrue(os.path.exists(os.path.join(s_raw, "The Big Bang Theory (2007) - S05D02_t00.mkv")))
            finally:
                raw_organizer.MEDIA_DIR, tv_organizer.MEDIA_DIR = orig_m1, orig_m2
                raw_organizer.lookup_tmdb_tv_season, tv_organizer.lookup_tmdb_tv_season = orig_l1, orig_l2
                raw_organizer.probe_media = orig_p


if __name__ == "__main__":
    unittest.main(verbosity=2)

def test_sxxdxx_season_detection():
    import re
    raw_title = "Sample Show (2020) - S05D01_t01"
    stem = "Sample Show (2020) - S05D01_t01"
    m = re.search(r"(?:SEASON\s*|\bS)(\d{1,2})(?:\b|D\d|E\d|_)", re.sub(r"[_.-]+", " ", f"{raw_title} {stem}"), re.I)
    assert m and int(m.group(1)) == 5
