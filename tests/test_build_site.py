import html as html_module
import json
import re
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_site as bs  # noqa: E402
from ipe_web_kit import geo, geocheck, journal, redirects  # noqa: E402

PAIRED = "paper-patch-three-verbs"
PAIRED_HTML = "journal/" + PAIRED + "/index.html"
POST_BASE = "---\ntitle: a\ntitle_en: a\nsummary: s\nsummary_en: s\ndate: 2026-11-14\n%s---\nk\n\n## EN\n\ne\n"
TRANS_BASE = "---\ntitle: t\nsummary: s\ndate: 2026-11-14\n%s---\n번역 본문\n"


def write(root, rel, text):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def sitemap_locs(xml):
    """Every <loc> in the sitemap, sorted, duplicates kept."""
    return sorted(html_module.unescape(u) for u in re.findall(r"<loc>(.*?)</loc>", xml))


def expected_locs(root):
    """Sitemap URLs computed from the files on disk: fixed pages for every language, and for each source post
    its ko/en editions plus each translation with the same file name whose copy_review is `iris YYYY-MM-DD`."""
    root = Path(root)
    paths = []
    for lang in bs.languages.SUPPORTED:
        paths += [bs.path_home(lang), bs.path_journal(lang)] + [bs.path_page(lang, s) for s in bs.PAGE_SLUGS]
    for src in (root / "content" / "journal").glob("*.md"):
        slug = re.match(r"^\d{4}-\d{2}-\d{2}-([a-z0-9-]+)\.md$", src.name).group(1)
        langs = list(bs.ORIGINALS)
        for lang in bs.TRANSLATIONS:
            t = root / "content" / "journal_i18n" / lang / src.name
            if t.is_file():
                m = re.search(r"^copy_review:[ \t]*(.*?)[ \t]*$", t.read_text(encoding="utf-8").split("\n---", 1)[0], re.M)
                if m and re.fullmatch(r"iris \d{4}-\d{2}-\d{2}", m.group(1)):
                    langs.append(lang)
        paths += [bs.path_article(lang, slug) for lang in langs]
    return sorted(bs.url(p) for p in paths)


def png_size(path):
    """(width, height) read straight from a PNG's IHDR chunk — no third-party image library."""
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG: %s" % path
    assert data[12:16] == b"IHDR", "PNG has no IHDR: %s" % path
    return struct.unpack(">II", data[16:24])


