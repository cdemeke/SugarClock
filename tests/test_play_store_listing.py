"""Check the copy intended for Play Console, excluding Markdown formatting."""
from pathlib import Path
import re
import textwrap
import unittest


class PlayStoreListingTests(unittest.TestCase):
    def test_listing_fields_and_hardware_requirement(self):
        root = Path(__file__).resolve().parents[1]
        kit = (root / 'android/play-store-assets/PLAY_STORE_LISTING.md').read_text()
        drafts, graphics = kit.split('### Graphics to Upload')
        sections = re.split(r'^#{3,4} .*?\(([a-z]{2}-(?:[A-Z]{2}|419))\)$', drafts, flags=re.M)
        self.assertCountEqual(sections[1::2], ['en-US', 'de-DE', 'es-ES', 'es-419', 'fr-FR'])
        requirement = 'Requires Ulanzi TC001 running SugarClock firmware'
        for locale, section in zip(sections[1::2], sections[2::2]):
            with self.subTest(locale=locale):
                blocks = re.findall(r'^ *```\n(.*?)^ *```', section, re.M | re.S)
                title, short, full = [textwrap.dedent(block).rstrip('\n') for block in blocks]
                for value, limit in [(title, 30), (short, 80), (full, 4000)]:
                    self.assertTrue(value.strip())
                    self.assertLessEqual(len(value), limit)
                self.assertIn('Ulanzi TC001', short)
                if locale == 'en-US':
                    self.assertIn(requirement, short)
                self.assertRegex(graphics, rf'(?m)^\| {locale} \| .*Ulanzi TC001')
        self.assertIn(requirement, graphics.split('01-welcome.png', 1)[1].split('## 2.')[0])
