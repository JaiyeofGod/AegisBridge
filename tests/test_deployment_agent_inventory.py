"""Pure pagination regressions: synthetic IDs only, no Wazuh or database."""
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api"))
from app.services import agent_inventory as inventory


MOMENT = datetime(2026, 12, 18, 12, tzinfo=UTC)


def row(n, **extra):
    return {"id": f"{n:04d}", "name": f"lab-{n}", "status": "active",
            "timestamp": MOMENT.isoformat(), **extra}


def bucket(item):
    return {"key": {"id": item["id"]}, "latest": {"hits": {"hits": [{"_source": item}]}}}


class InventoryPaginationTests(unittest.TestCase):
    def monitoring(self, count, limit):
        items = [row(i) for i in range(1, count + 1)]
        calls = []

        def request(composite, lower, upper):
            self.assertEqual((lower, upper), (MOMENT - timedelta(minutes=30), MOMENT))
            size = composite["size"]
            self.assertLessEqual(size, 250)
            offset = int(composite.get("after", {}).get("id", "0000"))
            calls.append(offset)
            page = items[offset:offset + size]
            # OpenSearch can emit a continuation even on the last nonempty page.
            return {"buckets": [bucket(item) for item in page],
                    **({"after_key": {"id": page[-1]["id"]}} if page else {})}

        return inventory.monitoring_pages(request, limit=limit, moment=MOMENT), calls

    def test_monitoring_across_more_than_1000_and_exact_boundary(self):
        for count, limit, expected_partial in ((1251, 2000, False), (1000, 1000, False), (1251, 1000, True), (0, 1000, False)):
            with self.subTest(count=count, limit=limit):
                (rows, partial), calls = self.monitoring(count, limit)
                self.assertEqual(len(rows), min(count, limit))
                self.assertEqual(partial, expected_partial)
                self.assertEqual(len({item["id"] for item in rows}), len(rows))
                if count > 1000 and limit > 1000:
                    self.assertIn(1250, calls)

    def test_manager_across_more_than_1000_and_exact_boundary(self):
        items = [row(i) for i in range(1, 1252)]
        calls = []

        def request(offset, size):
            calls.append(offset)
            self.assertLessEqual(size, 250)
            return {"error": 0, "data": {"affected_items": items[offset:offset + size],
                                        "total_affected_items": len(items)}}

        rows, partial = inventory.manager_pages(request, limit=2000)
        self.assertEqual(rows, items)
        self.assertFalse(partial)
        self.assertIn(1250, calls)
        self.assertEqual(inventory.manager_pages(request, limit=1000), (items[:1000], True))
        self.assertEqual(inventory.manager_pages(request, limit=1251), (items, False))

    def test_monitoring_rejects_duplicate_keys_or_nonadvancing_cursor(self):
        def overlap(composite, *_):
            item = row(1)
            return {"buckets": [bucket(item)], "after_key": {"id": item["id"]}}
        with self.assertRaisesRegex(inventory.AgentInventoryError, "Non-advancing"):
            inventory.monitoring_pages(overlap, limit=2000, moment=MOMENT)
        with self.assertRaisesRegex(inventory.AgentInventoryError, "continuation"):
            inventory.monitoring_pages(lambda *_: {"buckets": [bucket(row(3))], "after_key": {"id": "0001"}},
                                       limit=2000, moment=MOMENT)

    def test_monitoring_does_not_stop_on_empty_page_with_continuation(self):
        def sparse(composite, *_):
            if "after" not in composite:
                return {"buckets": [], "after_key": {"id": "0001"}}
            return {"buckets": [bucket(row(2))]}
        rows, partial = inventory.monitoring_pages(sparse, limit=10, moment=MOMENT)
        self.assertEqual(rows, [row(2)])
        self.assertFalse(partial)

    def test_collisions_and_stale_snapshots_fail_closed(self):
        items = [row(1, name="Device"), row(2, name="device")]
        with self.assertRaisesRegex(inventory.AgentInventoryError, "Conflicting"):
            inventory.monitoring_pages(lambda *_: {"buckets": list(map(bucket, items))}, limit=10, moment=MOMENT)
        with self.assertRaisesRegex(inventory.AgentInventoryError, "Conflicting"):
            inventory.manager_pages(lambda *_: {"data": {"affected_items": items, "total_affected_items": 2}}, limit=10)
        old = row(1, timestamp=(MOMENT - timedelta(hours=1)).isoformat())
        with self.assertRaisesRegex(inventory.AgentInventoryError, "stale"):
            inventory.monitoring_pages(lambda *_: {"buckets": [bucket(old)]}, limit=10, moment=MOMENT)

    def test_manager_changes_partial_errors_and_overlap_are_not_complete(self):
        def changing(offset, _size):
            return {"data": {"affected_items": [row(offset + 1)], "total_affected_items": 3 if not offset else 4}}
        with self.assertRaisesRegex(inventory.AgentInventoryError, "changed"):
            inventory.manager_pages(changing, limit=10)
        with self.assertRaisesRegex(inventory.AgentInventoryError, "Incomplete"):
            inventory.manager_pages(lambda *_: {"error": 2, "data": {}}, limit=10)
        with self.assertRaisesRegex(inventory.AgentInventoryError, "incomplete"):
            inventory.manager_pages(lambda *_: {"data": {"affected_items": [], "total_affected_items": 3}}, limit=10)
        with self.assertRaisesRegex(inventory.AgentInventoryError, "Duplicate"):
            inventory.manager_pages(lambda *_: {"data": {"affected_items": [row(1)], "total_affected_items": 3}}, limit=10)

    def test_manager_node_is_never_treated_as_endpoint_identity(self):
        manager = {"id": "000", "name": "manager"}
        rows, partial = inventory.manager_pages(lambda *_: {"data": {"affected_items": [manager], "total_affected_items": 1}}, limit=10)
        self.assertEqual(rows, [manager])
        self.assertFalse(partial)
        with self.assertRaisesRegex(inventory.AgentInventoryError, "Invalid agent identity"):
            inventory.monitoring_pages(lambda *_: {"buckets": [bucket(manager)]}, limit=10, moment=MOMENT)


if __name__ == "__main__":
    unittest.main()