def jsonld_nodes(page_html):
    """All @graph nodes from every application/ld+json block of a rendered page."""
    nodes = []
    for raw in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page_html, flags=re.S):
        nodes += json.loads(raw)["@graph"]
    return nodes


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = bs.Ctx(str(ROOT))
        cls.files = bs.build_all(cls.ctx) if not cls.ctx.errs else {}

    def page(self, lang, rest):
        return self.files[(lang + "/" if lang != "en" else "") + rest]

    def test_sources_valid(self):
        self.assertEqual(self.ctx.errs, [])

    def test_journal_requires_copy_review(self):
        root = Path(tempfile.mkdtemp())
        write(root, "content/journal/2026-11-14-x.md", POST_BASE % "")
        self.assertTrue(any("copy_review" in e for e in bs.Ctx(str(root)).errs))
        for bad in ("copy_review: iris 2026-1-14\n", "copy_review: Iris 2026-11-14\n", "copy_review: iris\n"):
            write(root, "content/journal/2026-11-14-x.md", POST_BASE % bad)
            self.assertTrue(any("copy_review" in e for e in bs.Ctx(str(root)).errs), bad)
        write(root, "content/journal/2026-11-14-x.md", POST_BASE % "copy_review: iris 2026-11-14\n")
        self.assertEqual(bs.Ctx(str(root)).errs, [])

    def test_translation_without_copy_review_is_excluded_with_warning(self):
        root = Path(tempfile.mkdtemp())
        write(root, "content/journal/2026-11-14-x.md", POST_BASE % "copy_review: iris 2026-11-14\n")
        write(root, "content/journal_i18n/ja/2026-11-14-x.md", TRANS_BASE % "")
        write(root, "content/journal_i18n/ja/2026-11-14-y.md", TRANS_BASE % "copy_review: iris 2026-11-14\n")
        ctx = bs.Ctx(str(root))
        self.assertEqual(ctx.errs, [])
        self.assertTrue(any("2026-11-14-x.md" in w and "copy_review" in w for w in ctx.warnings))
        self.assertEqual(ctx.journal[0]["body"].keys(), {"ko", "en"})

    def test_orphan_translation_is_excluded_with_warning(self):
        root = Path(tempfile.mkdtemp())
        write(root, "content/journal_i18n/ja/2026-11-14-z.md", TRANS_BASE % "copy_review: iris 2026-11-14\n")
        ctx = bs.Ctx(str(root))
        self.assertEqual(ctx.journal, [])
        self.assertTrue(any("no ko/en source" in w for w in ctx.warnings))

    def test_all_languages(self):
        self.assertEqual(sorted(self.ctx.langs), sorted(bs.languages.SUPPORTED))
        self.assertEqual(len(bs.languages.SUPPORTED), 12)

    def test_every_page_exists(self):
        for l in bs.languages.SUPPORTED:
            self.assertIn(("index.html" if l == "en" else l + "/index.html"), self.files)
            for s in bs.PAGE_SLUGS + (bs.JOURNAL,):
                self.assertIn(bs.path_page(l, s).strip("/") + "/index.html", self.files)
            self.assertIn(bs.path_article(l, PAIRED).strip("/") + "/index.html", self.files)

    def test_translations_have_ai_notice_and_hreflang(self):
        for l in bs.languages.SUPPORTED:
            h = self.files["index.html" if l == "en" else l + "/index.html"]
            self.assertEqual("ai-note" in h, l not in bs.ORIGINALS, l)
            self.assertIn('hreflang="x-default"', h)
            self.assertEqual(h.count('rel="alternate" hreflang="'), 13, l)

    def test_article_inlanguage_and_hreflang(self):
        for l in bs.languages.SUPPORTED:
            h = self.page(l, PAIRED_HTML)
            self.assertIn('"@type":"BlogPosting"', h, l)
            self.assertIn('"inLanguage":"%s"' % bs.languages.hreflang(l), h, l)
            self.assertEqual(h.count('rel="alternate" hreflang="'), 13, l)
            self.assertEqual(h.count('<html lang="%s"' % l), 1, l)

    def test_paired_post_passes_kit_publish_gate(self):
        post = next(a for a in self.ctx.journal if a["slug"] == "paper-patch-three-verbs")
        editions = {l: {"url": bs.url(bs.path_article(l, post["slug"])), "copy_review": "iris", "copy_review_date": "2026-11-14"}
                    for l in bs.article_langs(post)}
        self.assertEqual(journal.check_post(editions), [])

    def test_no_forbidden_claims(self):
        for f, t in self.files.items():
            if f.endswith(".html"):
                self.assertIsNone(re.search(r"\$\s?\d|★", t), f)
                self.assertNotIn("UA-", t)
                self.assertNotIn("googletagmanager", t)

    def test_asset_cache_busting(self):
        self.assertIn("?v=" + bs.ASSET_V, self.files["index.html"])
        self.assertIn("assets/ipe-lang.js", self.files)

    def all_page_paths(self, l):
        paths = [bs.path_home(l), bs.path_journal(l)]
        paths += [bs.path_page(l, s) for s in bs.PAGE_SLUGS]
        paths += [bs.path_article(l, a["slug"]) for a in self.ctx.journal if l in bs.article_langs(a)]
        return [(p.strip("/") + "/index.html") if p != "/" else "index.html" for p in paths]

    def test_legal_links_in_footer_not_nav(self):
        for l in bs.languages.SUPPORTED:
            for f in self.all_page_paths(l):
                h = self.files[f]
                nav = re.search(r'<nav class="nav".*?</nav>', h, re.S).group(0)
                self.assertNotIn("/privacy/", nav, f)
                self.assertNotIn("/terms/", nav, f)
                foot = re.search(r'<footer class="site-footer".*?</footer>', h, re.S).group(0)
                self.assertIn('href="%s"' % bs.path_page(l, "privacy"), foot, f)
                self.assertIn('href="%s"' % bs.path_page(l, "terms"), foot, f)

    def test_exactly_one_language_select_per_page(self):
        for l in bs.languages.SUPPORTED:
            for f in self.all_page_paths(l):
                h = self.files[f]
                self.assertEqual(h.count("<select "), 1, f)
                head = re.search(r'<header class="site-header".*?</header>', h, re.S).group(0)
                opts = re.findall(r'<option value="([^"]+)"[^>]*?( selected)?>', head)
                self.assertEqual(len(opts), 12, f)
                self.assertEqual(len([v for v, s in opts if s]), 1, f)
                foot = re.search(r'<footer class="site-footer".*?</footer>', h, re.S).group(0)
                self.assertNotIn("<select", foot, f)
                self.assertNotIn("lang-pick", h, f)
                self.assertNotIn("langsel", h, f)

    def test_language_select_points_to_same_page_in_each_language(self):
        ko = re.search(r'<header class="site-header".*?</header>', self.files["ko/index.html"], re.S).group(0)
        self.assertIn('<option value="/ko/" lang="ko" selected>', ko)
        self.assertIn('<option value="/" lang="en">', ko)
        self.assertIn('<option value="/ja/" lang="ja">', ko)
        privacy = re.search(r'<header class="site-header".*?</header>', self.files["ko/privacy/index.html"], re.S).group(0)
        self.assertIn('<option value="/ko/privacy/" lang="ko" selected>', privacy)
        self.assertIn('<option value="/privacy/" lang="en">', privacy)

    def test_ipe_lang_script_on_root_only(self):
        self.assertIn('<script src="/assets/ipe-lang.js?v=%s" data-redirect defer></script>' % bs.langswitch.asset_version(), self.files["index.html"])
        for f in self.files:
            if f.endswith(".html") and f != "index.html":
                self.assertNotIn("ipe-lang.js", self.files[f], f)

    def test_kit_langswitch_css_in_site_stylesheet(self):
        css = (ROOT / "assets" / "patchland.css").read_text(encoding="utf-8")
        self.assertIn(".ipe-lang__select", css)
        self.assertNotIn(".lang-select", css)
        self.assertFalse((ROOT / "assets" / "langpick.js").exists())

    def test_retired_languages_redirect_via_kit(self):
        self.assertIn("https://patchland.ipe.rest/pt-BR/", self.files["pt/index.html"])
        self.assertIn("https://patchland.ipe.rest/zh-Hant/", self.files["zh/index.html"])
        self.assertIn("https://patchland.ipe.rest/", self.files["ru/index.html"])
        self.assertIn("https://patchland.ipe.rest/", self.files["ar/index.html"])
        self.assertIn("https://patchland.ipe.rest/", self.files["hi/index.html"])
        self.assertIn("https://patchland.ipe.rest/pt-BR/privacy/", self.files["pt/privacy/index.html"])
        self.assertIn("https://patchland.ipe.rest/journal/%s/" % PAIRED, self.files["ru/journal/%s/index.html" % PAIRED])
        self.assertIn('noindex,follow', self.files["pt/index.html"])

    def test_no_legacy_urls_in_sitemap(self):
        self.assertEqual(redirects.sitemap_leaks(self.files["sitemap.xml"]), [])

    def test_sitemap_urls(self):
        # Exactly the expected URLs, each once: per language home, privacy, support, terms, journal index,
        # plus one URL per published edition of each post (ko/en + only the copy-reviewed translations on disk).
        self.assertEqual(sitemap_locs(self.files["sitemap.xml"]), expected_locs(ROOT))
        self.assertEqual(self.files["sitemap.xml"].count("<url>"), len(expected_locs(ROOT)))

    def test_sitemap_counts_only_published_editions(self):
        # A new post with only ko/en (no reviewed translation yet) adds 2 URLs, not 12; once all
        # translations are reviewed it adds 12. Unreviewed translations never reach the sitemap.
        root = Path(tempfile.mkdtemp())
        shutil.copytree(ROOT / "content", root / "content")
        base = len(expected_locs(root))
        name = "2026-11-30-sitemap-probe.md"
        write(root, "content/journal/" + name, POST_BASE.replace("2026-11-14", "2026-11-30") % "copy_review: iris 2026-11-30\n")
        trans = TRANS_BASE.replace("2026-11-14", "2026-11-30")
        write(root, "content/journal_i18n/ja/" + name, trans % "")  # unreviewed: left out
        for added, reviewed in ((2, ()), (12, bs.TRANSLATIONS)):
            for lang in reviewed:
                write(root, "content/journal_i18n/%s/%s" % (lang, name), trans % "copy_review: iris 2026-11-30\n")
            ctx = bs.Ctx(str(root))
            self.assertEqual(ctx.errs, [])
            xml = bs.build_all(ctx)["sitemap.xml"]
            self.assertEqual(len(expected_locs(root)), base + added)
            self.assertEqual(sitemap_locs(xml), expected_locs(root))
            probe = [u for u in sitemap_locs(xml) if u.rstrip("/").endswith("/sitemap-probe")]
            self.assertEqual(len(probe), added)

    def test_home_has_videogame_jsonld_without_price_or_release_claims(self):
        for lang in self.ctx.langs:
            page = self.page(lang, "index.html")
            self.assertIn('"@type":"VideoGame"', page, lang)
            self.assertIn('"gamePlatform":["iOS","Android"]', page, lang)
            self.assertNotRegex(page, r'"(price|offers|datePublished|aggregateRating)"', lang)
            games = [n for n in jsonld_nodes(page) if n.get("@type") == "VideoGame"]
            self.assertEqual(len(games), 1, lang)
            self.assertNotIn("inLanguage", games[0], lang)

    def test_support_faqpage_is_in_rendered_html(self):
        # Reads the built support HTML (what crawlers see), not bs.faq_ld, so a missing extra_ld link fails here.
        for lang in self.ctx.langs:
            page = self.page(lang, "support/index.html")
            faqs = [n for n in jsonld_nodes(page) if n.get("@type") == "FAQPage"]
            self.assertEqual(len(faqs), 1, lang)
            items = faqs[0]["mainEntity"]
            self.assertGreaterEqual(len(items), 4, lang)
            for q in items:
                self.assertEqual(q["@type"], "Question", lang)
                self.assertTrue(q["acceptedAnswer"]["text"].strip(), lang)
            headings = [html_module.unescape(re.sub(r"<[^>]+>", "", h)).strip()
                        for h in re.findall(r"<h3[^>]*>(.*?)</h3>", page, flags=re.S)]
            self.assertEqual([q["name"] for q in items], headings, lang)
        self.assertIsNone(bs.faq_ld("## No questions here\n\nText.\n", "en"))

    # 「지원 언어」 FAQ 답에 들어가야 하는 12개 언어 이름(각 페이지 언어로 적힌 이름). 답이 2개 언어로 되돌아가면 실패한다.
    NATIVE12 = ["English", "한국어", "日本語", "繁體中文", "Español", "Português (Brasil)", "Français", "Deutsch",
                "Bahasa Indonesia", "ไทย", "Tiếng Việt", "Türkçe"]
    LANG12 = {
        "en": ["English", "Korean", "Japanese", "Traditional Chinese", "Spanish", "Portuguese (Brazil)", "French", "German",
               "Indonesian", "Thai", "Vietnamese", "Turkish"],
        "ko": ["영어", "한국어", "일본어", "중국어 번체", "스페인어", "포르투갈어", "프랑스어", "독일어", "인도네시아어", "태국어", "베트남어", "터키어"],
        "ja": ["英語", "韓国語", "日本語", "繁体字中国語", "スペイン語", "ポルトガル語", "フランス語", "ドイツ語", "インドネシア語", "タイ語", "ベトナム語", "トルコ語"],
        "zh-Hant": NATIVE12,
        "es": ["inglés", "coreano", "japonés", "chino tradicional", "español", "portugués", "francés", "alemán", "indonesio", "tailandés", "vietnamita", "turco"],
        "pt-BR": ["inglês", "coreano", "japonês", "chinês tradicional", "espanhol", "português", "francês", "alemão", "indonésio", "tailandês", "vietnamita", "turco"],
        "fr": ["anglais", "coréen", "japonais", "chinois traditionnel", "espagnol", "portugais", "français", "allemand", "indonésien", "thaï", "vietnamien", "turc"],
        "de": ["Englisch", "Koreanisch", "Japanisch", "Traditionelles Chinesisch", "Spanisch", "Portugiesisch", "Französisch", "Deutsch", "Indonesisch", "Thai", "Vietnamesisch", "Türkisch"],
        "id": ["Inggris", "Korea", "Jepang", "Tionghoa tradisional", "Spanyol", "Portugis", "Prancis", "Jerman", "Indonesia", "Thailand", "Vietnam", "Turki"],
        "th": NATIVE12,
        "vi": ["tiếng Anh", "tiếng Hàn", "tiếng Nhật", "tiếng Hoa phồn thể", "tiếng Tây Ban Nha", "tiếng Bồ Đào Nha", "tiếng Pháp",
               "tiếng Đức", "tiếng Indonesia", "tiếng Thái", "tiếng Việt", "tiếng Thổ Nhĩ Kỳ"],
        "tr": NATIVE12,
    }

    def test_support_language_faq_lists_all_12_languages(self):
        self.assertEqual(sorted(self.LANG12), sorted(bs.languages.SUPPORTED))
        for lang in bs.languages.SUPPORTED:
            names = self.LANG12[lang]
            self.assertEqual(len(names), 12, lang)
            page = self.files[(lang + "/" if lang != "en" else "") + "support/index.html"]
            # FAQPage JSON-LD 는 화면 문구와 같은 원천에서 나온다 — 답은 JSON-LD 와 화면 모두에 12개 언어를 담아야 한다.
            nodes = [n for m in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
                     for n in json.loads(m).get("@graph", [])]
            answers = [e["acceptedAnswer"]["text"] for n in nodes if n.get("@type") == "FAQPage" for e in n["mainEntity"]]
            lang_answers = [a for a in answers if all(n in a for n in names)]
            self.assertEqual(len(lang_answers), 1, lang)
            self.assertIn(html_module.escape(lang_answers[0]), page, lang)

    def test_redirect_pages_are_generated_for_retired_langs(self):
        for lang in redirects.LEGACY_REDIRECTS:
            self.assertIn(lang + "/index.html", self.files)


