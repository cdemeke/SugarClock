#!/usr/bin/env python3
"""Build checked-in local translation assets and static localized landing pages.

No network or credentials required.
"""
import html
import json
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'web/i18n'
# Clocks load non-English device catalogs from the public site, which keeps
# them out of the firmware image. English is built in and always works.
DEVICE_CATALOGS = ROOT / 'docs/js/device-locales'
SURFACES = {
    'marketing': ROOT / 'docs/js',
    'device': ROOT / 'data/www',
    'fleet': ROOT / 'fleet/sugarfleet/static',
}
LOCALIZED_LANDING_LOCALES = ('de', 'es', 'fr', 'ar', 'pt', 'ru', 'zh')
RTL_LOCALES = {'ar', 'ur'}
META_TITLE_SOURCE = 'SugarClock | Open-Source Blood Sugar Clock for Dexcom, Libre & Nightscout'
META_DESC_SOURCE = (
    'Turn a ~$40 Ulanzi TC001 pixel clock into a Wi-Fi blood sugar display for '
    'Dexcom Share, FreeStyle Libre via LibreLinkUp, and Nightscout. Free, open source, no subscription.'
)
RELATIVE_PAGES = (
    'guides.html',
    'app.html',
    'faq.html',
    'sugarpixel-alternative.html',
    'dexcom-blood-sugar-clock.html',
    'freestyle-libre-display.html',
    'nightscout-clock.html',
    'style.css',
    'home.css',
    'privacy/',
    'site.webmanifest',
    'apple-touch-icon.png',
    'favicon-32x32.png',
    'favicon-16x16.png',
    'favicon.ico',
)


def key(text):
    value = 2166136261
    raw = text.encode('utf-16-le')
    for index in range(0, len(raw), 2):
        value = ((value ^ int.from_bytes(raw[index:index+2], 'little')) * 16777619) & 0xffffffff
    digits = '0123456789abcdefghijklmnopqrstuvwxyz'
    result = ''
    while value:
        value, digit = divmod(value, 36)
        result = digits[digit] + result
    return result or '0'


