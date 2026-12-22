"""Pure offline research regression; no installed API dependencies."""
import hashlib
import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "apps/api/app/services/local_research.py"
spec = importlib.util.spec_from_file_location("local_research", path)
research = importlib.util.module_from_spec(spec)
spec.loader.exec_module(research)

def fixture():
    return ("split,label,f1,f2\n" + "\n".join(
        f"{split},{label},{(label*60+i+offset)/100:.2f},{(i+offset)/100:.2f}"
        for split, offset in (("train",0),("test",10)) for label in (0,1) for i in range(10)
    ) + "\n").encode()


class ResearchTests(unittest.TestCase):
    def evaluate(self, raw):
        return research.evaluate(raw, hashlib.sha256(raw).hexdigest())

    def test_reproducible(self):
        first = self.evaluate(fixture())
        self.assertEqual(first, self.evaluate(fixture()))
        self.assertEqual([x["metrics"]["accuracy"] for x in first["experiments"]], [0.5,1.0])

    def test_reject_bad_digest(self):
        with self.assertRaises(ValueError):
            research.evaluate(fixture(), "0"*64)

    def test_reject_leakage_and_non_numeric(self):
        for raw in (fixture()+b"test,0,0.00,0.00\n", fixture().replace(b"0.00,0.00",b"nan,0.00"), fixture().replace(b"f1,f2",b"url,f2")):
            with self.assertRaises(ValueError):
                self.evaluate(raw)


if __name__ == "__main__":
    unittest.main()