class PublishedAtTest(unittest.TestCase):
    """JSON-LD datePublished/dateModified: the front matter time when stamped (published_at / modified_at), else the plain date."""

    @classmethod
    def setUpClass(cls):
        # Hermetic: a fixture post, not ctx.journal[0] of the real repo. The newest real post changes on every
        # publish (the journal gate adds one a day), so tying these date assertions to it made them fail on the next run.
        cls.ctx = bs.Ctx(str(ROOT))  # renders with the real i18n strings
        root = Path(tempfile.mkdtemp())
        write(root, "content/journal/2026-11-14-x.md", POST_BASE % "copy_review: iris 2026-11-14\n")
        cls.base = bs.Ctx(str(root)).journal[0]

    def ld(self, post, lang="ko"):
        html = bs.build_article(self.ctx, lang, post)
        return dict(re.findall(r'"(datePublished|dateModified)":"([^"]+)"', html))

    def post(self, **kw):
        a = dict(self.base)
        a.update(kw)
        return a

    def test_stamp_gives_datetime_with_offset(self):
        got = self.ld(self.post(published_at="2026-11-14T19:24:57+09:00"))
        self.assertEqual(got, {"datePublished": "2026-11-14T19:24:57+09:00"})

    def test_no_stamp_falls_back_to_date_only(self):
        self.assertEqual(self.ld(self.post(published_at="")), {"datePublished": "2026-11-14"})
        a = self.post()
        del a["published_at"]
        self.assertEqual(self.ld(a), {"datePublished": "2026-11-14"})

    def test_date_modified_follows_the_same_rule(self):
        got = self.ld(self.post(published_at="2026-11-14T19:24:57+09:00", modified_at="2026-11-20T08:00:00+09:00"))
        self.assertEqual(got["dateModified"], "2026-11-20T08:00:00+09:00")
        self.assertNotIn("dateModified", self.ld(self.post(published_at="", modified_at="")))

    def test_visible_date_is_unchanged(self):
        html = bs.build_article(self.ctx, "ko", self.post(published_at="2026-11-14T19:24:57+09:00"))
        self.assertIn('<time datetime="2026-11-14">2026-11-14</time>', html)

    def test_stamp_must_match_file_date_and_format(self):
        root = Path(tempfile.mkdtemp())
        head = "copy_review: iris 2026-11-14\npublished_at: %s\n"
        for ok in ("2026-11-14T10:00:00+09:00", "2026-11-14T10:00:00-05:00"):
            write(root, "content/journal/2026-11-14-x.md", POST_BASE % (head % ok))
            self.assertEqual(bs.Ctx(str(root)).errs, [], ok)
        for bad in ("2026-11-15T10:00:00+09:00", "2026-11-14 10:00:00", "2026-11-14T10:00:00", "2026-11-14T25:00:00+09:00", "2026-11-14"):
            write(root, "content/journal/2026-11-14-x.md", POST_BASE % (head % bad))
            self.assertTrue(any("published_at" in e for e in bs.Ctx(str(root)).errs), bad)

    def test_translation_inherits_source_stamp(self):
        root = Path(tempfile.mkdtemp())
        write(root, "content/journal/2026-11-14-x.md", POST_BASE % "copy_review: iris 2026-11-14\npublished_at: 2026-11-14T10:00:00+09:00\n")
        write(root, "content/journal_i18n/ja/2026-11-14-x.md", TRANS_BASE % "copy_review: iris 2026-11-14\npublished_at: 2026-11-14T10:00:00+09:00\n")
        ctx = bs.Ctx(str(root))
        self.assertEqual(ctx.errs, [])
        self.assertEqual(ctx.journal[0]["published_at"], "2026-11-14T10:00:00+09:00")


