import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from deploy.local import framework_oscal


class CatalogTests(unittest.TestCase):
    def test_batch_and_minimize(self):
        controls = [{"id":f"ac-{i}", "title":f"Test reference {i}", "parts":[{"prose":"private"}]}
                    for i in range(501)]
        controls[0]["controls"] = [{"id":"ac-0.1","title":"Enhancement"}]
        catalog = {"catalog":{"metadata":{"title":"Synthetic 800-53 revision 5","version":"5.2.0"},
                              "groups":[{"id":"ac","controls":controls}]}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"catalog.json"
            source.write_text(json.dumps(catalog))
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            with self.assertRaises(ValueError):
                framework_oscal.convert(source,"0"*64,root/"invalid")
            manifest = framework_oscal.convert(source,digest,root/"output")
            self.assertEqual(manifest["reference_count"],502)
            self.assertEqual([f["count"] for f in manifest["files"]],[500,2])
            for entry in manifest["files"]:
                raw = (root/"output"/entry["file"]).read_bytes()
                self.assertEqual(entry["sha256"],hashlib.sha256(raw).hexdigest())
                self.assertNotIn(b"private",raw)
                self.assertTrue(all(set(row)=={"code","title","family"} for row in json.loads(raw)))
            controls.append(controls[0])
            with self.assertRaises(ValueError):
                framework_oscal.extract(json.dumps(catalog))

if __name__ == "__main__":
    unittest.main()
