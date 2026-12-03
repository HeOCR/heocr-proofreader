from heocr_proofreader.window import page_html


def test_book_import_has_a_live_status_in_the_open_panel():
    html = page_html()
    panel = html.split('id="open-panel"', 1)[1].split("</section>", 1)[0]
    assert '<p id="opening-book" class="quiet" role="status"></p>' in panel


def test_first_session_hints_are_attached_to_the_controls_they_describe():
    html = page_html()
    for control, hint in (("welcome-open", "book-file-types"), ("public-domain", "domain-hint"),
                          ("text", "reading-hint")):
        tag = html.split(f'id="{control}"', 1)[1].split(">", 1)[0]
        assert f'aria-describedby="{hint}"' in tag
        assert f'id="{hint}"' in html
    assert 'id="save-book" type="submit"' in html


def test_book_actions_keep_their_label_when_the_icon_is_shown():
    html = page_html()
    for button, label in (("undo", "undo"), ("note", "pageNote")):
        action = html.split(f'id="{button}"', 1)[1].split("</button>", 1)[0]
        assert f'data-title="{label}"' in action
        assert '<span class="book-action-icon" aria-hidden="true">' in action
        assert f'<span class="book-action-label" data-t="{label}">' in action