class GeoTest(unittest.TestCase):
    """The GEO fix: geo.json drives robots.txt and the OG/Twitter cards, and ipe_web_kit.geocheck passes on the built site."""

    @classmethod
    def setUpClass(cls):
        cls.ctx = bs.Ctx(str(ROOT))
        cls.files = bs.build_all(cls.ctx) if not cls.ctx.errs else {}
        cls.cfg = bs.geo_config()

    def test_geo_json_and_robots_are_generated_build_outputs(self):
        # geo.json is written by the build; the committed file must be byte-for-byte that same output (check.sh compares it).
        self.assertIn(bs.GEO_CONFIG, self.files, "geo.json is not part of the build output")
        want = json.dumps(self.cfg, ensure_ascii=False, indent=2) + "\n"
        self.assertEqual(self.files[bs.GEO_CONFIG], want)
        self.assertEqual((ROOT / bs.GEO_CONFIG).read_text(encoding="utf-8"), want)
        # robots.txt is geo.render_robots(geo.json) byte-for-byte; geocheck's geo.check_robots agrees (no header line).
        self.assertEqual(self.files["robots.txt"], geo.render_robots(self.cfg))
        self.assertEqual(geo.check_robots(self.cfg, self.files["robots.txt"]), [])
        self.assertEqual((ROOT / "robots.txt").read_text(encoding="utf-8"), self.files["robots.txt"])

    def test_robots_mismatch_is_caught(self):
        # Deliberately wrong: a robots.txt that does not match geo.json must be flagged, not passed.
        wrong = self.files["robots.txt"].replace("Allow: /\n", "Disallow: /\n", 1)
        self.assertNotEqual(wrong, self.files["robots.txt"])
        probs = geo.check_robots(self.cfg, wrong)
        self.assertTrue(probs, "a robots.txt that differs from geo.json must fail check_robots")
        self.assertTrue(any("여분" in p or "없음" in p for p in probs), probs)

    def test_robots_allow_everything_and_block_nothing(self):
        # This public site is fully crawlable: robots.txt says Allow: / and never Disallow: /.
        text = self.files["robots.txt"]
        self.assertIn("Allow: /\n", text)
        for line in text.splitlines():
            self.assertNotRegex(line, r"^Disallow:\s*/\s*$", "robots.txt must not block the whole site")
        self.assertFalse(geo.is_blocked_host(self.cfg["host"]), self.cfg["host"])

    def test_og_image_file_is_the_declared_size(self):
        # The committed card must really be OG_IMAGE_W x OG_IMAGE_H pixels; the HTML promises those numbers.
        w, h = png_size(ROOT / bs.OG_IMAGE)
        self.assertEqual((w, h), (bs.OG_IMAGE_W, bs.OG_IMAGE_H))

    def test_missing_og_image_fails_the_build(self):
        # og_image_url() must not fall back silently when assets/og.png is gone: that is a build error.
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        old_here, bs.HERE = bs.HERE, root
        bs._OG_IMAGE_V = None
        self.addCleanup(setattr, bs, "_OG_IMAGE_V", None)
        self.addCleanup(setattr, bs, "HERE", old_here)
        with self.assertRaises(SystemExit):
            bs.og_image_url()

    def test_missing_geo_json_fails_the_build(self):
        # geo.json is hand-edited config, not a default-filled artifact: the build must stop, not invent one.
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        old_here, bs.HERE = bs.HERE, root
        self.addCleanup(setattr, bs, "HERE", old_here)
        with self.assertRaises(SystemExit):
            bs.geo_config()

    def test_og_image_alt_is_localised(self):
        # Every indexable page carries its own language's og:image:alt (never the English constant on other languages).
        self.assertEqual(bs.OG_ALT, self.ctx.i18n["en"]["og_alt"])
        seen = set()
        for lang in bs.languages.SUPPORTED:
            page = self.files["index.html" if lang == "en" else lang + "/index.html"]
            alt = self.ctx.i18n[lang]["og_alt"]
            self.assertIn('<meta property="og:image:alt" content="%s">' % html_module.escape(alt, quote=True), page, lang)
            seen.add(alt)
        self.assertEqual(len(seen), len(bs.languages.SUPPORTED), "each language needs a distinct og:image:alt")

    def test_every_page_carries_the_og_and_twitter_card(self):
        # og:image (the shared card, 1200x630) plus twitter:card must be on every indexable page; geocheck agrees.
        # Retired-language redirect stubs are noindex (and geocheck skips http-equiv=refresh pages), so they are exempt.
        self.assertIn("assets/og.png", bs.OG_IMAGE)
        host = self.cfg["host"]
        # Exactly one of each card tag per indexable page — a duplicate would make social crawlers guess.
        tags = ('<meta property="og:image" ', '<meta property="og:image:width" ',
                '<meta property="og:image:height" ', '<meta property="og:image:alt" ',
                '<meta name="twitter:card" ', '<meta name="twitter:title" ',
                '<meta name="twitter:description" ', '<meta name="twitter:image" ')
        checked = 0
        for f, text in self.files.items():
            if not f.endswith(".html") or f == "404.html" or "noindex" in text:
                continue
            for tag in tags:
                self.assertEqual(text.count(tag), 1, "%s: %s must appear exactly once" % (f, tag))
            self.assertIn('<meta property="og:image" content="%s' % bs.url("/" + bs.OG_IMAGE), text, f)
            self.assertIn('<meta property="og:image:width" content="%d">' % bs.OG_IMAGE_W, text, f)
            self.assertIn('<meta property="og:image:height" content="%d">' % bs.OG_IMAGE_H, text, f)
            self.assertIn('<meta name="twitter:card" content="summary_large_image">', text, f)
            self.assertEqual(geocheck.check_html(text, f, host), [], f)
            checked += 1
        self.assertGreater(checked, 0)

    def test_geocheck_passes_on_the_built_site(self):
        # Same as check.sh step "geo": write the build to disk and run ipe_web_kit.geocheck over it.
        root = Path(tempfile.mkdtemp())
        for f, text in self.files.items():
            write(root, f, text)
        self.assertEqual(geocheck.check_site(root, self.cfg), [])

    def test_geocheck_catches_deliberately_wrong_pages(self):
        # Deliberately wrong pages must fail: no og:image, two h1, and a non-https canonical.
        host = self.cfg["host"]
        good = '<html><head><title>t</title><link rel="canonical" href="https://%s/">' \
               '<meta property="og:title" content="t"><meta property="og:description" content="d">' \
               '<meta property="og:image" content="https://%s/assets/og.png"><meta name="twitter:card" content="summary_large_image">' \
               '</head><body><h1>t</h1></body></html>' % (host, host)
        self.assertEqual(geocheck.check_html(good, "ok.html", host), [])
        no_og = good.replace('<meta property="og:image" content="https://%s/assets/og.png">' % host, "")
        self.assertTrue(any("og:image" in p for p in geocheck.check_html(no_og, "no_og.html", host)))
        two_h1 = good.replace("</body>", "<h1>again</h1></body>")
        self.assertTrue(any("h1" in p for p in geocheck.check_html(two_h1, "two_h1.html", host)))
        bad_canon = good.replace("https://%s/" % host, "http://%s/" % host, 1)
        self.assertTrue(any("canonical" in p for p in geocheck.check_html(bad_canon, "bad_canon.html", host)))


if __name__ == "__main__":
    unittest.main()
