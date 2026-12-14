"""Every string Showcase shows has a translation in every language, with the
same format placeholders, and the generated .strings files are current."""
from pathlib import Path
import re
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'tools/localization'))
from generate import strings_file  # noqa: E402
from keys import keys  # noqa: E402
from translations import LANGUAGES, T  # noqa: E402

used = keys()
assert not [k for k in used if k not in T], [k for k in used if k not in T]
assert not [k for k in T if k not in used], [k for k in T if k not in used]
placeholder = re.compile(r'%(?:\d+\$)?[@sdu]')
for key, values in T.items():
    assert len(values) == len(LANGUAGES), key
    for language, value in zip(LANGUAGES, values):
        assert sorted(placeholder.findall(value)) == sorted(placeholder.findall(key)), (language, key, value)
        assert value.strip() and value != '', (language, key)

for language in LANGUAGES:
    path = root / f'source/Localizations/{language}.lproj/Localizable.strings'
    assert path.read_text(encoding='utf-8') == strings_file(language), f'{language}: run tools/localization/generate.py'
print(f'PASS: {len(used)} strings in {len(LANGUAGES)} languages; placeholders match; .strings files current')
