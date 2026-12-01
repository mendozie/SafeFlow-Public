import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from uuid import UUID

from django.test import SimpleTestCase
from rest_framework.test import APIClient


class TeachingExamplesTests(SimpleTestCase):
    def test_only_analysts_can_read_the_local_examples(self):
        url = "/api/analyst/teaching-examples/"
        client = APIClient()
        self.assertEqual(client.get(url).status_code, 403)
        user = Mock(is_authenticated=True)
        client.force_authenticate(user)
        user.groups.filter.return_value.exists.return_value = False
        self.assertEqual(client.get(url).status_code, 403)
        user.groups.filter.return_value.exists.return_value = True
        with TemporaryDirectory() as root, self.settings(BASE_DIR=Path(root)):
            self.assertEqual(client.get(url).data["status"], "unavailable")
            path = Path(root) / ".local/issue29-teaching-examples.json"
            path.parent.mkdir()
            row = {"name": "A", "id": str(UUID(int=1)), "score": 0.25, "action": "allow", "snapshot": "a" * 64}
            pair = {
                "title": "Pair",
                "outcome": "Result",
                "comparison": "Comparison",
                "rows": [row, {**row, "name": "B"}],
            }
            manifest = {"deployment": "b" * 64, "pairs": [pair]}
            path.write_text(json.dumps({**manifest, "unrelated_private_field": 1}), encoding="utf-8")
            self.assertEqual(client.get(url).data, {"status": "available", **manifest})
            path.write_text("{}", encoding="utf-8")
            self.assertEqual(client.get(url).data["status"], "unavailable")
