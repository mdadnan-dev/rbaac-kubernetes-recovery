import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import online_t2t8_watcher as watcher


def write_seed_chain(path: Path, episode_id: str) -> None:
    previous = None
    rows = []
    for boundary, occurred, source in (
        ("T0", "2026-11-18T00:00:00Z", watcher.SOURCE_TYPES["T0"]),
        ("T1", "2026-11-18T00:00:15Z", watcher.SOURCE_TYPES["T1"]),
    ):
        row = {
            "schema": watcher.SCHEMA,
            "episode_id": episode_id,
            "boundary": boundary,
            "occurred_at_utc": occurred,
            "observed_at_utc": occurred,
            "source_type": source,
            "source_identity": f"seed:{boundary}",
            "native_event_id": f"seed:{boundary}",
            "qualified": True,
            "provenance_attested": True,
            "attestation": "synthetic test fixture",
            "previous_record_sha256": previous,
        }
        row["record_sha256"] = watcher.json_digest(row)
        previous = row["record_sha256"]
        rows.append(row)
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )


def sample_pod():
    return {
        "metadata": {
            "uid": "pod-uid-1",
            "name": "processing-abc-123",
            "creationTimestamp": "2026-11-18T00:00:20Z",
            "resourceVersion": "10",
            "labels": {"app": "processing"},
        },
        "status": {
            "conditions": [
                {
                    "type": "PodScheduled",
                    "status": "True",
                    "lastTransitionTime": "2026-11-18T00:00:21Z",
                },
                {
                    "type": "Ready",
                    "status": "True",
                    "lastTransitionTime": "2026-11-18T00:00:25Z",
                },
            ],
            "containerStatuses": [
                {
                    "state": {
                        "running": {"startedAt": "2026-11-18T00:00:23Z"}
                    }
                }
            ],
        },
    }


class WatcherTests(unittest.TestCase):
  def test_candidate_extraction(self):
    events = {
        "items": [
            {
                "reason": "SuccessfulRescale",
                "eventTime": "2026-11-18T00:00:18Z",
                "message": "New size: 3",
                "involvedObject": {
                    "kind": "HorizontalPodAutoscaler",
                    "name": "processing-hpa",
                },
                "metadata": {"uid": "event-1", "resourceVersion": "7"},
            }
        ]
    }
    candidates = watcher.hpa_rescale_candidates(
        events, watcher.parse_time("2026-11-18T00:00:15Z")
    )
    self.assertEqual(len(candidates), 1)
    pods = watcher.processing_pod_candidates(
        {"items": [sample_pod()]},
        watcher.parse_time("2026-11-18T00:00:18Z"),
    )
    self.assertEqual([p["metadata"]["uid"] for p in pods], ["pod-uid-1"])
    self.assertEqual(watcher.condition_time(pods[0], "PodScheduled"), "2026-11-18T00:00:21Z")
    self.assertEqual(watcher.container_started_time(pods[0]), "2026-11-18T00:00:23Z")
    self.assertEqual(watcher.condition_time(pods[0], "Ready"), "2026-11-18T00:00:25Z")


  def test_trace_and_t8_extraction(self):
    value = {
        "request_id": "req-1",
        "response_json": json.dumps(
            {
                "request_id": "req-1",
                "identities": {
                    "processing": {
                        "pod_uid": "pod-uid-1",
                        "pod_name": "processing-abc-123",
                    }
                },
                "timestamps": {
                    "processing_started_at_utc": "2026-11-18T00:00:27Z",
                    "processing_completed_at_utc": "2026-11-18T00:00:28Z",
                },
            }
        ),
    }
    activation = watcher.activation_from_object(
        value, "pod-uid-1", "processing-abc-123"
    )
    self.assertEqual(activation, {
        "occurred_at_utc": "2026-11-18T00:00:27Z",
        "request_id": "req-1",
    })
    rows = [
        {
            "complete_asof": True,
            "slo_good_asof": False,
            "window_index_in_phase": 1,
            "window_start_utc": "2026-11-18T00:00:15Z",
            "window_end_utc": "2026-11-18T00:00:30Z",
        },
        {
            "schema": "RBAAC-ONLINE-SLO-R01",
            "complete_asof": True,
            "slo_good_asof": True,
            "window_index_in_phase": 2,
            "window_start_utc": "2026-11-18T00:00:30Z",
            "window_end_utc": "2026-11-18T00:00:45Z",
        },
    ]
    with tempfile.TemporaryDirectory() as folder:
      slo = Path(folder) / "online-slo.jsonl"
      slo.write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
      found = watcher.first_t8(
          slo, watcher.parse_time("2026-11-18T00:00:27Z")
      )
      self.assertIsNotNone(found)
      self.assertEqual(found[1]["window_index_in_phase"], 2)


  def test_cross_phase_t8_selects_low_recovery_window(self):
    with tempfile.TemporaryDirectory() as folder:
      root = Path(folder)
      high = root / "phases" / "high-challenge" / "observation"
      low = root / "phases" / "low-recovery" / "observation"
      high.mkdir(parents=True)
      low.mkdir(parents=True)
      (high / "online-slo.jsonl").write_text(
          json.dumps({
              "schema": "RBAAC-ONLINE-SLO-R01",
              "complete_asof": True,
              "slo_good_asof": False,
              "window_index_in_phase": 11,
              "window_start_utc": "2026-11-18T00:01:00Z",
              "window_end_utc": "2026-11-18T00:01:15Z",
          }) + "\n",
          encoding="utf-8",
      )
      (low / "online-slo.jsonl").write_text(
          json.dumps({
              "schema": "RBAAC-ONLINE-SLO-R01",
              "complete_asof": True,
              "slo_good_asof": True,
              "window_index_in_phase": 3,
              "window_start_utc": "2026-11-18T00:02:00Z",
              "window_end_utc": "2026-11-18T00:02:15Z",
          }) + "\n",
          encoding="utf-8",
      )
      found = watcher.first_t8_in_episode(
          root, watcher.parse_time("2026-11-18T00:00:27Z")
      )
      self.assertIsNotNone(found)
      self.assertEqual(found[0].parts[-3], "low-recovery")
      self.assertEqual(found[2]["window_index_in_phase"], 3)


  def test_hash_linked_append(self):
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder) / "canonical-stage-events.jsonl"
      write_seed_chain(path, "episode-1")
      with patch.object(watcher, "utc_now", return_value="2026-11-18T00:00:19Z"):
        row = watcher.append_event(
            path,
            "episode-1",
            "T2",
            "2026-11-18T00:00:18Z",
            "event-uid=1",
            "event:1",
            "test event",
        )
      self.assertEqual(row["boundary"], "T2")
      chain = watcher.load_chain(path, "episode-1")
      self.assertEqual([record["boundary"] for record in chain], ["T0", "T1", "T2"])


  def test_no_false_processing_pod(self):
    pod = sample_pod()
    pod["metadata"]["name"] = "ingestion-abc-123"
    pod["metadata"]["labels"] = {"app": "ingestion"}
    self.assertEqual(watcher.processing_pod_candidates(
        {"items": [pod]}, watcher.parse_time("2026-11-18T00:00:18Z")
    ), [])


if __name__ == "__main__":
    unittest.main()
