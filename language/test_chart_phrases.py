import unittest

from language.chart_phrases import extract_chart


class ChartPhraseTests(unittest.TestCase):
    def test_order_and_syntax(self):
        samples = [
            (
                "For our garden counts, please draw a fresh bar graph showing Red at 6 and Blue at 3.",
                [["Red", 6], ["Blue", 3]],
            ),
            (
                "Make a new horizontal bar chart of our seed packets, in this order: Basil has 14, Dill has 6, and Thyme has 9.",
                [["Basil", 14], ["Dill", 6], ["Thyme", 9]],
            ),
            (
                "I'd like a new bar chart with the bars running left to right. Use these two labels and counts: Checked in (18), Still out (4).",
                [["Checked in", 18], ["Still out", 4]],
            ),
            (
                "Show the four booth totals in a fresh horizontal bar chart. Set North to 12, East to 8, South to 15, and West to 10, in that sequence.",
                [["North", 12], ["East", 8], ["South", 15], ["West", 10]],
            ),
            (
                "make a new horizontal bar chart showing Returned at 11 and Pending at 3, in that order.",
                [["Returned", 11], ["Pending", 3]],
            ),
            (
                'Could you build a bar graph with “Ink and Paper” = -2, "Plan 2" +8?',
                [["Ink and Paper", -2], ["Plan 2", 8]],
            ),
            (
                "Show three weekly counts in a new bar graph: First at 0, Second has 2 and Last (19).",
                [["First", 0], ["Second", 2], ["Last", 19]],
            ),
        ]
        for text, result in samples:
            with self.subTest(text=text):
                self.assertEqual(extract_chart(text), result)

    def test_refusals(self):
        bad = (
            "Make a pie chart of A 2 and B 3",
            "Make a bar chart from my workbook",
            "Make a horizontal bar chart for Tea and Coffee. I have the Tea count, 6, but I am waiting on Coffee.",
            "Make a bar chart of A has 7 and B",
            "Make a bar chart with A at 2, then email it",
            "Make a bar chart of A at 1.5 and B at 4",
            "Make a bar chart with A 100000001",
            "Make a bar chart of A has 7 and a at 9",
            "Make a bar chart of A 7 B 5",
            "Make a bar chart of our worksheet, in this order: A 4 and B 1",
            "Show the three booth totals in a bar chart: A at 2 and B at 3",
            'Make a bar chart of "=Formula" has 3',
            "Make a bar chart showing A has 5, in alphabetical order",
            "Make a bar chart of A at 7 and export Results at 2",
            "Make a bar chart of A at 7 then print 3",
            "Make a bar chart of A 1234567890",
        )
        for text in bad:
            with self.subTest(text=text):
                self.assertIsNone(extract_chart(text))
