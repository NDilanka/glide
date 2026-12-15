import unittest

from english import compile_request


class EnglishTests(unittest.TestCase):
    def setUp(self):
        self.state = {"text": "Start", "order": ["Draft", "Review", "Done"], "scroll": 70,
                      "slots": [[600, 30], [600, 90], [600, 150]], "paper_at": [200, 100],
                      "max_scroll": 250}

    def test_quotes_and_relative_order(self):
        result = compile_request('Replace the document with "One; then two"; '
                                 'move Done before Draft then move Review before Done.', self.state)
        self.assertEqual(result["expect"], {"text": "One; then two", "order": ["Review", "Done", "Draft"], "scroll": 0})
        self.assertEqual(result["actions"][-1], {"op": "drag", "from": [600, 150], "to": [600, 30]})
        self.assertEqual(self.state["order"], ["Draft", "Review", "Done"])

    def test_scroll_limits(self):
        for direction, expected in [("up", 0), ("down", 250)]:
            result = compile_request(f"Please scroll the document {direction} 800 pixels", self.state)
            self.assertEqual(result["expect"]["scroll"], expected)

    def test_refuses_entire_request(self):
        for request in ('Set text to "ok", then send an email', 'Move Draft before Draft',
                        'Scroll down 900 pixels', 'Scroll down -12 pixels', 'Set text to ""',
                        'Set text to ok', 'Type something', 'Scroll down 1 pixel; ',
                        '; '.join(['scroll up 1 pixel'] * 5)):
            with self.subTest(request=request), self.assertRaises(ValueError):
                compile_request(request, self.state)
