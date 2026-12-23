import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
GA = ROOT / "GameplayAutomation"
for _p in (ROOT, GA, GA / "analytics", GA / "tools"):
    sys.path.insert(0, str(_p))

import analytics_feedback as feedback
import game_presets
import youtube_upload


UPLOAD = datetime(2026, 12, 1, 18, tzinfo=timezone.utc)


def response(columns, rows):
    return {"columnHeaders": [{"name": name} for name in columns], "rows": rows}


class TestAnalyticsFeedback(unittest.TestCase):
    def test_pacific_date_window_waits_for_reporting_delay(self):
        window, ready_at = feedback.checkpoint_window(UPLOAD, 48)
        self.assertEqual(window, {"start_date": "2026-12-01", "end_date": "2026-12-02",
                                  "window_hours": 38.0})
        self.assertEqual(ready_at, datetime(2026, 12, 6, 8, tzinfo=timezone.utc))

    def test_fetch_summary_and_retention_in_separate_requests(self):
        api = mock.MagicMock()
        request = api.reports.return_value.query
        request.return_value.execute.side_effect = [
            response(feedback.METRICS, [[300, 150, 13.4, 62.0]]),
            response(["elapsedVideoTimeRatio", "audienceWatchRatio"],
                     [[.05, .9], [.15, .75], [.50, .6], [.85, 1.07]]),
        ]
        data = feedback.fetch_video_metrics(api, "a1234567890", "2026-12-01", "2026-12-02")
        self.assertEqual(data["engaged_views_share"], .5)
        self.assertEqual(data["retention"], {"5%": .9, "15%": .75, "50%": .6, "85%": 1.07})
        self.assertNotIn("dimensions", request.call_args_list[0].kwargs)
        self.assertEqual(request.call_args.kwargs["dimensions"], "elapsedVideoTimeRatio")
        for call in request.call_args_list:
            self.assertEqual(call.kwargs["filters"], "video==a1234567890")
            self.assertEqual(call.kwargs["endDate"], "2026-12-02")

    def test_refresh_caches_windows_and_recovers_publication_time(self):
        published = UPLOAD.isoformat()
        now = UPLOAD + timedelta(days=6)
        state = {
            "new": {"youtube_id": "a1234567890", "uploaded_at": published, "length": 25},
            "legacy": {"youtube_id": "b1234567890", "preset": "quest-complete"},
            "local": {"youtube_id": "c1234567890", "never_upload": True},
        }
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(youtube_upload, "youtube_analytics_client"),
            mock.patch.object(youtube_upload, "short_publication_details", return_value={
                "b1234567890": {"published_at": published, "duration": "PT24S"},
            }) as legacy,
            mock.patch.object(feedback, "fetch_video_metrics", return_value={
                "views": 90, "engagedViews": 56, "retention_curve": [[.05, .8]],
            }) as fetch,
        ):
            folder = Path(directory)
            report = feedback.refresh(state, folder, now=now)
            self.assertEqual(set(report["videos"]), {"a1234567890", "b1234567890"})
            self.assertEqual(report["videos"]["a1234567890"]["age_basis"], "uploaded_at")
            recovered = report["videos"]["b1234567890"]
            self.assertEqual(recovered["length"], 24)
            self.assertEqual(recovered["age_basis"], "published_at")
            self.assertEqual(set(recovered["checkpoints"]), {"24h", "48h"})
            self.assertEqual(fetch.call_count, 4)
            persisted = json.loads((folder / feedback.REPORT_NAME).read_text(encoding="utf-8"))
            self.assertEqual(persisted, report)
            feedback.refresh(state, folder, now=now)
            legacy.assert_called_once_with(["b1234567890"])
            self.assertEqual(fetch.call_count, 4)

    def test_existing_upload_authorization_can_skip_analytics(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(youtube_upload, "ready", return_value=True),
            mock.patch.object(youtube_upload.Credentials, "from_authorized_user_file") as credentials,
            mock.patch.object(youtube_upload, "build") as build,
        ):
            credentials.return_value.has_scopes.return_value = False
            state = {"video": {"youtube_id": "a1234567890", "uploaded_at": UPLOAD.isoformat()}}
            result = feedback.refresh(state, Path(directory), now=UPLOAD)
            self.assertEqual(result["status"], "setup_required")
            self.assertEqual(result["recommendations"], [])
            build.assert_not_called()

    def experiment_records(self):
        records = {}
        for index in range(8):
            tight = index >= 4
            records[str(index)] = {
                "length": 25 + index % 4, "mode": "spiral-abyss", "game": "Genshin Impact",
                "age_basis": "uploaded_at", "crop_mode": "centered-9:16", "opening_experiment": True,
                "opening_variant": "tight" if tight else "standard",
                "checkpoints": {"48h": {"window_hours": 48 + index % 4, "metrics": {
                    "views": 120, "engagedViews": 60, "averageViewPercentage": 68 if tight else 55,
                }}},
            }
        return records

    def test_winner_requires_four_pairs_with_similar_hours_and_duration(self):
        rows = self.experiment_records()
        report = feedback.evaluate_patterns(rows)
        self.assertEqual(report["preferred_opening"], "tight")
        self.assertEqual(report["experiments"][0]["matched_pairs"], 4)
        for field, value in (("length", 90), ("age_basis", "published_at"), ("opening_experiment", False)):
            with self.subTest(field=field):
                rows = self.experiment_records()
                rows["7"][field] = value
                self.assertIsNone(feedback.evaluate_patterns(rows)["preferred_opening"])
        rows = self.experiment_records()
        rows["7"]["checkpoints"]["48h"]["window_hours"] = 59
        self.assertIsNone(feedback.evaluate_patterns(rows)["preferred_opening"])
        rows = self.experiment_records()
        for key, row in rows.items():
            row["checkpoints"]["48h"]["metrics"]["engagedViews"] = 85 if int(key) < 4 else 60
        self.assertIsNone(feedback.evaluate_patterns(rows)["preferred_opening"])

    def test_rules_observe_drop_before_recorded_payoff(self):
        rows = self.experiment_records()
        for index, row in enumerate(rows.values()):
            row.update(length=25, lead_seconds=8, payoff_offset=12.5)
            row["checkpoints"]["48h"]["metrics"]["retention_curve"] = (
                [[.05, .82], [.46, .55], [.50, .55]] if index < 2 else
                [[.05, .50], [.46, .60], [.50, .65]]
            )
        hints = feedback.evaluate_patterns(rows)["recommendations"]
        self.assertEqual({hint["pattern"] for hint in hints}, {
            "spiral_abyss_opening", "weak_opening_visible_payoff", "drop_before_payoff",
        })

    def test_ab_test_shifts_only_eligible_clips(self):
        def clip(start, end):
            return {"start": start, "length": 25, "first_hit_seconds": start + 15,
                    "first_cue_seconds": start + 15, "clean_end": end}

        clips = [clip(10, 90), clip(80, 140), clip(150, 178)]
        shifted = game_presets.abyss_openings(clips, 0)
        self.assertEqual([c.get("opening_variant") for c in shifted], ["standard", "tight", None])
        self.assertEqual([c["start"] for c in shifted], [10, 94, 150])
        self.assertEqual([c["length"] for c in shifted], [25, 25, 25])
        self.assertEqual(clips[1]["start"], 80)
        applied = game_presets.abyss_openings(clips, 0, preferred="tight")
        self.assertFalse(applied[0]["opening_experiment"])
        self.assertEqual(applied[0]["start"], 24)


if __name__ == "__main__":
    unittest.main()
