"""Keep the actual workstation's navigation and accessible controls intact."""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import unittest


WEB = Path(__file__).resolve().parents[1] / 'src' / 'trading_agent' / 'web'
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
        'meta', 'param', 'source', 'track', 'wbr'}


class Element:
    def __init__(self, tag, attrs, parent=None):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []
        self.content = []

    def text(self):
        return ' '.join(self.content + [child.text() for child in self.children]).strip()


class Document(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.stack = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        item = Element(tag, attrs, self.stack[-1] if self.stack else None)
        if item.parent:
            item.parent.children.append(item)
        self.elements.append(item)
        if tag not in VOID:
            self.stack.append(item)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self.stack:
            self.stack[-1].content.append(data)


class FrontendSemanticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.document = Document((WEB / 'index.html').read_text(encoding='utf-8'))
        cls.elements = cls.document.elements
        cls.by_id = {item.attrs['id']: item for item in cls.elements if 'id' in item.attrs}

    def test_unique_ids_and_resolved_accessibility_references(self):
        counts = Counter(item.attrs['id'] for item in self.elements if 'id' in item.attrs)
        self.assertEqual([key for key, count in counts.items() if count != 1], [])
        for item in self.elements:
            for attribute in ('aria-controls', 'aria-labelledby', 'aria-describedby', 'for'):
                for target in item.attrs.get(attribute, '').split():
                    with self.subTest(element=item.attrs.get('id', item.tag), attribute=attribute):
                        self.assertIn(target, self.by_id)

    def test_all_workflows_remain_navigable_and_workspace_has_keyboard_skip(self):
        navigation = [item for item in self.elements if 'data-page' in item.attrs]
        self.assertEqual(len(navigation), 4)
        self.assertEqual({item.attrs['data-page'] for item in navigation},
                         {'find', 'stocks', 'plans', 'settings'})
        for item in navigation:
            self.assertEqual(item.tag, 'button')
            self.assertEqual(item.attrs.get('aria-controls'), 'page-' + item.attrs['data-page'])
            self.assertTrue(item.text())
        self.assertEqual(sum(item.attrs.get('aria-current') == 'page' for item in navigation), 1)
        skip = [item for item in self.elements if 'skip-link' in item.attrs.get('class', '').split()]
        self.assertEqual(len(skip), 1)
        target = self.by_id[skip[0].attrs['href'].removeprefix('#')]
        self.assertEqual(target.tag, 'main')
        self.assertEqual(target.attrs.get('tabindex'), '-1')

    def test_chart_interaction_controls_and_timeframes_remain_available(self):
        for identifier in ('drawing-tool', 'drawing-undo', 'selected-drawing', 'drawing-apply',
                           'drawing-delete', 'save-layout', 'export-chart', 'chart-latest',
                           'chart-reset', 'chart-zoom', 'chart-zoom-in', 'chart-zoom-out'):
            with self.subTest(identifier=identifier):
                self.assertIn(identifier, self.by_id)
        options = {child.attrs.get('value') for child in self.by_id['chart-timeframe'].children
                   if child.tag == 'option'}
        self.assertEqual(options, {'M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1'})

    def test_static_form_controls_have_accessible_names(self):
        labels = [item for item in self.elements if item.tag == 'label']
        for control in self.elements:
            if control.tag not in {'input', 'select', 'textarea'} or control.attrs.get('type') == 'hidden':
                continue
            identifier = control.attrs.get('id')
            explicit = bool(identifier) and any(
                label.attrs.get('for') == identifier and label.text() for label in labels)
            ancestor = control.parent
            implicit = False
            while ancestor:
                if ancestor.tag == 'label' and ancestor.text():
                    implicit = True
                    break
                ancestor = ancestor.parent
            with self.subTest(identifier=identifier):
                self.assertTrue(control.attrs.get('aria-label') or control.attrs.get('aria-labelledby')
                                or explicit or implicit, 'Control needs an associated label')


if __name__ == '__main__':
    unittest.main()
