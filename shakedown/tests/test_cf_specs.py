"""How Shakedown puts Sonarr's and Radarr's custom formats into words (_cf_specs in tools/library.py). Plain python3:

    python3 shakedown/tests/test_cf_specs.py

Only that one function is loaded, because the module itself needs Shakedown's packages. The season pack limit below is
cut down from what a test copy of Sonarr 4.0.20.3014 answered on 2026-12-22.
"""
import ast
import pathlib
import unittest

LIBRARY = pathlib.Path(__file__).resolve().parents[1] / "shakedown" / "tools" / "library.py"
code = next(n for n in ast.parse(LIBRARY.read_text(encoding="utf-8")).body if getattr(n, "name", "") == "_cf_specs")
found = {}
exec(compile(ast.Module([code], []), str(LIBRARY), "exec"), found)
in_words = found["_cf_specs"]


def condition(kind, *fields, negate=False, required=False):
    return {"implementation": kind + "Specification", "negate": negate, "required": required, "fields": list(fields)}


def release_type(number):
    return {"name": "value", "value": number, "selectOptions": [
        {"value": 0, "name": "Unknown"}, {"value": 1, "name": "Single Episode"},
        {"value": 2, "name": "Multi-Episode"}, {"value": 3, "name": "Season Pack"}]}


class CustomFormatsInWords(unittest.TestCase):
    def says(self, words, *conditions):
        self.assertEqual(in_words({"specifications": list(conditions)}, {1: "English", 8: "Japanese"}), words)

    def test_the_season_pack_limit(self):
        self.says("ALL of: Size 40 to 100000 GB AND any of: ReleaseType Season Pack; ReleaseType Multi-Episode",
                  condition("ReleaseType", release_type(3)), condition("ReleaseType", release_type(2)),
                  condition("Size", {"name": "min", "unit": "GB", "value": 40},
                            {"name": "max", "unit": "GB", "value": 100000}, required=True))

    def test_a_range_without_a_unit(self):
        self.says("any of: Year 1900 to 1979",
                  condition("Year", {"name": "min", "value": 1900}, {"name": "max", "value": 1979}))

    def test_words_and_languages_as_before(self):
        self.says(r"any of: ReleaseTitle \b(HC|CAM)\b",
                  condition("ReleaseTitle", {"name": "value", "value": r"\b(HC|CAM)\b"}))
        self.says("any of: release language is English or Original",
                  *(condition("Language", {"name": "value", "value": n}) for n in (1, -2)))
        self.says("ALL of: NOT Language English; NOT Language Japanese",
                  *(condition("Language", {"name": "value", "value": n}, negate=True, required=True) for n in (1, 8)))
        self.says("any of: ReleaseType 9", condition("ReleaseType", release_type(9)))


if __name__ == "__main__":
    unittest.main()
