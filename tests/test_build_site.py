import json
import os
from pathlib import Path
import tempfile
import unittest
from PIL import Image
from scripts.build_site import prepare_art, local_asset, build, render_commissions, render_commission_redirect, render_sylvium, SYLVIUM_FIELDS, render_home


class ArtworkBuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / '_site'
        self.out.mkdir()
        (self.root / 'assets/art/data').mkdir(parents=True)

    def picture(self, name, color):
        path = self.root / 'assets/art' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (1000, 800), color).save(path)
        return {'src': path.relative_to(self.root).as_posix(), 'title': name, 'date': '2024-06-01'}

    def prepare(self, items, sort='manual'):
        path = self.root / 'assets/art/data/images.json'
        original = json.dumps({'images': items})
        path.write_text(original)
        prepare_art(self.root, self.out, {'gallery_sort': sort})
        self.assertEqual(path.read_text(), original)
        return json.loads((self.out / 'assets/art/data/images.json').read_text())['images']

    def test_saved_date_survives_checkout_and_previews_are_small(self):
        item = self.picture('main/red.png', 'red')
        os.utime(self.root / item['src'], (1800000000, 1800000000))
        result = self.prepare([item])[0]
        self.assertEqual(result['year'], '2024')
        self.assertEqual(result['color'], '#ff0000')
        with Image.open(self.out / result['preview']) as image:
            self.assertLessEqual(max(image.size), 600)

    def test_same_basename_is_distinct_and_color_override_is_preserved(self):
        a = self.picture('main/art.png', 'red')
        b = self.picture('uploads/art.png', 'blue')
        b['color'] = '#123456'
        result = self.prepare([a, b])
        self.assertNotEqual(result[0]['preview'], result[1]['preview'])
        self.assertEqual(result[1]['color'], '#123456')

    def test_hidden_art_is_not_published_and_date_order_is_respected(self):
        a = self.picture('main/a.png', 'red')
        b = self.picture('main/b.png', 'blue')
        b['date'] = '2026-02-02'
        hidden = {'src': 'missing.png', 'published': False}
        result = self.prepare([a, hidden, b], 'date')
        self.assertEqual([x['title'] for x in result], ['main/b.png', 'main/a.png'])

    def test_hue_sort(self):
        blue = self.picture('main/blue.png', 'blue')
        red = self.picture('main/red.png', 'red')
        self.assertEqual(self.prepare([blue, red], 'color')[0]['title'], 'main/red.png')

    def test_external_or_escaped_paths_are_rejected(self):
        for source in ('https://example.com/image.png', 'assets/../../outside.png', '/etc/passwd'):
            with self.assertRaises(ValueError):
                local_asset(self.root, source)

    def test_missing_date_is_not_replaced_by_build_time(self):
        item = self.picture('main/red.png', 'red')
        del item['date']
        with self.assertRaisesRegex(ValueError, 'Missing saved file date'):
            self.prepare([item])

    def test_animated_original_is_preserved(self):
        path = self.root / 'assets/art/animated.gif'
        Image.new('RGB', (20, 20), 'red').save(path, save_all=True,
            append_images=[Image.new('RGB', (20, 20), 'blue')], duration=100, loop=0)
        result = self.prepare([{'src': 'assets/art/animated.gif', 'date': '2025-01-01'}])[0]
        with Image.open(self.out / result['src']) as image:
            self.assertTrue(image.is_animated)

    def test_output_guard(self):
        with self.assertRaises(ValueError):
            build(self.root, self.root / 'assets')

    def test_direct_commission_images_survive_build(self):
        item = self.picture('additional/example.gif', 'red')
        (self.root / 'admin').mkdir()
        (self.root / 'assets/data').mkdir()
        (self.root / 'assets/data/settings.json').write_text('{"commissions_open": false, "commission_status_url": "https://trello.com/b/example"}')
        (self.root / 'assets/data/posts.json').write_text('{"posts": []}')
        (self.root / 'assets/art/data/images.json').write_text('{"images": []}')
        (self.root / 'commissions.html').write_text(f'<img src="{item["src"]}">')
        build(self.root)
        self.assertEqual((self.out / item['src']).read_bytes(), (self.root / item['src']).read_bytes())
        self.assertIn('https://trello.com/b/example', (self.out / 'commission-status/index.html').read_text(encoding='utf-8'))

    def test_redirect_uses_updated_setting_and_escapes_query(self):
        url = 'https://trello.com/b/new-board?one=1&two=2'
        render_commission_redirect(self.out, {'commission_status_url': url})
        page = (self.out / 'commission-status/index.html').read_text(encoding='utf-8')
        self.assertIn('window.location.replace(' + json.dumps(url) + ')', page)
        self.assertIn('href="https://trello.com/b/new-board?one=1&amp;two=2"', page)

    def test_redirect_rejects_invalid_destinations(self):
        for url in ('', 'javascript:alert(1)', '//example.com', 'https://', 'https://user:pass@example.com', 'https://example.com/\nfoo'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                render_commission_redirect(self.out, {'commission_status_url': url})

    def test_commission_edits_render_escape_text_and_repeat_track_once(self):
        item = self.picture('uploads/new.png', 'blue')
        (self.root / 'assets/data').mkdir()
        tier = {'id': 'icons', 'title': '<script>bad</script>', 'price': '$99',
                'description': '**Package**\nTwo portraits', 'images': [{'src': item['src'], 'alt': 'A "quote"'}]}
        (self.root / 'assets/data/commissions.json').write_text(json.dumps({'tiers': [tier]}))
        page = self.out / 'commissions.html'
        page.write_text(''.join(f'<!-- cms:icons:{f} -->old<!-- /cms:icons:{f} -->' for f in ('title','price','description','images')))
        render_commissions(self.root, self.out)
        result = page.read_text()
        self.assertIn('$99', result)
        self.assertNotIn('<script>', result)
        self.assertIn('<strong>Package</strong><br>Two portraits', result)
        self.assertEqual(result.count('<img '), 2)
        self.assertIn('A &quot;quote&quot;', result)
        self.assertTrue((self.out / item['src']).exists())
        render_commissions(self.root, self.out)
        self.assertEqual(page.read_text().count('<img '), 2)

    def test_commission_missing_image_stops_publication(self):
        (self.root / 'assets/data').mkdir()
        (self.out / 'commissions.html').write_text('')
        tier = {'id': 'icons', 'title': 'Icons', 'price': '$99', 'description': '', 'images': [{'src': 'assets/missing.png'}]}
        (self.root / 'assets/data/commissions.json').write_text(json.dumps({'tiers': [tier]}))
        with self.assertRaisesRegex(ValueError, 'missing'):
            render_commissions(self.root, self.out)


    def sylvium(self, **changes):
        photo = self.picture('uploads/big.png', 'green')
        (self.root / 'assets/data').mkdir(exist_ok=True)
        data = {'title': 'Sylvium', 'tagline': 'RGB', 'banner': photo['src'], 'logo': '', 'intro_heading': 'What?',
                'intro': 'First **bold** <b>\n\nSecond', 'shop_heading': 'Shop', 'video': '',
                'products': [{'name': 'Bundle', 'note': '(no controller)', 'price': '$1', 'url': 'https://etsy.com/x?a=1&b=2', 'highlight': True}],
                'photos': [{'src': photo['src'], 'alt': 'A "photo"'}]}
        data.update(changes)
        (self.root / 'assets/data/sylvium.json').write_text(json.dumps(data))
        page = self.out / 'sylviumlighting.html'
        page.write_text(''.join(f'<!-- cms:sylvium:{f} -->old<!-- /cms:sylvium:{f} -->' for f in SYLVIUM_FIELDS))
        render_sylvium(self.root, self.out)
        return page.read_text()

    def test_sylvium_page_renders_editor_data_with_small_photos(self):
        result = self.sylvium()
        self.assertNotIn('>old<', result)
        self.assertIn('<p>First <strong>bold</strong> &lt;b&gt;</p>', result)
        self.assertIn('<p>Second</p>', result)
        self.assertIn('(no controller)', result)
        self.assertIn('border: 2px solid #ffd166', result)
        self.assertIn('href="https://etsy.com/x?a=1&amp;b=2"', result)
        self.assertIn('A &quot;photo&quot;', result)
        self.assertNotIn('<video', result)
        webp = __import__('re').search(r'src="(assets/sylvium-lighting/generated/[^"]+\.webp)"', result)[1]
        with Image.open(self.out / webp) as image:
            self.assertLessEqual(max(image.size), 900)

    def test_sylvium_rejects_bad_links_and_missing_photos(self):
        with self.assertRaisesRegex(ValueError, 'https'):
            self.sylvium(products=[{'name': 'x', 'price': '1', 'url': 'javascript:alert(1)'}])
        with self.assertRaisesRegex(ValueError, 'missing'):
            self.sylvium(photos=[{'src': 'assets/nope.png'}])

    def home(self, **changes):
        banner = self.picture('uploads/banner.png', 'red')
        (self.root / 'assets/data').mkdir(exist_ok=True)
        data = {'title': 'Hi <there>', 'tagline': 'Tag', 'banner': banner['src'],
                'buttons': [{'label': 'Art', 'url': 'art.html'}, {'label': 'Shop', 'url': 'https://etsy.com'}],
                'videos': [{'src': banner['src']}],
                'sections': [{'heading': 'Contact', 'text': 'Mail [me](mailto:a@b.c) or see [art](art.html)\n\n**Bye**'}]}
        data.update(changes)
        (self.root / 'assets/data/home.json').write_text(json.dumps(data))
        page = self.out / 'index.html'
        page.write_text(''.join(f'<!-- cms:home:{f} -->old<!-- /cms:home:{f} -->'
                                for f in ('banner', 'title', 'tagline', 'buttons', 'videos', 'sections')))
        render_home(self.root, self.out)
        return page.read_text()

    def test_home_page_renders_banner_buttons_and_linked_text(self):
        result = self.home()
        self.assertNotIn('>old<', result)
        self.assertIn('Hi &lt;there&gt;', result)
        self.assertIn('<a class="btn btn-ghost" href="art.html">Art</a>', result)
        self.assertIn('href="https://etsy.com" target="_blank" rel="noopener noreferrer">Shop', result)
        self.assertIn('<a href="mailto:a@b.c">me</a>', result)
        self.assertIn('<a href="art.html">art</a>', result)
        self.assertIn('<p><strong>Bye</strong></p>', result)
        self.assertEqual(result.count('<video'), 1)

    def test_home_page_rejects_script_links(self):
        for url in ('javascript:alert(1)', '//evil.com', 'http://plain.com'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.home(buttons=[{'label': 'x', 'url': url}])
        with self.assertRaises(ValueError):
            self.home(sections=[{'heading': 'x', 'text': '[x](javascript:alert(1))'}])


if __name__ == '__main__':
    unittest.main()