def render_localized_landing(template, locale, translations):
    def tr(text):
        return translations.get(text, text)

    page = template
    html_open = f'<html lang="{locale}" dir="rtl">' if locale in RTL_LOCALES else f'<html lang="{locale}">'
    page = page.replace('<html lang="en">', html_open, 1)

    localized_title = tr(META_TITLE_SOURCE)
    localized_desc = tr(META_DESC_SOURCE)
    canonical_url = f'https://sugarclock.com/{locale}/'

    page = re.sub(
        r'<meta name="description"\s+content="[^"]*">',
        lambda _: f'<meta name="description"\n    content="{html.escape(localized_desc, quote=True)}">',
        page,
        count=1,
    )
    page = page.replace(
        '<link rel="canonical" href="https://sugarclock.com/">',
        f'<link rel="canonical" href="{canonical_url}">',
        1,
    )
    page = page.replace(
        f'<meta property="og:title" content="{html.escape(META_TITLE_SOURCE, quote=True)}">',
        f'<meta property="og:title" content="{html.escape(localized_title, quote=True)}">',
        1,
    )
    page = re.sub(
        r'<meta property="og:description" content="[^"]*">',
        lambda _: f'<meta property="og:description" content="{html.escape(localized_desc, quote=True)}">',
        page,
        count=1,
    )
    page = page.replace(
        '<meta property="og:url" content="https://sugarclock.com/">',
        f'<meta property="og:url" content="{canonical_url}">',
        1,
    )

    def translate_jsonld(match):
        data = json.loads(match.group(1))
        for node in data.get('@graph', []):
            if node.get('@type') in ('WebSite', 'SoftwareApplication'):
                node['inLanguage'] = locale
                node['url'] = canonical_url
                node['description'] = localized_desc
        formatted = json.dumps(data, ensure_ascii=False, indent=2)
        indented = '\n'.join('    ' + line if line else line for line in formatted.splitlines())
        return f'<script type="application/ld+json">\n{indented}\n  </script>'

    page = re.sub(
        r'<script type="application/ld\+json">(.*?)</script>',
        translate_jsonld,
        page,
        count=1,
        flags=re.S,
    )

    # Translate leaf text nodes that carry data-i18n="...".
    def translate_text_node(match):
        open_tag, raw_source, close_tag = match.group(1), match.group(2), match.group(4)
        source = html.unescape(raw_source)
        return f'{open_tag}{html.escape(tr(source))}{close_tag}'

    page = re.sub(
        r'(<(?:title|span|strong)\b[^>]*\bdata-i18n="([^"]+)"[^>]*>)([^<]*)(</(?:title|span|strong)>)',
        translate_text_node,
        page,
    )

    # Translate data-i18n-alt and data-i18n-aria-label paired attributes.
    for attr in ('alt', 'aria-label'):
        def translate_attr(match, attr_name=attr):
            tag = match.group(0)
            src_match = re.search(rf'\bdata-i18n-{attr_name}="([^"]+)"', tag)
            if not src_match:
                return tag
            translated = html.escape(tr(html.unescape(src_match.group(1))), quote=True)
            return re.sub(rf'\b{attr_name}="[^"]*"', lambda _: f'{attr_name}="{translated}"', tag, count=1)

        page = re.sub(rf'<[^>]+\bdata-i18n-{attr}="[^"]+"[^>]*>', translate_attr, page)

    # Rewrite relative asset and sibling page links for the /<locale>/ subdirectory.
    for target in RELATIVE_PAGES:
        page = page.replace(f'href="{target}"', f'href="../{target}"')
    page = page.replace('href="fonts/', 'href="../fonts/')
    page = page.replace('url("fonts/', 'url("../fonts/')
    page = page.replace('href="js/', 'href="../js/')
    page = page.replace('src="js/', 'src="../js/')
    page = re.sub(r'(?<![/\w.-])images/', '../images/', page)
    page = page.replace('manifest="manifest.json"', 'manifest="../manifest.json"')
    page = page.replace(
        '<script defer src="../js/i18n.js"></script>',
        f'<script defer src="../js/i18n.js" data-page-locale="{locale}"></script>',
        1,
    )
    return page


def build():
    sources = json.loads((SOURCE / 'sources.json').read_text())
    all_keys = set(sum(sources.values(), []))
    if len({key(value) for value in all_keys}) != len(all_keys):
        raise ValueError('Translation key collision')
    locale_maps = {}
    for surface, destination in SURFACES.items():
        for name in ('i18n.js', 'i18n.css'):
            shutil.copyfile(SOURCE / name, destination / name)
        output = DEVICE_CATALOGS if surface == 'device' else destination / 'locales'
        output.mkdir(exist_ok=True)
        for path in sorted((SOURCE / 'locales').glob('*.json')):
            translations = json.loads(path.read_text())
            locale_maps[path.stem] = translations
            missing = set(sources[surface]) - translations.keys()
            if missing:
                raise ValueError(f'{path.name}: missing {len(missing)} translations')
            compiled = {key(source): translations[source] for source in sources[surface]}
            (output / path.name).write_text(json.dumps(compiled, ensure_ascii=False, separators=(',', ':'))+'\n')

    template = (ROOT / 'docs/index.html').read_text()
    for locale in LOCALIZED_LANDING_LOCALES:
        out_dir = ROOT / 'docs' / locale
        out_dir.mkdir(exist_ok=True)
        rendered = render_localized_landing(template, locale, locale_maps[locale])
        (out_dir / 'index.html').write_text(rendered)

    bundled = ROOT / 'onboarding/TC001Setup/TC001Setup/Resources/WebUI/www'
    live_names = set()
    for path in (ROOT / 'data/www').iterdir():
        if path.is_file() and not path.name.startswith('.'):
            live_names.add(path.name)
            shutil.copyfile(path, bundled / path.name)
    for stale in bundled.iterdir():
        if stale.is_file() and not stale.name.startswith('.') and stale.name not in live_names:
            stale.unlink()


if __name__ == '__main__':
    build()
