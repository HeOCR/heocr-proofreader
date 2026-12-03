from heocr_proofreader.window import page_html


def test_first_session_hints_are_attached_to_the_controls_they_describe():
    html = page_html()
    for control, hint in (("welcome-open", "book-file-types"), ("public-domain", "domain-hint"),
                          ("text", "reading-hint")):
        tag = html.split(f'id="{control}"', 1)[1].split(">", 1)[0]
        assert f'aria-describedby="{hint}"' in tag
        assert f'id="{hint}"' in html
    assert 'id="save-book" type="submit"' in html
