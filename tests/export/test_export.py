import re



def test_superscript_letters_are_raised_runs():
    from heocr_proofreader.export import _raised_runs

    runs = _raised_runs('אבגדה', [[1, 2], [4, 5]])
    assert [run.count('superscript') for run in runs] == [0, 1, 0, 1]
    assert [part for run in runs for part in re.findall(r'<w:t[^>]*>([^<]*)</w:t>', run)] == ['א', 'ב', 'גד', 'ה']
